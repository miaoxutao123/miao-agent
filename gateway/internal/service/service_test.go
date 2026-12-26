package service

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"log"
	"net"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
)

const token = "local-test-token-only-123456789"

func testCfg(t *testing.T) Config {
	t.Helper()
	t.Setenv("GATEWAY_TEST", token)
	return Config{Listen: "127.0.0.1:8721", MaxInflight: 4, Deadline: 5,
		Clients:  map[string]Client{"agent": {"GATEWAY_TEST", "private"}},
		Projects: map[string][]string{"private": {"local"}},
		Roles:    map[string][]string{"code": {"cloud", "local"}},
		Models:   map[string]Model{"local": {Protocol: "mock", Tools: true}, "cloud": {Protocol: "mock", Tools: true}}}
}

const input = `{"request_id":"req1","project_id":"private","role_or_model":"role:code","messages":[{"role":"user","content":"test"}],"max_output_tokens":200}`

func TestOfficialCredentialIsolation(t *testing.T) {
	cfg := testCfg(t)
	cfg.Models["local"] = Model{Protocol: "openai_chat", Key: "MIAO_OPENAI_KEY", URL: "TEST_URL", Name: "TEST_MODEL"}
	t.Setenv("TEST_URL", "https://api.openai.com/v1/chat/completions")
	t.Setenv("TEST_MODEL", "example")
	t.Setenv("MIAO_STRATA_KEY", "fixture")
	t.Setenv("MIAO_OPENAI_KEY", "fixture")
	if cfg.validate() == nil {
		t.Fatal("accepted a shared local credential")
	}
	t.Setenv("MIAO_OPENAI_KEY", "different")
	if err := cfg.validate(); err != nil {
		t.Fatal(err)
	}
	t.Setenv("TEST_URL", "https://example.invalid/v1/chat/completions")
	if cfg.validate() == nil {
		t.Fatal("official credential routed to custom endpoint")
	}
}

func post(t *testing.T, s *Server, body string, code int) string {
	t.Helper()
	req := httptest.NewRequest("POST", "/v1/inference", strings.NewReader(body))
	req.Header.Set("Authorization", "Bearer "+token)
	w := httptest.NewRecorder()
	s.ServeHTTP(w, req)
	if w.Code != code {
		t.Fatalf("expected %d got %d, %s", code, w.Code, w.Body)
	}
	return w.Body.String()
}
func TestPrivacyAndDedup(t *testing.T) {
	cfg := testCfg(t)
	s, err := New(cfg, ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	post(t, s, strings.Replace(input, "private", "other", 1), 403)
	post(t, s, strings.Replace(input, "role:code", "model:cloud", 1), 422)
	first := post(t, s, input, 200)
	if !strings.Contains(first, `"model":"local"`) || !strings.Contains(first, "event: completed") {
		t.Fatal(first)
	}
	duplicate := post(t, s, input, 409)
	if !strings.Contains(duplicate, "completed") {
		t.Fatal(duplicate)
	}
	mismatch := post(t, s, strings.Replace(input, "test", "edited", 1), 409)
	if !strings.Contains(mismatch, "request_conflict") {
		t.Fatal(mismatch)
	}
}

func TestModelCatalogExposesProjectQuotesOnly(t *testing.T) {
	cfg := testCfg(t)
	cfg.Projects["private"] = []string{"local", "priced"}
	cfg.Models["priced"] = Model{
		Protocol: "mock", Tools: true, Window: 65536, Price: &Price{Input: 123, Output: 456},
		URL: "PRIVATE_ENDPOINT", Key: "PRIVATE_SECRET", Name: "PRIVATE_UPSTREAM",
	}
	s, err := New(cfg, ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	var catalog map[string]map[string]any
	if err := json.Unmarshal([]byte(get(t, s, "/v1/models", 200)), &catalog); err != nil {
		t.Fatal(err)
	}
	if len(catalog) != 2 || catalog["local"] == nil || catalog["priced"] == nil {
		t.Fatal("catalog must contain only the two visible aliases")
	}
	for alias, row := range catalog {
		if len(row) != 12 {
			t.Fatalf("unexpected metadata field count for %s", alias)
		}
		for _, field := range []string{"tools", "max_inflight", "inflight", "queued", "price", "window_tokens", "subscription", "via_proxy", "reliability", "local_endpoint", "operation", "input_modalities"} {
			if _, ok := row[field]; !ok {
				t.Fatalf("missing %s for %s", field, alias)
			}
		}
	}
	if catalog["local"]["price"] != nil || catalog["local"]["window_tokens"] != float64(0) {
		t.Fatal("unconfigured price or window was invented")
	}
	price, ok := catalog["priced"]["price"].(map[string]any)
	if !ok || len(price) != 2 || price["input_micros_per_million"] != float64(123) ||
		price["output_micros_per_million"] != float64(456) || catalog["priced"]["window_tokens"] != float64(65536) {
		t.Fatal("quote did not match configured price and window")
	}
}

type diagnosticTransport struct {
	dial error
	code int
}

func (tr diagnosticTransport) RoundTrip(*http.Request) (*http.Response, error) {
	if tr.dial != nil {
		return nil, &net.OpError{Op: "dial", Err: tr.dial}
	}
	return &http.Response{StatusCode: tr.code, Body: io.NopCloser(strings.NewReader("private response"))}, nil
}

func TestRejectedDiagnosticsOnlyExposeCategory(t *testing.T) {
	var buf strings.Builder
	defer log.SetOutput(log.Writer())
	defer log.SetFlags(log.Flags())
	log.SetOutput(&buf)
	log.SetFlags(0)
	for _, test := range []struct {
		tr   diagnosticTransport
		want string
	}{
		{diagnosticTransport{dial: &net.DNSError{Name: "private.example", Err: "private dns"}}, "dns"},
		{diagnosticTransport{dial: context.DeadlineExceeded}, "dial_timeout"},
		{diagnosticTransport{dial: errors.New("private connection detail")}, "connect"},
		{diagnosticTransport{code: 429}, "http_429"},
		{diagnosticTransport{code: 200}, ""},
	} {
		buf.Reset()
		p := Chat{client: &http.Client{Transport: test.tr}, url: "https://private.example/", token: "private key"}
		_, err := p.post(context.Background(), []byte("private request"), nil,
			func(io.Reader, Emit) (Answer, error) { return Answer{}, nil })
		if test.want == "" {
			if err != nil || buf.Len() != 0 {
				t.Fatal("logged a successful request")
			}
		} else if err != errRejected || buf.String() != "upstream_rejected "+test.want+"\n" {
			t.Fatalf("unexpected rejection or unsafe diagnostic for %s", test.want)
		}
	}
}

func TestRestart(t *testing.T) {
	cfg := testCfg(t)
	p := filepath.Join(t.TempDir(), "requests.db")
	s, err := New(cfg, p)
	if err != nil {
		t.Fatal(err)
	}
	k := key{"agent", "private", "stale"}
	ok, err := s.register(k, "digest", "local", nil)
	if !ok || err != nil {
		t.Fatal(err)
	}
	s.Close()
	s, err = New(cfg, p)
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	v, _, err := s.lookup(k)
	if err != nil || v["state"] != "unknown" {
		t.Fatal(v, err)
	}
	ok, err = s.register(k, "digest", "local", nil)
	if ok || err != nil {
		t.Fatal("duplicate restart")
	}
}
func TestTruncatedTool(t *testing.T) {
	for _, stream := range []string{
		"data: [DONE]\n",
		`data: {"choices":[{"delta":{},"finish_reason":"stop"}]}` + "\n",
		`data: {"choices":[{"delta":{},"finish_reason":"length"}]}` + "\ndata: [DONE]\n",
		`data: {"choices":[{"delta":{"tool_calls":[{"id":"a","index":0,"function":{"name":"write_file","arguments":"{"}}]},"finish_reason":"tool_calls"}]}` + "\ndata: [DONE]\n",
	} {
		if _, err := parseStream(strings.NewReader(stream), func(string, any) error { return nil }); err == nil {
			t.Fatalf("accepted incomplete request: %s", stream)
		}
	}
}
func TestChatWithParallelCalls(t *testing.T) {
	var count atomic.Int32
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		count.Add(1)
		if r.Header.Get("Authorization") != "Bearer upstream-only" {
			t.Error("wrong credentials")
		}
		var payload map[string]any
		if json.NewDecoder(r.Body).Decode(&payload) != nil || payload["model"] != "sample" {
			t.Error(payload)
		}
		w.Header().Set("Content-Type", "text/event-stream")
		w.Write([]byte(`data: {"choices":[{"delta":{"tool_calls":[{"index":1,"id":"b","function":{"name":"glob","arguments":"{"}},{"index":0,"id":"a","function":{"name":"read_file","arguments":"{}"}}]}}]}

data: {"choices":[{"delta":{"tool_calls":[{"index":1,"function":{"arguments":"}"}}]},"finish_reason":"tool_calls"}]}

data: {"choices":[],"usage":{"total_tokens":10}}

data: [DONE]

`))
	}))
	defer up.Close()
	a, err := (Chat{client: up.Client(), url: up.URL, token: "upstream-only", model: "sample"}).Generate(context.Background(), Request{}, func(string, any) error { return nil })
	if err != nil || count.Load() != 1 || len(a.Message.Calls) != 2 || a.Message.Calls[0].ID != "a" || a.Message.Calls[1].ID != "b" || len(a.Usage) == 0 {
		t.Fatal(a, err)
	}
}
