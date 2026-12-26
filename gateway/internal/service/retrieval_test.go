package service

import (
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

const (
	embedPath = "/v1/embeddings"
	rankPath  = "/v1/rerank"
	embedOne  = `{"request_id":"e1","project_id":"private","role_or_model":"model:local","input":"text"}`
	rankTwo   = `{"request_id":"r1","project_id":"private","role_or_model":"model:local","query":"needle","documents":["a","b"]}`
	mixedItem = `[{"type":"text","text":"caption"},{"type":"image_url","image_url":{"url":"data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="}},{"type":"input_audio","input_audio":{"data":"SUQz","format":"mp3"}},{"type":"video_url","video_url":{"url":"data:video/webm;base64,GkXfow=="}}]`
)

func retrievalConfig(t *testing.T, protocol string, handler http.HandlerFunc) Config {
	t.Helper()
	up := httptest.NewServer(handler)
	t.Cleanup(up.Close)
	cfg := testCfg(t)
	t.Setenv("RETRIEVAL_URL", up.URL+"/fixed")
	t.Setenv("RETRIEVAL_MODEL", "private-model")
	t.Setenv("RETRIEVAL_KEY", "fixture-only")
	cfg.Models["local"] = Model{Protocol: protocol, URL: "RETRIEVAL_URL", Name: "RETRIEVAL_MODEL", Key: "RETRIEVAL_KEY",
		TokenCounter: "byte_estimate", Window: 8192, Price: &Price{Input: 1000000}}
	cfg.Budgets = map[string]int64{"private": 5000}
	return cfg
}

func retrievalServer(t *testing.T, cfg Config) *Server {
	t.Helper()
	s, err := New(cfg, ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(s.Close)
	return s
}

func retrievalPost(s *Server, path, body string) *httptest.ResponseRecorder {
	req := httptest.NewRequest("POST", path, strings.NewReader(body))
	req.Header.Set("Authorization", "Bearer "+token)
	w := httptest.NewRecorder()
	s.ServeHTTP(w, req)
	return w
}

func requireRetrieval(t *testing.T, s *Server, path, body string, code int, fragment string) string {
	t.Helper()
	w := retrievalPost(s, path, body)
	if w.Code != code || !strings.Contains(w.Body.String(), fragment) {
		t.Fatalf("want %d (%s), got %d %s", code, fragment, w.Code, w.Body)
	}
	return w.Body.String()
}

func TestRetrievalTextRoutingUsageAndDedup(t *testing.T) {
	var calls atomic.Int32
	cfg := retrievalConfig(t, "openai_embeddings", func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		if r.URL.Path != "/fixed" || r.Method != "POST" || r.Header.Get("Authorization") != "Bearer fixture-only" || r.Header.Get("Accept") != "application/json" {
			t.Error("upstream destination, header or method changed")
		}
		var got map[string]json.RawMessage
		if json.NewDecoder(r.Body).Decode(&got) != nil || len(got) != 3 || string(got["model"]) != `"private-model"` ||
			string(got["input"]) != `["甲","乙"]` || string(got["dimensions"]) != "2" {
			t.Error("unexpected upstream request", got)
		}
		fmt.Fprint(w, `{"model":"private-model","data":[{"index":1,"embedding":[3,4]},{"index":0,"embedding":[1,2]}],"usage":{"prompt_tokens":7,"total_tokens":7,"metadata":"private-value"}}`)
	})
	m := cfg.Models["local"]
	m.Dimensions, m.EmbeddingSpace, m.ModelVersion = 2, "cn", "v2"
	cfg.Models["local"] = m
	s := retrievalServer(t, cfg)
	t.Setenv("RETRIEVAL_URL", "http://127.0.0.1:1")
	t.Setenv("RETRIEVAL_KEY", "changed")
	body := `{"request_id":"e1","role_or_model":"role:code","project_id":"private","input":["甲",[{"type":"text","text":"乙"}]],"dimensions":2}`
	first := requireRetrieval(t, s, embedPath, body, 200, `"embedding_space":"cn"`)
	for _, part := range []string{`"model_version":"v2"`, `"model":"local"`, `"dimensions":2`, `"data":[{"index":0,"embedding":[1,2]},{"index":1,"embedding":[3,4]}]`, `"usage":{"input_tokens":7,"output_tokens":0}`} {
		if !strings.Contains(first, part) {
			t.Error(first)
		}
	}
	dup := requireRetrieval(t, s, embedPath, body, 409, `"result_available":false`)
	for _, v := range []string{first, dup, get(t, s, "/v1/requests/e1", 200)} {
		if strings.Contains(v, "private-") || strings.Contains(v, "甲") {
			t.Error("upstream or input data leaked", v)
		}
	}
	requireRetrieval(t, s, embedPath, strings.Replace(body, "甲", "丁", 1), 409, "request_conflict")
	requireRetrieval(t, s, embedPath, strings.NewReplacer("e1", "next", `"dimensions":2`, `"dimensions":3`).Replace(body), 422, "no_allowed_model")
	u := totals(t, s)
	if calls.Load() != 1 || u.Spent != 7 || u.Reserved != 0 || u.Models[0].Output != 0 || u.Models[0].Input != 7 {
		t.Fatal(calls.Load(), u)
	}
}

func TestRetrievalProjectCatalogAndSharedRequestIDs(t *testing.T) {
	var calls atomic.Int32
	cfg := retrievalConfig(t, "openai_embeddings", func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		fmt.Fprint(w, `{"data":[{"index":0,"embedding":[1]}]}`)
	})
	cfg.Budgets = nil
	ranker := cfg.Models["local"]
	ranker.Protocol = "rerank"
	cfg.Models["rank"] = ranker
	cfg.Models["other-embed"] = cfg.Models["local"]
	cfg.Projects["private"] = []string{"local", "rank", "cloud"}
	cfg.Projects["other"] = []string{"other-embed"}
	t.Setenv("OTHER_GATEWAY_TEST", "other-test-token-only-123456789")
	cfg.Clients["other-client"] = Client{"OTHER_GATEWAY_TEST", "other"}
	s := retrievalServer(t, cfg)
	for _, path := range []string{"/v1/models", "/v1/capabilities"} {
		catalog := get(t, s, path, 200)
		if !strings.Contains(catalog, `"local"`) || !strings.Contains(catalog, `"rank"`) ||
			strings.Contains(catalog, "other-embed") || strings.Contains(catalog, "private-model") {
			t.Fatal(catalog)
		}
		get(t, s, path+"?project_id=other", 403)
	}
	requireRetrieval(t, s, embedPath, strings.Replace(embedOne, "model:local", "model:other-embed", 1), 422, "no_allowed_model")
	requireRetrieval(t, s, embedPath, embedOne, 200, `"model":"local"`)
	requireRetrieval(t, s, rankPath, strings.NewReplacer("r1", "e1", "model:local", "model:rank").Replace(rankTwo), 409, "request_conflict")
	requireRetrieval(t, s, "/v1/inference", strings.Replace(input, "req1", "e1", 1), 409, "request_conflict")
	if calls.Load() != 1 {
		t.Fatal("duplicate dispatch across operations")
	}
}

func TestRetrievalDoesNotFollowRedirect(t *testing.T) {
	destination := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) {
		t.Error("redirect followed with sensitive input")
	}))
	defer destination.Close()
	cfg := retrievalConfig(t, "openai_embeddings", func(w http.ResponseWriter, r *http.Request) {
		http.Redirect(w, r, destination.URL, http.StatusTemporaryRedirect)
	})
	s := retrievalServer(t, cfg)
	requireRetrieval(t, s, embedPath, embedOne, 502, "unknown")
	if totals(t, s).Reserved == 0 {
		t.Fatal("unknown forwarding outcome released a hold")
	}
}

func TestRetrievalLocalOnlyAffinity(t *testing.T) {
	var calls atomic.Int32
	cfg := retrievalConfig(t, "openai_embeddings", func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		fmt.Fprint(w, `{"data":[{"index":0,"embedding":[1]}]}`)
	})
	remote := cfg.Models["local"]
	remote.URL = "REMOTE_EMBED_TEST"
	t.Setenv(remote.URL, "https://example.invalid/embeddings")
	cfg.Models["cloud"] = remote
	cfg.Projects["private"] = []string{"cloud", "local"}
	s := retrievalServer(t, cfg)
	// Keep this offline even if a regression selects the remote candidate.
	s.providers["cloud"].(Chat).client.Transport = diagnosticTransport{code: 403}
	t.Setenv(remote.URL, "http://127.0.0.1:1")
	localPost := func(body string, code int, text string) {
		r := httptest.NewRequest("POST", embedPath, strings.NewReader(body))
		r.Header.Set("Authorization", "Bearer "+token)
		r.Header.Set("X-Miao-Local-Only", "1")
		w := httptest.NewRecorder()
		s.ServeHTTP(w, r)
		if w.Code != code || !strings.Contains(w.Body.String(), text) {
			t.Fatalf("%d %s", w.Code, w.Body)
		}
	}
	localPost(strings.Replace(embedOne, "model:local", "model:cloud", 1), 422, "no_allowed_model")
	body := strings.Replace(embedOne, "model:local", "role:code", 1)
	localPost(body, 200, `"model":"local"`)
	requireRetrieval(t, s, embedPath, body, 409, "request_conflict")
	localPost(body, 409, `"state":"completed"`)
	if calls.Load() != 1 {
		t.Fatal("local-only policy changed the upstream dispatch count")
	}
}

func TestRetrievalInlineMultimodalBatch(t *testing.T) {
	for _, protocol := range []string{"miao_embeddings", "rerank"} {
		t.Run(protocol, func(t *testing.T) {
			var calls atomic.Int32
			cfg := retrievalConfig(t, protocol, func(w http.ResponseWriter, r *http.Request) {
				calls.Add(1)
				raw, _ := io.ReadAll(r.Body)
				if !strings.Contains(string(raw), mixedItem) {
					t.Error("parts dropped or changed", string(raw))
				}
				if protocol == "rerank" {
					if !strings.Contains(string(raw), `"top_n":1`) || !strings.Contains(string(raw), `"documents":["a","b"]`) {
						t.Error(string(raw))
					}
					fmt.Fprint(w, `{"results":[{"index":1,"relevance_score":0.7,"document":"private-text"}],"usage":{"input_tokens":19}}`)
				} else {
					fmt.Fprint(w, `{"data":[{"index":0,"embedding":[1]},{"index":1,"embedding":[2]}],"usage":{"input_tokens":19}}`)
				}
			})
			m := cfg.Models["local"]
			m.Modalities = []string{"text", "audio", "image", "video"}
			cfg.Models["local"] = m
			text := m
			text.Modalities = nil
			cfg.Models["cloud"] = text
			cfg.Projects["private"] = []string{"cloud", "local"}
			s := retrievalServer(t, cfg)
			path, body, want := embedPath, strings.Replace(embedOne, `"text"`, `["title",`+mixedItem+`]`, 1), `"dimensions":1`
			if protocol == "rerank" {
				path, body, want = rankPath, strings.Replace(rankTwo, `"needle"`, mixedItem+`,"top_n":1`, 1), `"results":[{"index":1,"relevance_score":0.7}]`
			}
			requireRetrieval(t, s, path, strings.Replace(body, "model:local", "model:cloud", 1), 422, "no_allowed_model")
			reply := requireRetrieval(t, s, path, strings.Replace(body, "model:local", "role:code", 1), 200, want)
			if !strings.Contains(reply, `"model":"local"`) || strings.Contains(reply, "private-text") || calls.Load() != 1 || totals(t, s).Spent != 19 {
				t.Error(reply)
			}
		})
	}
}

func TestRetrievalRejectsUnsafeAndWrongOperation(t *testing.T) {
	cfg := retrievalConfig(t, "openai_embeddings", func(http.ResponseWriter, *http.Request) { t.Error("dispatched invalid request") })
	s := retrievalServer(t, cfg)
	w := httptest.NewRecorder()
	s.ServeHTTP(w, httptest.NewRequest("POST", embedPath, strings.NewReader(embedOne)))
	if w.Code != 401 {
		t.Fatal("authentication required")
	}
	requireRetrieval(t, s, embedPath, strings.Replace(embedOne, "private", "other", 1), 403, "project_denied")
	requireRetrieval(t, s, rankPath, rankTwo, 422, "no_allowed_model")
	requireRetrieval(t, s, embedPath, strings.Replace(embedOne, `"text"`, `[`+mixedItem+`]`, 1), 422, "no_allowed_model")
	post(t, s, input, 422)
	measure(t, s, input, 422)
	for _, v := range []string{`null`, `""`, `[]`, `["text",null]`, `["a"],"dimensions":-1`, `["a"],"dimensions":null`, `["a"],"top_n":1`, `["a"],"url":"https://invalid"`,
		`[[{"type":"image_url","image_url":{"url":"https://example.invalid"}}]]`, `[[{"type":"text","text":"test","url":"invalid"}]]`, `[` + strings.Repeat(`"x",`, 128) + `"x"]`} {
		requireRetrieval(t, s, embedPath, strings.Replace(embedOne, `"text"`, v, 1), 400, "bad_request")
	}
	for _, v := range []string{`[]`, `["x"],"top_n":2`, `["x"],"top_n":0`, `["x"],"dimensions":10`} {
		requireRetrieval(t, s, rankPath, strings.Replace(rankTwo, `["a","b"]`, v, 1), 400, "bad_request")
	}
	if totals(t, s).Models[0].Requests != 0 {
		t.Fatal("invalid request was registered")
	}
}

func TestRetrievalRejectsMalformedProviderData(t *testing.T) {
	p := retrievalPayload{Input: []any{"a", "b"}}
	for _, rows := range []string{
		`[{"index":0,"embedding":[1]}]`,
		`[{"index":0,"embedding":[1]},{"index":1,"embedding":[1,2]}]`,
		`[{"index":1,"embedding":[1]},{"index":1,"embedding":[1]}]`,
		`[{"embedding":[1]},{"index":1,"embedding":[1]}]`,
		`[{"index":0,"embedding":[null]},{"index":1,"embedding":[1]}]`,
		`[{"index":0,"embedding":[0]},{"index":1,"embedding":[1]}]`,
		`[{"index":0,"embedding":[1e100]},{"index":1,"embedding":[1]}]`,
		`[{"index":0,"embedding":[1e999]},{"index":1,"embedding":[1]}]`,
		`[{"index":2,"embedding":[1]},{"index":1,"embedding":[1]}]`,
	} {
		if new(retrievalResult).read(strings.NewReader(`{"data":`+rows+`}`), p, 0) == nil {
			t.Error(rows)
		}
	}
	for _, rows := range []string{
		`[{"index":0,"relevance_score":0.1}]`,
		`[{"index":0,"relevance_score":0.1},{"index":1,"relevance_score":0.2}]`,
		`[{"index":0,"relevance_score":0.1},{"index":0,"relevance_score":0.1}]`,
		`[{"index":0,"relevance_score":0.1},{"index":1,"relevance_score":null}]`,
		`[{"index":0,"relevance_score":0.1},{"index":-1,"relevance_score":0}]`,
		`[{"index":0,"relevance_score":0.1},{"index":2,"relevance_score":0}]`,
	} {
		if new(retrievalResult).read(strings.NewReader(`{"results":`+rows+`}`), retrievalPayload{Documents: p.Input, TopN: 2}, 0) == nil {
			t.Error(rows)
		}
	}
}

func TestRetrievalBudgetCancellationAndQueue(t *testing.T) {
	started := make(chan struct{}, 1)
	var calls atomic.Int32
	cfg := retrievalConfig(t, "openai_embeddings", func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		io.Copy(io.Discard, r.Body)
		started <- struct{}{}
		select {
		case <-r.Context().Done():
		case <-time.After(3 * time.Second):
			t.Error("provider request not canceled")
		}
	})
	cfg.MaxInflight, cfg.MaxQueue = 1, 1
	cfg.Budgets["private"] = 100
	s := retrievalServer(t, cfg)
	active := make(chan *httptest.ResponseRecorder, 1)
	go func() { active <- retrievalPost(s, embedPath, embedOne) }()
	select {
	case <-started:
	case <-time.After(2 * time.Second):
		t.Fatal("request never started")
	}
	pending := make(chan *httptest.ResponseRecorder, 1)
	second := strings.Replace(embedOne, "e1", "e2", 1)
	go func() { pending <- retrievalPost(s, embedPath, second) }()
	waitQueue(t, s, "local", 1, 1)
	requireRetrieval(t, s, embedPath, embedOne, 409, "running")
	requireRetrieval(t, s, "/v1/requests/e2/cancel", "", 202, `"cancel_requested":true`)
	expectReply(t, pending, 429, "queue_cancelled")
	get(t, s, "/v1/requests/e2", 404)
	requireRetrieval(t, s, "/v1/requests/e1/cancel", "", 202, `"cancel_requested":true`)
	expectReply(t, active, 502, "cancel_requested")
	requireRetrieval(t, s, embedPath, second, 429, "budget_exceeded")
	if calls.Load() != 1 || totals(t, s).Reserved == 0 {
		t.Fatal(calls.Load())
	}
}

func TestRetrievalThrottleBudgetAndInvalidResponse(t *testing.T) {
	var calls atomic.Int32
	cfg := retrievalConfig(t, "openai_embeddings", func(w http.ResponseWriter, r *http.Request) {
		switch calls.Add(1) {
		case 1:
			fmt.Fprint(w, `{"data":[{"index":0,"embedding":[1]}],"usage":{"prompt_tokens":5}}`)
		case 2:
			fmt.Fprint(w, `{"data":[{"index":0,"embedding":[1,2]}],"usage":{"total_tokens":5}}`)
		case 3:
			w.Header().Set("Retry-After", "60")
			w.WriteHeader(429)
		default:
			t.Error("unexpected attempt")
		}
	})
	m := cfg.Models["local"]
	m.Dimensions = 2
	cfg.Models["local"] = m
	s := retrievalServer(t, cfg)
	requireRetrieval(t, s, embedPath, strings.Replace(embedOne, "text", strings.Repeat("x", 9000), 1), 422, "input_too_large")
	requireRetrieval(t, s, embedPath, embedOne, 502, "interrupted")
	requireRetrieval(t, s, embedPath, strings.Replace(embedOne, "e1", "e2", 1), 200, `"usage":null`)
	if u := totals(t, s); u.Reserved == 0 || u.Spent != 0 || u.Models[0].Unknown != 1 || u.Models[0].Unmetered != 2 {
		t.Error(u)
	}
	hold := totals(t, s).Reserved
	requireRetrieval(t, s, embedPath, strings.Replace(embedOne, "e1", "e3", 1), 502, "rejected")
	requireRetrieval(t, s, embedPath, strings.Replace(embedOne, "e1", "e4", 1), 429, "upstream_rate_limited")
	if calls.Load() != 3 || totals(t, s).Reserved != hold {
		t.Error(calls.Load())
	}
}
