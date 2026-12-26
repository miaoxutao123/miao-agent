package service

import (
	"context"
	"crypto/rand"
	"encoding/json"
	"io"
	"math"
	"slices"
	"strings"
)

// Only emit deltas once the entire native response is validated. Native
// protocols use one non-streaming request. No retry or protocol fallback.
type nativeAdapter struct {
	Chat
	continuationStore
}

func newNative(chat Chat, protocol string) *nativeAdapter {
	chat.authProtocol = protocol
	return &nativeAdapter{Chat: chat}
}

func (p *nativeAdapter) endpointURL() string { return p.url }

func (p *nativeAdapter) body(q Request) []byte {
	var body map[string]any
	switch p.authProtocol {
	case "anthropic_messages":
		var system []string
		var messages []Message
		for _, m := range q.Messages {
			switch m.Role {
			case "system", "developer":
				system = append(system, m.Content)
			case "user", "assistant", "tool":
				messages = append(messages, m)
			default:
				return nil
			}
		}
		q.Messages = messages
		body = p.Chat.messagesPayload(q)
		if body == nil || len(messages) == 0 {
			return nil
		}
		if len(system) > 0 {
			body["system"] = strings.Join(system, "\n\n")
		}
		body["max_tokens"] = q.MaxTokens
		body["stream"] = false
		if p.temperature != nil {
			body["temperature"] = *p.temperature
		}
	case "gemini_generate":
		body = p.geminiPayload(q)
	case "ollama_chat":
		body = p.ollamaPayload(q)
	}
	if body == nil {
		return nil
	}
	raw, _ := json.Marshal(body)
	return raw
}

func (p *nativeAdapter) Generate(ctx context.Context, q Request, emit Emit) (Answer, error) {
	body := p.body(q)
	if body == nil {
		return Answer{}, errRejected
	}
	return p.postWithAccept(ctx, body, emit, func(r io.Reader, emit Emit) (Answer, error) {
		return p.read(r, q, emit)
	}, "application/json")
}

func (p *nativeAdapter) read(r io.Reader, q Request, emit Emit) (Answer, error) {
	const limit = 8 << 20
	data, err := io.ReadAll(io.LimitReader(r, limit+1))
	if err != nil || len(data) > limit {
		return Answer{}, errIncomplete
	}
	var envelope struct {
		Error json.RawMessage `json:"error"`
	}
	if json.Unmarshal(data, &envelope) != nil || envelope.Error != nil && string(envelope.Error) != "null" {
		return Answer{}, errIncomplete
	}
	var a Answer
	var ok bool
	var signatures map[string]string
	switch p.authProtocol {
	case "anthropic_messages":
		a, ok = messagesAnswer(data)
	case "gemini_generate":
		a, signatures, ok = geminiAnswer(data)
	case "ollama_chat":
		a, ok = ollamaAnswer(data)
	}
	m := &a.Message
	if !ok || len(m.Calls) > 16 || strings.TrimSpace(m.Content) == "" && len(m.Calls) == 0 {
		return Answer{}, errIncomplete
	}
	m.Role = "assistant"
	ids := map[string]bool{}
	var deltas []wireCall
	for i, c := range m.Calls {
		args, err := json.Marshal(c.Arguments)
		if err != nil || c.Arguments == nil || len(args) > 65536 || c.Name == "" || c.ID == "" || ids[c.ID] ||
			!slices.ContainsFunc(q.Tools, func(t Tool) bool { return t.Name == c.Name }) {
			return Answer{}, errIncomplete
		}
		ids[c.ID] = true
		deltas = append(deltas, wireCall{i, c.ID, function{c.Name, string(args)}})
	}
	if m.Content != "" {
		if err := emit("text_delta", m.Content); err != nil {
			return Answer{}, err
		}
	}
	for _, delta := range deltas {
		if err := emit("tool_delta", delta); err != nil {
			return Answer{}, err
		}
	}
	for id, signature := range signatures {
		p.remember(key{q.client, q.Project, id}, []any{signature})
	}
	a.Usage = generationUsage(a.Usage)
	return a, nil
}

func nativeID(id string) string {
	if id != "" {
		return id
	}
	return "call_" + rand.Text()
}

func nativeUsage(input, output, reasoning *int32) json.RawMessage {
	if input == nil || output == nil || *input < 0 || *output < 0 {
		return nil
	}
	total := int64(*output)
	if reasoning != nil {
		if *reasoning < 0 {
			return nil
		}
		total += int64(*reasoning)
	}
	if total > math.MaxInt32 {
		return nil
	}
	raw, _ := json.Marshal(map[string]int64{"input_tokens": int64(*input), "output_tokens": total})
	return raw
}

func messagesAnswer(data []byte) (Answer, bool) {
	var v struct {
		Type, Role string
		Stop       string `json:"stop_reason"`
		Content    []struct {
			Type, Text, ID, Name string
			Input                map[string]any
		}
		Usage json.RawMessage
	}
	var a Answer
	if json.Unmarshal(data, &v) != nil || v.Type != "message" || v.Role != "assistant" ||
		(v.Stop != "end_turn" && v.Stop != "stop_sequence" && v.Stop != "tool_use") {
		return a, false
	}
	var text strings.Builder
	for _, part := range v.Content {
		switch part.Type {
		case "text":
			text.WriteString(part.Text)
		case "tool_use":
			a.Message.Calls = append(a.Message.Calls, Call{part.ID, part.Name, part.Input})
		case "thinking", "redacted_thinking": // Internal reasoning is not an answer.
		default:
			return Answer{}, false
		}
	}
	a.Message.Content = text.String()
	a.Usage = v.Usage
	return a, (v.Stop == "tool_use") == (len(a.Message.Calls) > 0)
}
