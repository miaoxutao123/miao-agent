package service

import (
	"database/sql"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
)

func get(t *testing.T, s *Server, path string, code int) string {
	t.Helper()
	r := httptest.NewRequest("GET", path, nil)
	r.Header.Set("Authorization", "Bearer "+token)
	w := httptest.NewRecorder()
	s.ServeHTTP(w, r)
	if w.Code != code {
		t.Fatalf("GET %s: %d %s", path, w.Code, w.Body)
	}
	return w.Body.String()
}

func totals(t *testing.T, s *Server) usageReport {
	t.Helper()
	var got usageReport
	if err := json.Unmarshal([]byte(get(t, s, "/v1/usage", 200)), &got); err != nil {
		t.Fatal(err)
	}
	return got
}

func startRequest(s *Server, body string) <-chan *httptest.ResponseRecorder {
	done := make(chan *httptest.ResponseRecorder, 1)
	go func() {
		r := httptest.NewRequest("POST", "/v1/inference", strings.NewReader(body))
		r.Header.Set("Authorization", "Bearer "+token)
		w := httptest.NewRecorder()
		s.ServeHTTP(w, r)
		done <- w
	}()
	return done
}

func TestModelSlotsAndContextAffinity(t *testing.T) {
	cfg := testCfg(t)
	cfg.Projects["private"] = []string{"cloud", "local"}
	cfg.Models["cloud"] = Model{Protocol: "mock", MaxInflight: 1, Tools: true}
	s, err := New(cfg, ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	busy := &blockingAdapter{started: make(chan struct{}), release: make(chan struct{})}
	s.providers["cloud"] = busy
	body := func(id string) string { return strings.Replace(input, "req1", id, 1) }
	if !strings.Contains(measure(t, s, body("pinned"), 200), `"model":"cloud"`) {
		t.Fatal("wrong preferred alias")
	}
	done := startRequest(s, input)
	select {
	case <-busy.started:
	case w := <-done:
		t.Fatal(w.Body)
	}
	if !strings.Contains(get(t, s, "/v1/models", 200), `"inflight":1`) {
		t.Error("missing capacity")
	}
	post(t, s, strings.Replace(body("explicit"), "role:code", "model:cloud", 1), 429)
	post(t, s, body("pinned"), 429)
	if !strings.Contains(post(t, s, body("free"), 200), `"model":"local"`) {
		t.Error("role did not use available alias")
	}
	if !strings.Contains(measure(t, s, body("sticky"), 200), `"model":"local"`) {
		t.Error("bad preflight")
	}
	close(busy.release)
	if w := <-done; w.Code != 200 {
		t.Fatal(w.Body)
	}
	if !strings.Contains(post(t, s, body("sticky"), 200), `"model":"local"`) {
		t.Error("switched after count")
	}
	if !strings.Contains(post(t, s, body("next"), 200), `"model":"cloud"`) {
		t.Error("slot not released")
	}
	get(t, s, "/v1/models?project_id=other", 403)
	get(t, s, "/v1/usage?project_id=other", 403)
}

// One request reserves 10 input + 200*2 output = 410 micros.
func pricedConfig(t *testing.T, chat http.HandlerFunc) Config {
	t.Helper()
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/v1/models":
			fmt.Fprint(w, `{"data":[{"id":"priced","context_length":8192}]}`)
		case "/v1/messages/count_tokens":
			fmt.Fprint(w, `{"input_tokens":10}`)
		case "/v1/chat/completions":
			var q struct {
				Options map[string]bool `json:"stream_options"`
			}
			if json.NewDecoder(r.Body).Decode(&q) != nil || !q.Options["include_usage"] {
				t.Error("missing usage option")
			}
			chat(w, r)
		default:
			t.Error("unexpected route", r.URL.Path)
		}
	}))
	t.Cleanup(up.Close)
	t.Setenv("CHAT_ENDPOINT", up.URL+"/v1/chat/completions")
	t.Setenv("CHAT_MODEL", "priced")
	cfg := testCfg(t)
	cfg.Models["local"] = Model{Protocol: "openai_chat", URL: "CHAT_ENDPOINT", Name: "CHAT_MODEL",
		TokenCounter: "strata", Price: &Price{Input: 1000000, Output: 2000000}}
	cfg.Budgets = map[string]int64{"private": 410}
	return cfg
}

func chatResult(w http.ResponseWriter, usage string) {
	fmt.Fprintf(w, `data: {"choices":[{"delta":{"content":"OK"},"finish_reason":"stop"}],"usage":%s}

data: [DONE]

`, usage)
}

func TestBudgetReserveAndSettle(t *testing.T) {
	started, release := make(chan struct{}), make(chan struct{})
	var calls atomic.Int32
	cfg := pricedConfig(t, func(w http.ResponseWriter, r *http.Request) {
		if calls.Add(1) == 1 {
			close(started)
			<-release
		}
		chatResult(w, `{"prompt_tokens":10,"completion_tokens":2}`)
	})
	s, err := New(cfg, ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	post(t, s, input, 422)
	measure(t, s, input, 200)
	post(t, s, strings.Replace(input, "test", "swapped", 1), 422)
	explicit := strings.Replace(input, "role:code", "model:local", 1)
	done := startRequest(s, explicit)
	select {
	case <-started:
	case w := <-done:
		t.Fatal(w.Body)
	}
	second := strings.Replace(input, "req1", "req2", 1)
	measure(t, s, second, 200)
	post(t, s, explicit, 409)
	post(t, s, second, 429)
	if u := totals(t, s); u.Reserved != 410 || u.Spent != 0 {
		t.Error(u)
	}
	close(release)
	if w := <-done; w.Code != 200 {
		t.Fatal(w.Body)
	}
	u := totals(t, s)
	m := u.Models[0]
	if u.Reserved != 0 || u.Spent != 14 || *u.Budget != 410 || m.Input != 10 || m.Output != 2 || m.Metered != 1 || *m.Cost != 14 {
		t.Fatal(u, m)
	}
	post(t, s, second, 429)
	exact := strings.Replace(second, "200", "193", 1)
	measure(t, s, exact, 200)
	post(t, s, exact, 200)
	if calls.Load() != 2 || totals(t, s).Spent != 28 {
		t.Fatal("wrong settlement")
	}
}

func TestUncertainAndUnmeteredStayReserved(t *testing.T) {
	for _, kind := range []string{"unknown", "unmetered", "rejected"} {
		t.Run(kind, func(t *testing.T) {
			var calls atomic.Int32
			cfg := pricedConfig(t, func(w http.ResponseWriter, r *http.Request) {
				calls.Add(1)
				switch kind {
				case "unknown":
					w.WriteHeader(500)
				case "rejected":
					w.WriteHeader(429)
				default:
					chatResult(w, `{"total_tokens":12}`)
				}
			})
			path := filepath.Join(t.TempDir(), "ledger.db")
			s, err := New(cfg, path)
			if err != nil {
				t.Fatal(err)
			}
			measure(t, s, input, 200)
			post(t, s, input, 200)
			s.Close()
			s, err = New(cfg, path)
			if err != nil {
				t.Fatal(err)
			}
			defer s.Close()
			post(t, s, input, 409)
			u := totals(t, s)
			m := u.Models[0]
			if u.Spent != 0 || m.Cost != nil || calls.Load() != 1 {
				t.Fatal(u, m)
			}
			if kind == "rejected" {
				if u.Reserved != 0 {
					t.Fatal("rejection not released")
				}
				return
			}
			if u.Reserved != 410 || m.Unmetered != 1 || (kind == "unknown") != (m.Unknown == 1) {
				t.Fatal(u, m)
			}
			next := strings.Replace(input, "req1", "req2", 1)
			measure(t, s, next, 200)
			post(t, s, next, 429)
		})
	}
}

func TestLegacyLedgerAndProjectIsolation(t *testing.T) {
	path := filepath.Join(t.TempDir(), "old.db")
	db, err := sql.Open("sqlite", path)
	if err != nil {
		t.Fatal(err)
	}
	_, err = db.Exec(`CREATE TABLE requests(client TEXT,project TEXT,id TEXT,fingerprint TEXT,model TEXT,state TEXT,usage TEXT,
        created_at INTEGER DEFAULT(unixepoch()),PRIMARY KEY(client,project,id));
        INSERT INTO requests VALUES ('agent','private','old','fp','local','completed','{"input_tokens":12,"output_tokens":4}',1),
        ('agent','other','old','fp','local','completed','{"input_tokens":999,"output_tokens":2}',1),
        ('agent','private','lost','fp','local','running',NULL,1);`)
	db.Close()
	if err != nil {
		t.Fatal(err)
	}
	cfg := pricedConfig(t, func(http.ResponseWriter, *http.Request) { t.Error("unexpected upstream inference") })
	s, err := New(cfg, path)
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	m := totals(t, s).Models[0]
	if m.Requests != 2 || m.Completed != 1 || m.Unknown != 1 || m.Input != 12 || m.Output != 4 || m.Cost != nil {
		t.Fatal(m)
	}
	measure(t, s, input, 200)
	if !strings.Contains(post(t, s, input, 429), "budget_unresolved") {
		t.Fatal("legacy requests assumed free")
	}
}

func TestBudgetRequiresPriceAndCounter(t *testing.T) {
	cfg := testCfg(t)
	cfg.Budgets = map[string]int64{"private": 1}
	if cfg.validate() == nil {
		t.Fatal("unmetered capped model")
	}
	if got := *(&Price{1, 1}).charge(1, 1); got != 1 {
		t.Fatal("fraction rounded to zero")
	}
}

func TestUnknownDoesNotTryNextAlias(t *testing.T) {
	var calls atomic.Int32
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		w.WriteHeader(http.StatusInternalServerError)
	}))
	defer up.Close()
	cfg := testCfg(t)
	t.Setenv("CHAT_ENDPOINT", up.URL)
	t.Setenv("CHAT_MODEL", "test")
	cfg.Projects["private"] = []string{"cloud", "local"}
	cfg.Models["cloud"] = Model{Protocol: "openai_chat", URL: "CHAT_ENDPOINT", Name: "CHAT_MODEL"}
	s, err := New(cfg, ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	got := post(t, s, input, 200)
	post(t, s, input, 409)
	report := totals(t, s)
	if !strings.Contains(got, `"data":"unknown"`) || calls.Load() != 1 ||
		report.Models[0].Unknown != 1 || report.Models[1].Requests != 0 {
		t.Fatal(got, report.Models)
	}
}
