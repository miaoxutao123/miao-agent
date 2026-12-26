package service

import (
	"encoding/json"
	"strings"
)

func (p *nativeAdapter) geminiPayload(q Request) map[string]any {
	var system []any
	var contents []map[string]any
	calls := map[string]string{}
	for _, m := range q.Messages {
		role := m.Role
		var parts []any
		switch role {
		case "system", "developer":
			system = append(system, map[string]string{"text": m.Content})
			continue
		case "tool":
			role = "user"
			name := calls[m.CallID]
			if name == "" {
				return nil
			}
			response := map[string]any{"name": name, "id": m.CallID, "response": map[string]string{"result": m.Content}}
			parts = append(parts, map[string]any{"functionResponse": response})
		case "user", "assistant":
			if role == "assistant" {
				role = "model"
			}
			if m.Content != "" {
				parts = append(parts, map[string]string{"text": m.Content})
			}
			for _, part := range m.Parts {
				switch part.Type {
				case "text":
					parts = append(parts, map[string]string{"text": part.Text})
				case "image_url":
					mime, data := part.media()
					parts = append(parts, map[string]any{"inlineData": map[string]string{"mimeType": mime, "data": data}})
				default:
					return nil
				}
			}
			for _, call := range m.Calls {
				calls[call.ID] = call.Name
				item := map[string]any{"functionCall": map[string]any{"id": call.ID, "name": call.Name, "args": call.Arguments}}
				if prior := p.prior(key{q.client, q.Project, call.ID}); len(prior) > 0 {
					item["thoughtSignature"] = prior[0]
				}
				parts = append(parts, item)
			}
		default:
			return nil
		}
		if len(parts) == 0 {
			return nil
		}
		// Parallel tool responses belong to one user turn.
		if n := len(contents); n > 0 && contents[n-1]["role"] == role {
			contents[n-1]["parts"] = append(contents[n-1]["parts"].([]any), parts...)
		} else {
			contents = append(contents, map[string]any{"role": role, "parts": parts})
		}
	}
	if len(contents) == 0 {
		return nil
	}
	config := map[string]any{"maxOutputTokens": q.MaxTokens}
	if p.temperature != nil {
		config["temperature"] = *p.temperature
	}
	body := map[string]any{"contents": contents, "generationConfig": config}
	if len(system) > 0 {
		body["systemInstruction"] = map[string]any{"parts": system}
	}
	if len(q.Tools) > 0 {
		var declarations []any
		for _, tool := range q.Tools {
			declarations = append(declarations, map[string]any{"name": tool.Name, "description": tool.Description, "parametersJsonSchema": tool.Parameters})
		}
		body["tools"] = []any{map[string]any{"functionDeclarations": declarations}}
	}
	return body
}

func geminiAnswer(data []byte) (Answer, map[string]string, bool) {
	var v struct {
		PromptFeedback struct{ BlockReason string }
		Candidates     []struct {
			FinishReason string
			Content      struct {
				Role  string
				Parts []struct {
					Text             *string
					Thought          bool
					ThoughtSignature string
					FunctionCall     *struct {
						ID, Name string
						Args     map[string]any
					}
				}
			}
		}
		UsageMetadata struct {
			PromptTokenCount, CandidatesTokenCount, ThoughtsTokenCount *int32
		}
	}
	var a Answer
	if json.Unmarshal(data, &v) != nil || v.PromptFeedback.BlockReason != "" || len(v.Candidates) != 1 {
		return a, nil, false
	}
	c := v.Candidates[0]
	if c.FinishReason != "STOP" || c.Content.Role != "" && c.Content.Role != "model" {
		return a, nil, false
	}
	var text strings.Builder
	signatures := map[string]string{}
	for _, part := range c.Content.Parts {
		if part.Thought {
			continue
		}
		if part.FunctionCall != nil && part.Text == nil {
			call := part.FunctionCall
			id := nativeID(call.ID)
			a.Message.Calls = append(a.Message.Calls, Call{id, call.Name, call.Args})
			if part.ThoughtSignature != "" {
				signatures[id] = part.ThoughtSignature
			}
		} else if part.Text != nil && part.FunctionCall == nil {
			text.WriteString(*part.Text)
		} else {
			return Answer{}, nil, false
		}
	}
	a.Message.Content = text.String()
	u := v.UsageMetadata
	a.Usage = nativeUsage(u.PromptTokenCount, u.CandidatesTokenCount, u.ThoughtsTokenCount)
	return a, signatures, true
}
