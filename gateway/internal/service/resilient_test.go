package service

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestRoleBudgetFallbackBeforeRegistration(t *testing.T) {
	cfg := pricedConfig(t, func(w http.ResponseWriter, r *http.Request) {
		chatResult(w, `{"prompt_tokens":10,"completion_tokens":2}`)
	})
	cfg.Projects["private"] = []string{"cloud", "local"}
	expensive := cfg.Models["local"]
	expensive.Price = &Price{Input: 2000000, Output: 4000000}
	cfg.Models["cloud"] = expensive
	s, err := New(cfg, ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	result := measure(t, s, input, 200)
	if !strings.Contains(result, `"fallback_reason":"budget_exceeded"`) || !strings.Contains(result, `"model":"local"`) {
		t.Fatal(result)
	}
	if got := totals(t, s); got.Reserved != 0 || got.Spent != 0 {
		t.Fatal(got)
	}
	post(t, s, input, 200)
	if u := totals(t, s); u.Spent != 14 || u.Models[0].Requests != 0 || u.Models[1].Completed != 1 {
		t.Fatal(u)
	}
	explicit := strings.NewReplacer("req1", "req2", "role:code", "model:cloud").Replace(input)
	measure(t, s, explicit, 200)
	post(t, s, explicit, 429)
}

func TestFailedCounterSwitchesOnlyUnboundRole(t *testing.T) {
	down := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/v1/models" {
			t.Error("unexpected generation")
		}
		w.WriteHeader(503)
	}))
	defer down.Close()
	t.Setenv("DOWN", down.URL+"/v1/chat/completions")
	t.Setenv("NAME", "unavailable")
	cfg := testCfg(t)
	cfg.Projects["private"] = []string{"cloud", "local"}
	cfg.Models["cloud"] = Model{Protocol: "openai_chat", TokenCounter: "strata", URL: "DOWN", Name: "NAME", Tools: true}
	s, err := New(cfg, ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	result := measure(t, s, input, 200)
	if !strings.Contains(result, `"fallback_reason":"token_counter_unavailable"`) {
		t.Fatal(result)
	}
	post(t, s, input, 200)
	explicit := strings.NewReplacer("req1", "req2", "role:code", "model:cloud").Replace(input)
	measure(t, s, explicit, 502)
	s.retryAfter["cloud"] = time.Now().Add(time.Minute)
	s.inflight["local"] = cfg.MaxInflight
	if chosen, _ := s.route(key{}, Request{Selector: "role:code", Project: "private"}); chosen != "local" {
		t.Fatal(chosen)
	}
}

func TestHealthWindowScopedByProject(t *testing.T) {
	s, err := New(testCfg(t), ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	put := func(project, state string, n int) {
		k := key{"agent", project, fmt.Sprint(n)}
		if _, err := s.register(k, "fp", "local", nil); err != nil {
			t.Fatal(err)
		}
		if err := s.finish(k, "local", state, nil); err != nil {
			t.Fatal(err)
		}
	}
	for i := range 100 {
		put("private", "completed", i)
	}
	put("other", "unknown", 200)
	put("private", "unknown", 101)
	put("private", "rejected", 102)
	put("private", "running", 103)
	var result map[string]struct {
		Reliability reliability `json:"reliability"`
	}
	if err := json.Unmarshal([]byte(get(t, s, "/v1/models", 200)), &result); err != nil {
		t.Fatal(err)
	}
	if v := result["local"].Reliability; v != (reliability{98, 1, 1}) {
		t.Fatal(v)
	}
}
