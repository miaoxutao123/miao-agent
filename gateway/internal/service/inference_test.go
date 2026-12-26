package service

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

func newChatServer(t *testing.T, url string) *Server {
	t.Helper()
	cfg := testCfg(t)
	cfg.MaxInflight = 1
	cfg.Models["local"] = Model{Protocol: "openai_chat", Tools: true, URL: "CHAT_ENDPOINT", Name: "CHAT_MODEL"}
	t.Setenv("CHAT_ENDPOINT", url)
	t.Setenv("CHAT_MODEL", "test-local")
	s, err := New(cfg, ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(s.Close)
	return s
}

func TestThrottleExcludesFurtherCallsUntilRetryAfter(t *testing.T) {
	var calls atomic.Int32
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		w.Header().Set("Retry-After", "60")
		w.WriteHeader(429)
	}))
	defer up.Close()
	s := newChatServer(t, up.URL)
	post(t, s, input, 200)
	q := strings.Replace(input, "req1", "fresh", 1)
	if body := post(t, s, q, 429); !strings.Contains(body, "upstream_rate_limited") || calls.Load() != 1 {
		t.Fatal("sent a second request during upstream cooldown")
	}
	s.mu.Lock()
	s.retryAfter["local"] = time.Now().Add(-time.Second)
	s.mu.Unlock()
	post(t, s, q, 200)
	if calls.Load() != 2 {
		t.Fatal("eligible request not sent after cooldown")
	}
}

func TestFailureClassification(t *testing.T) {
	for _, tc := range []struct {
		name  string
		code  int
		state string
	}{
		{"connection_refused", 0, "rejected"},
		{"invalid_key", 401, "rejected"},
		{"invalid_args", 422, "rejected"},
		{"rate_limited", 429, "rejected"},
		{"upstream_crash", 500, "unknown"},
		{"no_final_event", 200, "interrupted"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				http.Error(w, "private body", tc.code)
			}))
			if tc.code == 0 {
				up.Close()
			} else {
				defer up.Close()
			}
			s := newChatServer(t, up.URL)
			got := post(t, s, input, 200)
			state, _, err := s.lookup(key{"agent", "private", "req1"})
			if err != nil || state["state"] != tc.state || !strings.Contains(got, "event: error") || !strings.Contains(got, `"data":"`+tc.state+`"`) || strings.Contains(got, "private body") {
				t.Fatalf("expected %s without response body, got %s state=%v err=%v", tc.state, got, state, err)
			}
		})
	}
}

type blockingAdapter struct {
	started chan struct{}
	release chan struct{}
	count   atomic.Int32
}

func (a *blockingAdapter) Generate(ctx context.Context, _ Request, _ Emit) (Answer, error) {
	if a.count.Add(1) == 1 {
		close(a.started)
	}
	select {
	case <-ctx.Done():
		return Answer{}, ctx.Err()
	case <-a.release:
		return Answer{Message: Message{Role: "assistant", Content: "ok"}}, nil
	}
}

func TestDedupWhileSaturated(t *testing.T) {
	cfg := testCfg(t)
	cfg.MaxInflight = 1
	s, err := New(cfg, ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	a := &blockingAdapter{started: make(chan struct{}), release: make(chan struct{})}
	s.providers["local"] = a
	first := make(chan int, 1)
	go func() {
		req := httptest.NewRequest("POST", "/v1/inference", strings.NewReader(input))
		req.Header.Set("Authorization", "Bearer "+token)
		w := httptest.NewRecorder()
		s.ServeHTTP(w, req)
		first <- w.Code
	}()
	<-a.started
	defer func() {
		close(a.release)
		if code := <-first; code != 200 {
			t.Errorf("initial request: %d", code)
		}
	}()

	var group sync.WaitGroup
	for i := 0; i < 19; i++ {
		group.Add(1)
		go func() {
			defer group.Done()
			req := httptest.NewRequest("POST", "/v1/inference", strings.NewReader(input))
			req.Header.Set("Authorization", "Bearer "+token)
			w := httptest.NewRecorder()
			s.ServeHTTP(w, req)
			if w.Code != 409 || !strings.Contains(w.Body.String(), `"state":"running"`) {
				t.Errorf("expected in-flight duplicate, got %d %s", w.Code, w.Body.String())
			}
		}()
	}
	group.Wait()
	if a.count.Load() != 1 {
		t.Fatalf("dispatched %d times", a.count.Load())
	}
	post(t, s, strings.Replace(input, "req1", "req2", 1), 429)
	post(t, s, strings.Replace(input, "test", "conflict", 1), 409)
}

func TestDeadlineIsNotOwnerCancellation(t *testing.T) {
	for _, tc := range []struct {
		name, want string
	}{{"deadline", "unknown"}, {"cancel", "cancel_requested"}} {
		t.Run(tc.name, func(t *testing.T) {
			s, err := New(testCfg(t), ":memory:")
			if err != nil {
				t.Fatal(err)
			}
			defer s.Close()
			a := &blockingAdapter{started: make(chan struct{})}
			s.providers["local"] = a
			ctx, cancel := context.WithTimeout(context.Background(), time.Second)
			defer cancel()
			if tc.name == "deadline" {
				var expire context.CancelFunc
				ctx, expire = context.WithDeadline(ctx, time.Now().Add(-time.Second))
				defer expire()
			}
			w := httptest.NewRecorder()
			req := httptest.NewRequestWithContext(ctx, "POST", "/v1/inference", strings.NewReader(input))
			req.Header.Set("Authorization", "Bearer "+token)
			done := make(chan struct{})
			go func() { s.ServeHTTP(w, req); close(done) }()
			if tc.name == "cancel" {
				select {
				case <-a.started:
				case <-done:
					t.Fatal("admission failed")
				}
				postCancel := httptest.NewRequest("POST", "/v1/requests/req1/cancel", nil)
				postCancel.Header.Set("Authorization", "Bearer "+token)
				cancelled := httptest.NewRecorder()
				s.ServeHTTP(cancelled, postCancel)
				if cancelled.Code != 202 {
					t.Error(cancelled.Code)
				}
			}
			<-done
			if !strings.Contains(w.Body.String(), `"data":"`+tc.want+`"`) {
				t.Fatal(w.Body.String())
			}
		})
	}
}

func TestStrataToolFragmentRoundTrip(t *testing.T) {
	stream := `: keep-alive

data: {"choices":[{"delta":{"role":"assistant","content":""}}]}

data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"read-1","type":"function","function":{"name":"read_file","arguments":""}}]}}]}

data: {"choices":[{"delta":{"tool_calls":[{"index":1,"id":"search-2","type":"function","function":{"name":"grep","arguments":""}}]}}]}

data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"{\"path\":\"中文"}}]}}]}

data: {"choices":[{"delta":{"tool_calls":[{"index":1,"function":{"arguments":"{\"query\":\"搜索\"}"}}]}}]}

data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":" 样本.txt\"}"}}]}}]}

data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}],"usage":{"total_tokens":127}}

data: [DONE]

`
	ans, err := parseStream(strings.NewReader(stream), func(string, any) error { return nil })
	if err != nil || len(ans.Message.Calls) != 2 || string(ans.Usage) != `{"total_tokens":127}` {
		t.Fatal(ans, err)
	}
	call := ans.Message.Calls[0]
	if call.ID != "read-1" || call.Name != "read_file" || call.Arguments["path"] != "中文 样本.txt" {
		t.Fatal(call)
	}
	second := ans.Message.Calls[1]
	if second.ID != "search-2" || second.Name != "grep" || second.Arguments["query"] != "搜索" {
		t.Fatal(second)
	}
	replay := (Chat{model: "local"}).body(Request{Messages: []Message{
		ans.Message,
		{Role: "tool", CallID: call.ID, Content: `{"status":"ok"}`},
		{Role: "tool", CallID: second.ID, Content: `{"status":"denied"}`},
	}})
	var sent struct {
		Messages []struct {
			Calls  []wireCall `json:"tool_calls"`
			CallID string     `json:"tool_call_id"`
		} `json:"messages"`
	}
	if err := json.Unmarshal(replay, &sent); err != nil {
		t.Fatal(err)
	}
	wire := sent.Messages[0].Calls[0]
	if wire.ID != sent.Messages[1].CallID || wire.Function.Arguments != `{"path":"中文 样本.txt"}` || sent.Messages[0].Calls[1].ID != sent.Messages[2].CallID {
		t.Fatal(string(replay))
	}
}

func TestChatTemperature(t *testing.T) {
	for _, tc := range []struct{ field, want string }{{"", ""}, {`"temperature":0,`, "0"}, {`"temperature":0.5,`, "0.5"}} {
		up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			var request map[string]json.RawMessage
			if err := json.NewDecoder(r.Body).Decode(&request); err != nil {
				t.Error(err)
			}
			if got := string(request["temperature"]); got != tc.want {
				t.Errorf("temperature got %q, want %q", got, tc.want)
			}
			w.Write([]byte("data: " + `{"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}` + "\n\ndata: [DONE]\n\n"))
		}))
		t.Setenv("CHAT_ENDPOINT", up.URL)
		t.Setenv("CHAT_MODEL", "local")
		cfg := testCfg(t)
		var m Model
		if err := json.Unmarshal([]byte("{"+tc.field+`"protocol":"openai_chat","url_env":"CHAT_ENDPOINT","model_env":"CHAT_MODEL"}`), &m); err != nil {
			t.Fatal(err)
		}
		cfg.Models["local"] = m
		s, err := New(cfg, ":memory:")
		if err != nil {
			t.Fatal(err)
		}
		if !strings.Contains(post(t, s, input, 200), "event: completed") {
			t.Error("no result")
		}
		s.Close()
		up.Close()
	}
}
