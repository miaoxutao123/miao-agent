package service

import (
	"encoding/json"
	"strings"
)

func (p *nativeAdapter) ollamaPayload(q Request) map[string]any {
	var messages []any
	names := map[string]string{}
	for _, m := range q.Messages {
		role := m.Role
		if role == "developer" {
			role = "system"
		}
		msg := map[string]any{"role": role, "content": m.Content}
		switch role {
		case "tool":
			if names[m.CallID] == "" {
				return nil
			}
			msg["tool_name"] = names[m.CallID]
		case "user", "system", "assistant":
		default:
			return nil
		}
		if len(m.Parts) > 0 {
			var text strings.Builder
			var images []string
			for _, part := range m.Parts {
				switch part.Type {
				case "text":
					text.WriteString(part.Text)
				case "image_url":
					_, data := part.media()
					images = append(images, data)
				default:
					return nil
				}
			}
			msg["content"] = text.String()
			if len(images) > 0 {
				msg["images"] = images
			}
		}
		if len(m.Calls) > 0 {
			var calls []any
			for _, c := range m.Calls {
				names[c.ID] = c.Name
				calls = append(calls, map[string]any{"function": map[string]any{"name": c.Name, "arguments": c.Arguments}})
			}
			msg["tool_calls"] = calls
		}
		messages = append(messages, msg)
	}
	options := map[string]any{"num_predict": q.MaxTokens}
	if p.temperature != nil {
		options["temperature"] = *p.temperature
	}
	body := map[string]any{"model": p.model, "stream": false, "messages": messages, "options": options}
	if len(q.Tools) > 0 {
		var defs []any
		for _, t := range q.Tools {
			defs = append(defs, map[string]any{"type": "function", "function": t})
		}
		body["tools"] = defs
	}
	return body
}

func ollamaAnswer(data []byte) (Answer, bool) {
	var v struct {
		Done    bool
		Reason  string `json:"done_reason"`
		Input   *int32 `json:"prompt_eval_count"`
		Output  *int32 `json:"eval_count"`
		Message struct {
			Role, Content string
			ToolCalls     []struct {
				ID       string
				Function struct {
					Name      string
					Arguments map[string]any
				}
			} `json:"tool_calls"`
		}
	}
	var a Answer
	if json.Unmarshal(data, &v) != nil || !v.Done || v.Message.Role != "assistant" ||
		v.Reason != "" && v.Reason != "stop" && v.Reason != "tool_calls" ||
		v.Reason == "tool_calls" && len(v.Message.ToolCalls) == 0 {
		return a, false
	}
	a.Message.Content = v.Message.Content
	for _, c := range v.Message.ToolCalls {
		a.Message.Calls = append(a.Message.Calls, Call{nativeID(c.ID), c.Function.Name, c.Function.Arguments})
	}
	a.Usage = nativeUsage(v.Input, v.Output, nil)
	return a, true
}
