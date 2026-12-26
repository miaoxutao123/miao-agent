package service

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func measure(t *testing.T, s *Server, body string, status int) string {
	t.Helper()
	req := httptest.NewRequest("POST", "/v1/context", strings.NewReader(body))
	req.Header.Set("Authorization", "Bearer "+token)
	w := httptest.NewRecorder()
	s.ServeHTTP(w, req)
	if w.Code != status {
		t.Fatalf("expected %d got %d %s", status, w.Code, w.Body)
	}
	return w.Body.String()
}

func TestStrataContext(t *testing.T) {
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer upstream-only" {
			t.Error("missing upstream credential")
		}
		switch r.Method + " " + r.URL.Path {
		case "GET /v1/models":
			w.Write([]byte(`{"data":[{"id":"other","context_length":40},{"id":"test-local","context_length":262144}]}`))
		case "POST /v1/messages/count_tokens":
			var payload map[string]any
			if err := json.NewDecoder(r.Body).Decode(&payload); err != nil {
				t.Error(err)
				return
			}
			wire, _ := json.Marshal(payload)
			for _, part := range []string{`"model":"test-local"`, `"role":"system"`, `"input_schema":{"type":"object"}`,
				`"type":"tool_use"`, `"tool_use_id":"a"`, `"tool_use_id":"b"`, `"type":"tool_result"`, `"text":"调用工具"`, `"input":{"path":"中文.txt"}`} {
				if !strings.Contains(string(wire), part) {
					t.Error("missing", part, string(wire))
				}
			}
			w.Write([]byte(`{"input_tokens":1073}`))
		default:
			t.Error("unexpected request", r.Method, r.URL.Path)
		}
	}))
	defer up.Close()
	t.Setenv("CHAT_ENDPOINT", up.URL+"/v1/chat/completions")
	t.Setenv("CHAT_MODEL", "test-local")
	t.Setenv("SECRET", "upstream-only")
	cfg := testCfg(t)
	cfg.Models["local"] = Model{Protocol: "openai_chat", URL: "CHAT_ENDPOINT", Name: "CHAT_MODEL", Key: "SECRET", Tools: true, TokenCounter: "strata"}
	s, err := New(cfg, ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	measure(t, s, strings.Replace(input, "private", "other", 1), 403)
	measure(t, s, strings.Replace(input, "role:code", "model:cloud", 1), 422)
	req := Request{ID: "req1", Project: "private", Selector: "role:code", MaxTokens: 2048,
		Tools: []Tool{{Name: "read_file", Parameters: map[string]any{"type": "object"}}},
		Messages: []Message{
			{Role: "system", Content: "测试"},
			{Role: "user", Content: "读取两个文件"},
			{Role: "assistant", Content: "调用工具", Calls: []Call{{"a", "read_file", map[string]any{"path": "中文.txt"}}, {"b", "read_file", map[string]any{"path": "b.txt"}}}},
			{Role: "tool", CallID: "a", Content: "a"},
			{Role: "tool", CallID: "b", Content: "b"},
		}}
	body, _ := json.Marshal(req)
	got := measure(t, s, string(body), 200)
	for _, part := range []string{`"input_tokens":1073`, `"window_tokens":262144`, `"max_output_tokens":2048`, `"count_method":"strata"`} {
		if !strings.Contains(got, part) {
			t.Fatal(got)
		}
	}
	if _, _, err := s.lookup(key{"agent", "private", "req1"}); err == nil {
		t.Fatal("preflight used a request id")
	}
}

func TestCounterUnavailableAndByteMode(t *testing.T) {
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		http.Error(w, "private upstream response", 500)
	}))
	defer up.Close()
	s := newChatServer(t, up.URL+"/v1/chat/completions")
	if !strings.Contains(measure(t, s, input, 200), `"count_method":"bytes"`) {
		t.Fatal("expected byte fallback")
	}
	m := s.cfg.Models["local"]
	m.TokenCounter = "strata"
	s.cfg.Models["local"] = m
	if strings.Contains(measure(t, s, input, 502), "private") {
		t.Fatal("leaked upstream body")
	}
}

func TestLocalStrataCatalogFollowsBoundRoute(t *testing.T) {
	cfg := testCfg(t)
	cfg.Projects["private"] = []string{"qwen4", "local", "plain"}
	t.Setenv("REMOTE", "https://example.invalid/v1/chat/completions")
	t.Setenv("LOOPBACK", "http://127.0.0.1:17893/v1/chat/completions")
	t.Setenv("NAME", "upstream-only")
	cfg.Models["qwen4"] = Model{Protocol: "openai_chat", URL: "REMOTE", Name: "NAME", TokenCounter: "strata"}
	cfg.Models["local"] = Model{Protocol: "openai_chat", URL: "LOOPBACK", Name: "NAME", TokenCounter: "strata"}
	cfg.Models["plain"] = Model{Protocol: "openai_chat", URL: "LOOPBACK", Name: "NAME"}
	s, err := New(cfg, ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	t.Setenv("REMOTE", "http://127.0.0.1/v1/chat/completions")
	resp := get(t, s, "/v1/models", 200)
	var catalog map[string]map[string]any
	if err := json.Unmarshal([]byte(resp), &catalog); err != nil {
		t.Fatal(err)
	}
	if catalog["local"]["local_strata"] != true || catalog["qwen4"]["local_strata"] != nil ||
		catalog["plain"]["local_strata"] != nil || strings.Contains(resp, "127.0.0.1") || strings.Contains(resp, "upstream-only") {
		t.Fatal("local review must require the original loopback Strata adapter without exposing its endpoint")
	}
}
