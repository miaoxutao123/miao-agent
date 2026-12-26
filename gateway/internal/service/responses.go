package service

import (
	"bufio"
	"context"
	"encoding/json"
	"io"
	"strings"
	"sync"
	"time"
)

// One instance per model alias. Keep only opaque tool continuations in memory,
// never in Answer, native message history, events or the usage ledger.
type Responses struct {
	Chat
	effort string
	continuationStore
}

type continuationStore struct {
	mu     sync.Mutex
	recent []continuation
}

type continuation struct {
	key   key
	until time.Time
	items []any
}

func (p *continuationStore) remember(k key, items []any) {
	p.mu.Lock()
	defer p.mu.Unlock()
	if len(p.recent) == 32 {
		p.recent[0] = continuation{}
		p.recent = p.recent[1:]
	}
	p.recent = append(p.recent, continuation{k, time.Now().Add(30 * time.Minute), items})
}

func (p *continuationStore) prior(k key) []any {
	p.mu.Lock()
	defer p.mu.Unlock()
	for i := len(p.recent) - 1; i >= 0; i-- {
		if entry := p.recent[i]; entry.key == k && time.Now().Before(entry.until) {
			return entry.items
		}
	}
	return nil
}

func (p *Responses) body(q Request) []byte {
	var input []any
	for _, m := range q.Messages {
		if m.Role == "tool" {
			input = append(input, map[string]any{"type": "function_call_output", "call_id": m.CallID, "output": m.Content})
			continue
		}
		if len(m.Calls) > 0 {
			input = append(input, p.prior(key{q.client, q.Project, m.Calls[0].ID})...)
		}
		if m.Content != "" || len(m.Calls) == 0 {
			msg := map[string]any{"role": m.Role, "content": m.Content}
			if m.Parts != nil {
				var parts []any
				for _, p := range m.Parts {
					switch p.Type {
					case "text":
						parts = append(parts, map[string]string{"type": "input_text", "text": p.Text})
					case "image_url":
						parts = append(parts, map[string]string{"type": "input_image", "image_url": p.ImageURL.URL, "detail": "auto"})
					default:
						return nil
					}
				}
				msg["content"] = parts
			}
			if m.Role == "assistant" && len(m.Calls) > 0 {
				msg["phase"] = "commentary"
			}
			input = append(input, msg)
		}
		for _, call := range m.Calls {
			args, _ := json.Marshal(call.Arguments)
			input = append(input, map[string]any{"type": "function_call", "call_id": call.ID,
				"name": call.Name, "arguments": string(args)})
		}
	}
	effort := p.effort
	if effort == "" {
		effort = "low"
	}
	body := map[string]any{"model": p.model, "stream": true, "store": false, "input": input,
		"max_output_tokens": q.MaxTokens, "reasoning": map[string]string{"effort": effort}}
	if len(q.Tools) > 0 {
		var defs []any
		for _, t := range q.Tools {
			defs = append(defs, map[string]any{"type": "function", "name": t.Name, "description": t.Description,
				"parameters": t.Parameters, "strict": false})
		}
		body["tools"] = defs
		body["include"] = []string{"reasoning.encrypted_content"}
	}
	b, _ := json.Marshal(body)
	return b
}

type responseOutput struct {
	Type, ID, Name, Arguments, Status, Phase string
	CallID                                   string `json:"call_id"`
	Encrypted                                string `json:"encrypted_content"`
	Content                                  []struct{ Type, Text, Refusal string }
}

type responseEvent struct {
	Type     string
	Delta    json.RawMessage
	Response struct {
		Status string
		Usage  json.RawMessage
		Output []responseOutput
	}
}

func (p *Responses) Generate(ctx context.Context, q Request, emit Emit) (Answer, error) {
	body := p.body(q)
	if body == nil {
		return Answer{}, errRejected
	}
	return p.Chat.post(ctx, body, emit, func(r io.Reader, emit Emit) (Answer, error) {
		return p.parse(r, q, emit)
	})
}

func (p *Responses) parse(r io.Reader, q Request, emit Emit) (Answer, error) {
	scanner := bufio.NewScanner(io.LimitReader(r, 8<<20))
	scanner.Buffer(make([]byte, 4096), 4<<20)
	for scanner.Scan() {
		data, ok := strings.CutPrefix(scanner.Text(), "data:")
		if !ok {
			continue
		}
		var ev responseEvent
		if json.Unmarshal([]byte(data), &ev) != nil {
			return Answer{}, errIncomplete
		}
		switch ev.Type {
		case "response.output_text.delta", "response.refusal.delta":
			var text string
			if json.Unmarshal(ev.Delta, &text) != nil {
				return Answer{}, errIncomplete
			}
			if err := emit("text_delta", text); err != nil {
				return Answer{}, err
			}
		case "response.completed":
			if ev.Response.Status != "completed" {
				return Answer{Usage: ev.Response.Usage}, errIncomplete
			}
			return p.complete(q, ev, emit)
		case "response.failed", "response.incomplete", "response.cancelled", "error":
			return Answer{Usage: ev.Response.Usage}, errIncomplete
		}
	}
	return Answer{}, errIncomplete
}

// The completed event, never a partial argument delta, authorizes returning
// tool calls to AgentFlow. It still has to validate and approve them.
func (p *Responses) complete(q Request, ev responseEvent, emit Emit) (Answer, error) {
	ans := Answer{Usage: ev.Response.Usage}
	if string(ans.Usage) == "null" {
		ans.Usage = nil
	}
	msg := Message{Role: "assistant"}
	var reasoning []any
	ids := map[string]bool{}
	var text, final strings.Builder
	for _, item := range ev.Response.Output {
		switch item.Type {
		case "reasoning":
			if item.Encrypted != "" {
				reasoning = append(reasoning, map[string]any{"type": "reasoning", "id": item.ID,
					"encrypted_content": item.Encrypted, "summary": []any{}})
			}
		case "message":
			if item.Status != "" && item.Status != "completed" {
				return ans, errIncomplete
			}
			for _, part := range item.Content {
				value := part.Text
				if part.Type == "refusal" {
					value = part.Refusal
				} else if part.Type != "output_text" {
					return ans, errIncomplete
				}
				text.WriteString(value)
				if item.Phase == "final_answer" {
					final.WriteString(value)
				}
			}
		case "function_call":
			var args map[string]any
			if item.Status != "" && item.Status != "completed" || item.CallID == "" || ids[item.CallID] ||
				len(ids) >= 16 || item.Name == "" || len(item.Arguments) > 65536 ||
				json.Unmarshal([]byte(item.Arguments), &args) != nil || args == nil {
				return ans, errIncomplete
			}
			ids[item.CallID] = true
			msg.Calls = append(msg.Calls, Call{item.CallID, item.Name, args})
		default:
			return ans, errIncomplete
		}
	}
	msg.Content = text.String()
	if final.Len() > 0 {
		msg.Content = final.String()
	}
	if msg.Content == "" && len(msg.Calls) == 0 {
		return ans, errIncomplete
	}
	for index, c := range msg.Calls {
		args, _ := json.Marshal(c.Arguments)
		if err := emit("tool_delta", wireCall{index, c.ID, function{c.Name, string(args)}}); err != nil {
			return ans, err
		}
	}
	if len(reasoning) > 0 && len(msg.Calls) > 0 {
		p.remember(key{q.client, q.Project, msg.Calls[0].ID}, reasoning)
	}
	ans.Message = msg
	return ans, nil
}
