package service

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

// Keep each provider call in flight until the test explicitly frees its slot.
type queuedCall struct {
	id      string
	release chan struct{}
}
type queueProbe chan queuedCall

func (p queueProbe) Generate(ctx context.Context, q Request, _ Emit) (Answer, error) {
	call := queuedCall{q.ID, make(chan struct{})}
	p <- call
	select {
	case <-ctx.Done():
		return Answer{}, ctx.Err()
	case <-call.release:
		return Answer{Message: Message{Role: "assistant", Content: "ok"}}, nil
	}
}

func (p queueProbe) started(t *testing.T, id string) chan struct{} {
	t.Helper()
	select {
	case call := <-p:
		if call.id != id {
			t.Fatalf("started %s, want %s", call.id, id)
		}
		return call.release
	case <-time.After(2 * time.Second):
		t.Fatalf("%s did not start", id)
		return nil
	}
}

func queueFixture(t *testing.T, slots, limit int) (*Server, queueProbe) {
	t.Helper()
	cfg := testCfg(t)
	cfg.MaxInflight, cfg.MaxQueue = slots, limit
	cfg.Projects["private"] = []string{"local", "cloud"}
	for alias := range cfg.Models {
		cfg.Models[alias] = Model{Protocol: "mock", MaxInflight: 1}
	}
	s, err := New(cfg, ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(s.Close)
	p := make(queueProbe, 8)
	s.providers["local"], s.providers["cloud"] = p, p
	return s, p
}

func queueBody(id, alias string) string {
	return strings.NewReplacer("req1", id, "role:code", "model:"+alias).Replace(input)
}

// Observe the public queue before submitting the next request.
func waitQueue(t *testing.T, s *Server, alias string, running, queued int) {
	t.Helper()
	deadline := time.Now().Add(2 * time.Second)
	for {
		var models map[string]struct{ Inflight, Queued int }
		snapshot := get(t, s, "/v1/models", 200)
		if err := json.Unmarshal([]byte(snapshot), &models); err != nil {
			t.Fatal(err)
		}
		if m, ok := models[alias]; ok && m.Inflight == running && m.Queued == queued {
			return
		}
		if time.Now().After(deadline) {
			t.Fatalf("want %s running=%d queued=%d, got %s", alias, running, queued, snapshot)
		}
		time.Sleep(time.Millisecond)
	}
}

func expectReply(t *testing.T, done <-chan *httptest.ResponseRecorder, code int, contains string) {
	t.Helper()
	select {
	case w := <-done:
		if w.Code != code || !strings.Contains(w.Body.String(), contains) {
			t.Fatalf("want %d with %q, got %d %s", code, contains, w.Code, w.Body)
		}
	case <-time.After(2 * time.Second):
		t.Fatalf("missing response, want %d with %q", code, contains)
	}
}

func TestQueueBoundDedupAndCancelBeforeRegistration(t *testing.T) {
	s, p := queueFixture(t, 1, 2)
	active := startRequest(s, queueBody("running", "local"))
	release := p.started(t, "running")
	body := queueBody("waiting", "local")
	waiting := startRequest(s, body)
	waitQueue(t, s, "local", 1, 1)
	// A duplicate must not take the last queue position, even for a different alias.
	for _, dup := range []string{body, queueBody("waiting", "cloud")} {
		expectReply(t, startRequest(s, dup), 429, "busy")
	}
	second := startRequest(s, queueBody("second", "local"))
	waitQueue(t, s, "local", 1, 2)
	expectReply(t, startRequest(s, queueBody("overflow", "cloud")), 429, "busy")
	get(t, s, "/v1/requests/overflow", 404)
	get(t, s, "/v1/requests/waiting", 404)

	r := httptest.NewRequest("POST", "/v1/requests/waiting/cancel", nil)
	r.Header.Set("Authorization", "Bearer "+token)
	w := httptest.NewRecorder()
	s.ServeHTTP(w, r)
	if w.Code != 202 || !strings.Contains(w.Body.String(), `"cancel_requested":true`) {
		t.Fatal(w.Code, w.Body)
	}
	expectReply(t, waiting, 429, "queue_cancelled")
	waitQueue(t, s, "local", 1, 1)
	get(t, s, "/v1/requests/waiting", 404)
	retry := startRequest(s, body)
	waitQueue(t, s, "local", 1, 2)
	close(release)
	close(p.started(t, "second"))
	close(p.started(t, "waiting"))
	for _, done := range []<-chan *httptest.ResponseRecorder{active, second, retry} {
		expectReply(t, done, 200, "event: completed")
	}
	waitQueue(t, s, "local", 0, 0)
	post(t, s, body, 409)
}

func TestQueueCompletedDuplicateSkipsWait(t *testing.T) {
	s, p := queueFixture(t, 1, 1)
	body := queueBody("previous", "local")
	first := startRequest(s, body)
	close(p.started(t, "previous"))
	expectReply(t, first, 200, "event: completed")

	active := startRequest(s, queueBody("running", "local"))
	release := p.started(t, "running")
	expectReply(t, startRequest(s, body), 409, `"state":"completed"`)
	expectReply(t, startRequest(s, strings.Replace(body, "test", "edited", 1)), 409, "request_conflict")
	next := startRequest(s, queueBody("next", "local"))
	waitQueue(t, s, "local", 1, 1)
	close(release)
	close(p.started(t, "next"))
	expectReply(t, active, 200, "event: completed")
	expectReply(t, next, 200, "event: completed")
}

func TestQueueBypassesSaturatedModel(t *testing.T) {
	s, p := queueFixture(t, 2, 2)
	local := startRequest(s, queueBody("local1", "local"))
	releaseLocal := p.started(t, "local1")
	cloud := startRequest(s, queueBody("cloud1", "cloud"))
	releaseCloud := p.started(t, "cloud1")
	nextLocal := startRequest(s, queueBody("local2", "local"))
	waitQueue(t, s, "local", 1, 1)
	nextCloud := startRequest(s, queueBody("cloud2", "cloud"))
	waitQueue(t, s, "cloud", 1, 1)
	close(releaseCloud)
	close(p.started(t, "cloud2"))
	expectReply(t, cloud, 200, "event: completed")
	expectReply(t, nextCloud, 200, "event: completed")
	waitQueue(t, s, "local", 1, 1)
	waitQueue(t, s, "cloud", 0, 0)
	close(releaseLocal)
	close(p.started(t, "local2"))
	expectReply(t, local, 200, "event: completed")
	expectReply(t, nextLocal, 200, "event: completed")
}

func TestQueuePriority(t *testing.T) {
	s, p := queueFixture(t, 1, 3)
	active := startRequest(s, queueBody("running", "local"))
	release := p.started(t, "running")
	done := make(chan *httptest.ResponseRecorder, 3)
	for i, priority := range []string{"background", "interactive", "review"} {
		r := httptest.NewRequest("POST", "/v1/inference", strings.NewReader(queueBody(priority, "local")))
		r.Header.Set("Authorization", "Bearer "+token)
		r.Header.Set("X-Miao-Priority", priority)
		go func() {
			w := httptest.NewRecorder()
			s.ServeHTTP(w, r)
			done <- w
		}()
		waitQueue(t, s, "local", 1, i+1)
	}
	close(release)
	expectReply(t, active, 200, "event: completed")
	for _, id := range []string{"review", "interactive", "background"} {
		close(p.started(t, id))
		expectReply(t, done, 200, "event: completed")
	}
}

func TestByteEstimateCompletionLimitAndBudget(t *testing.T) {
	var calls atomic.Int32
	wire, release := make(chan []byte, 1), make(chan struct{})
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if calls.Add(1) != 1 || r.URL.Path != "/v1/chat/completions" || r.Method != "POST" {
			t.Error("unexpected upstream request", r.Method, r.URL.Path)
			w.WriteHeader(400)
			return
		}
		raw, err := io.ReadAll(r.Body)
		if err != nil {
			t.Error(err)
		}
		wire <- raw
		<-release
		chatResult(w, `{"prompt_tokens":10,"completion_tokens":2}`)
	}))
	defer up.Close()
	t.Setenv("CHAT_ENDPOINT", up.URL+"/v1/chat/completions")
	t.Setenv("CHAT_MODEL", "chat")
	cfg := testCfg(t)
	cfg.Models["local"] = Model{Protocol: "openai_chat", URL: "CHAT_ENDPOINT", Name: "CHAT_MODEL", TokenCounter: "byte_estimate", Window: 8192, MaxCompletionTokens: true, Price: &Price{Input: 1000000, Output: 2000000}}
	cfg.Budgets = map[string]int64{"private": 1000}
	s, err := New(cfg, ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	body := strings.Replace(input, "test", "修复测试", 1)
	var quote struct {
		Method string `json:"count_method"`
		Window int    `json:"window_tokens"`
		Input  int    `json:"input_tokens"`
		Output int    `json:"max_output_tokens"`
	}
	measured := measure(t, s, body, 200)
	if json.Unmarshal([]byte(measured), &quote) != nil || quote.Method != "byte_estimate" || quote.Window != 8192 || quote.Output != 200 || calls.Load() != 0 {
		t.Fatal(measured, calls.Load())
	}
	done := startRequest(s, body)
	func() {
		defer close(release)
		select {
		case raw := <-wire:
			var sent map[string]json.RawMessage
			if json.Unmarshal(raw, &sent) != nil || string(sent["max_completion_tokens"]) != "200" || sent["max_tokens"] != nil || !strings.Contains(string(sent["stream_options"]), `"include_usage":true`) {
				t.Fatal(string(raw))
			}
			if quote.Input != len(raw)+64 {
				t.Fatalf("estimate %d for %d UTF-8 wire bytes", quote.Input, len(raw))
			}
		case w := <-done:
			t.Fatal(w.Code, w.Body)
		}
		if u := totals(t, s); u.Reserved != int64(quote.Input+400) || u.Spent != 0 {
			t.Fatal(u)
		}
		second := strings.Replace(body, "req1", "other", 1)
		measure(t, s, second, 200)
		if !strings.Contains(post(t, s, second, 429), "budget_exceeded") {
			t.Fatal("missing budget rejection")
		}
		get(t, s, "/v1/requests/other", 404)
	}()
	expectReply(t, done, 200, "event: completed")
	if u := totals(t, s); u.Reserved != 0 || u.Spent != 14 || u.Models[0].Input != 10 || u.Models[0].Output != 2 || calls.Load() != 1 {
		t.Fatal(u, calls.Load())
	}
}

func TestZeroPriceLoopbackInMixedProject(t *testing.T) {
	cfg := pricedConfig(t, func(w http.ResponseWriter, r *http.Request) {
		chatResult(w, `{"prompt_tokens":10,"completion_tokens":200}`)
	})
	cfg.Projects["private"] = []string{"local", "qwen4"}
	qwen := cfg.Models["local"]
	qwen.Price = &Price{}
	cfg.Models["qwen4"] = qwen
	s, err := New(cfg, ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	// Use the entire 410-micro budget, then run the local alias at zero cost.
	for _, alias := range []string{"local", "qwen4"} {
		body := queueBody(alias, alias)
		measure(t, s, body, 200)
		post(t, s, body, 200)
	}
	blocked := queueBody("blocked", "local")
	measure(t, s, blocked, 200)
	post(t, s, blocked, 429)
	u := totals(t, s)
	if u.Spent != 410 || u.Reserved != 0 || len(u.Models) != 2 {
		t.Fatal(u)
	}
	if m := u.Models[1]; m.Model != "qwen4" || m.Cost == nil || *m.Cost != 0 || m.Metered != 1 || m.Output != 200 {
		t.Fatal(m)
	}

	qwen.URL = "QWEN_TEST_ENDPOINT"
	cfg.Models["qwen4"] = qwen
	for _, endpoint := range []string{"https://example.invalid/v1/chat/completions", "https://127.0.0.1.example.invalid/v1/chat/completions", "https://192.0.2.1/v1/chat/completions"} {
		t.Setenv(qwen.URL, endpoint)
		if cfg.validate() == nil {
			t.Errorf("zero cost allowed for %s", endpoint)
		}
	}
	t.Setenv(qwen.URL, "http://[::1]:8080/v1/chat/completions")
	if err := cfg.validate(); err != nil {
		t.Fatal(err)
	}
	qwen.Price = &Price{Output: 1}
	cfg.Models["qwen4"] = qwen
	if cfg.validate() == nil {
		t.Error("partially free pricing must be rejected")
	}
}
