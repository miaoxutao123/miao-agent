package service

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"math"
	"net/http"
	"strings"
	"time"
)

type measurement struct {
	model, fingerprint string
	input, window      int
	until              time.Time
}

// Remember only a short-lived route and a digest of the measured input. A
// preflight never reserves an ID, generation slot or project funds.
func (s *Server) measure(w http.ResponseWriter, r *http.Request, q Request, k key) {
	s.mu.Lock()
	alias, prior := s.route(k, q)
	allowed := s.candidates(q)
	reason := ""
	if len(allowed) > 0 && prior.model == "" && alias != allowed[0] {
		reason = "busy"
		if s.retryAfter[allowed[0]].After(time.Now()) {
			reason = "upstream_rate_limited"
		}
	}
	s.mu.Unlock()
	if alias == "" {
		fail(w, 422, "no_allowed_model")
		return
	}
	// Only uncommitted role requests may switch providers. Each candidate is
	// measured with its own tokenizer before the chosen route is pinned.
	aliases := []string{alias}
	if prior.model == "" {
		for _, other := range allowed {
			if other != alias {
				aliases = append(aliases, other)
			}
		}
	}
	var m measurement
	var result map[string]any
	for _, name := range aliases {
		if len(aliases) > 1 {
			s.mu.Lock()
			until := s.retryAfter[name]
			s.mu.Unlock()
			if until.After(time.Now()) {
				if reason == "" {
					reason = "upstream_rate_limited"
				}
				continue
			}
		}
		m, result = s.count(r.Context(), q, name)
		if result == nil {
			if r.Context().Err() != nil {
				return
			}
			reason = "token_counter_unavailable"
			continue
		}
		if len(aliases) > 1 && s.cfg.Budgets[q.Project] > 0 {
			_, problem, err := s.reserve(q, name, m)
			if err != nil {
				fail(w, 503, "ledger_unavailable")
				return
			}
			if problem != "" {
				result = nil
				reason = problem
				continue
			}
		}
		if name != allowed[0] && reason != "" {
			result["fallback_from"] = allowed[0]
			result["fallback_reason"] = reason
		}
		break
	}
	if result == nil {
		code := 429
		if reason == "token_counter_unavailable" {
			code = 502
		} else if reason == "input_too_large" {
			code = 422
		}
		fail(w, code, reason)
		return
	}
	now := time.Now()
	m.until = now.Add(5 * time.Minute)
	s.mu.Lock()
	for id, item := range s.measured {
		if !now.Before(item.until) {
			delete(s.measured, id)
		}
	}
	s.measured[k] = m
	s.mu.Unlock()
	send(w, 200, result)
}

// Compressed file size alone can severely underestimate image token cost.
func (s *Server) byteEstimate(q Request, alias string) int {
	body := s.providers[alias].(interface{ body(Request) []byte }).body(q)
	if body == nil {
		return 0
	}
	return len(body) + 64 + q.imageEstimate
}

func (s *Server) count(ctx context.Context, q Request, alias string) (measurement, map[string]any) {
	result := map[string]any{"model": alias, "count_method": "bytes"}
	config := s.cfg.Models[alias]
	m := measurement{model: alias, window: config.Window}
	if config.TokenCounter == "byte_estimate" {
		// Local conservative estimate for providers without a count endpoint.
		// The ledger always settles using the actual usage on completion.
		m.input = s.byteEstimate(q, alias)
		if m.input == 0 {
			return measurement{}, nil
		}
		result = map[string]any{"model": alias, "count_method": config.TokenCounter,
			"window_tokens": config.Window, "input_tokens": m.input, "max_output_tokens": q.MaxTokens}
		if q.imageEstimate > 0 {
			result["estimated"] = true
			result["image_token_estimate"] = q.imageEstimate
		}
	} else if config.TokenCounter == "strata" {
		// A cold Strata backend may need to load its weights before counting.
		wait := 75 * time.Second
		if len(s.candidates(q)) > 1 {
			wait = 10 * time.Second
		}
		ctx, cancel := context.WithTimeout(ctx, wait)
		defer cancel()
		p := s.providers[alias].(Chat)
		window, count := p.strataTokens(ctx, q)
		if window < 1 || count < 1 || count > math.MaxInt32-q.imageEstimate {
			return measurement{}, nil
		}
		m.input = count + q.imageEstimate
		m.window = window
		result = map[string]any{
			"model": alias, "count_method": "strata", "window_tokens": window,
			"input_tokens": m.input, "max_output_tokens": q.MaxTokens,
		}
		if q.imageEstimate != 0 {
			result["count_method"] = "strata_image_estimate"
			result["estimated"] = true
			result["strata_tokens"] = count
			result["image_token_estimate"] = q.imageEstimate
		}
	}
	q.Selector = "model:" + alias
	m.fingerprint = digest(q)
	return m, result
}

// Strata exposes its tokenizer through the Messages endpoint. Map both sides
// of a call, including parallel calls, without adding an extra chat turn.
func (p Chat) countBody(q Request) []byte {
	body := p.messagesPayload(q)
	if body == nil {
		return nil
	}
	b, _ := json.Marshal(body)
	return b
}

func (p Chat) messagesPayload(q Request) map[string]any {
	var messages []any
	for _, m := range q.Messages {
		role := m.Role
		var content any = m.Content
		if m.Parts != nil {
			var blocks []any
			for _, p := range m.Parts {
				switch p.Type {
				case "text":
					blocks = append(blocks, map[string]string{"type": "text", "text": p.Text})
				case "image_url":
					mime, data := p.media()
					blocks = append(blocks, map[string]any{"type": "image", "source": map[string]string{
						"type": "base64", "media_type": mime, "data": data,
					}})
				default:
					return nil
				}
			}
			content = blocks
		} else if len(m.Calls) != 0 {
			var blocks []any
			if m.Content != "" {
				blocks = append(blocks, map[string]any{"type": "text", "text": m.Content})
			}
			for _, c := range m.Calls {
				blocks = append(blocks, map[string]any{"type": "tool_use", "id": c.ID, "name": c.Name, "input": c.Arguments})
			}
			content = blocks
		} else if role == "tool" {
			role = "user"
			content = []any{map[string]any{"type": "tool_result", "tool_use_id": m.CallID, "content": m.Content}}
		}
		messages = append(messages, map[string]any{"role": role, "content": content})
	}
	body := map[string]any{"model": p.model, "messages": messages}
	if len(q.Tools) > 0 {
		var defs []any
		for _, t := range q.Tools {
			defs = append(defs, map[string]any{"name": t.Name, "description": t.Description, "input_schema": t.Parameters})
		}
		body["tools"] = defs
	}
	return body
}

func (p Chat) strataTokens(ctx context.Context, q Request) (int, int) {
	base, ok := strings.CutSuffix(p.url, "/chat/completions")
	if !ok {
		return 0, 0
	}
	fetch := func(method, path string, body []byte, out any) bool {
		req, err := http.NewRequestWithContext(ctx, method, base+path, bytes.NewReader(body))
		if err != nil {
			return false
		}
		if p.token != "" {
			req.Header.Set("Authorization", "Bearer "+p.token)
		}
		if body != nil {
			req.Header.Set("Content-Type", "application/json")
		}
		resp, err := p.client.Do(req)
		if err != nil {
			return false
		}
		defer resp.Body.Close()
		return resp.StatusCode == http.StatusOK && json.NewDecoder(io.LimitReader(resp.Body, 1<<20)).Decode(out) == nil
	}
	var models struct {
		Data []struct {
			ID     string
			Window int `json:"context_length"`
		}
	}
	var result struct {
		Input int `json:"input_tokens"`
	}
	if fetch("GET", "/models", nil, &models) {
		for _, m := range models.Data {
			if m.ID == p.model && m.Window > 0 {
				if body := p.countBody(q); body != nil && fetch("POST", "/messages/count_tokens", body, &result) {
					return m.Window, result.Input
				}
			}
		}
	}
	return 0, 0
}
