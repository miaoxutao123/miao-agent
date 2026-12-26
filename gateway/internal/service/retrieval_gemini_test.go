package service

import (
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

type geminiTransport func(*http.Request) *http.Response

func (f geminiTransport) RoundTrip(r *http.Request) (*http.Response, error) {
	return f(r), nil
}

func geminiConfig(t *testing.T) Config {
	t.Helper()
	t.Setenv(geminiKeyEnv, "fixture-only")
	t.Setenv("MIAO_GEMINI_URL", geminiEndpoint)
	t.Setenv("MIAO_GEMINI_MODEL", geminiModel)
	cfg := testCfg(t)
	cfg.Models[geminiAlias] = Model{
		Protocol: "gemini_embeddings", Modalities: []string{"text", "image", "audio", "video"},
		Dimensions: 3072, EmbeddingSpace: "gemini-embedding-2", ModelVersion: "v1",
		URL: "MIAO_GEMINI_URL", Name: "MIAO_GEMINI_MODEL", Key: "MIAO_PIEXIAN_KEY",
		Price: &Price{Input: 1000000}, TokenCounter: "byte_estimate", Window: 8192,
	}
	cfg.Projects["private"] = []string{geminiAlias}
	cfg.Roles["embedding"] = []string{geminiAlias}
	cfg.Budgets = map[string]int64{"private": 8192}
	return cfg
}

func TestGeminiEndpointAndCredential(t *testing.T) {
	cfg := geminiConfig(t)
	if err := cfg.validate(); err != nil {
		t.Fatal(err)
	}
	for _, url := range []string{"http://127.0.0.1", geminiEndpoint + "?key=bad", geminiEndpoint + "#",
		strings.Replace(geminiEndpoint, ".com/", ".com.example.invalid/", 1),
		strings.Replace(geminiEndpoint, "batchEmbedContents", "embedContent", 1)} {
		t.Setenv("MIAO_GEMINI_URL", url)
		if cfg.validate() == nil {
			t.Error("accepted noncanonical endpoint")
		}
	}
	t.Setenv("MIAO_GEMINI_URL", geminiEndpoint)
	t.Setenv("MIAO_GEMINI_MODEL", "other")
	if cfg.validate() == nil {
		t.Error("accepted other model")
	}
	t.Setenv("MIAO_GEMINI_MODEL", geminiModel)
	base := cfg.Models[geminiAlias]
	for _, change := range []func(*Model){
		func(m *Model) { m.Key = "ANOTHER_KEY" },
		func(m *Model) { m.Protocol = "openai_embeddings" },
		func(m *Model) { m.Dimensions = 768 },
		func(m *Model) { m.EmbeddingSpace = "another" },
	} {
		m := base
		change(&m)
		cfg.Models[geminiAlias] = m
		if cfg.validate() == nil {
			t.Error("accepted invalid binding")
		}
	}
	cfg.Models[geminiAlias] = base
	for _, m := range []Model{base, {Protocol: "openai_chat", Key: "miao_piexian_key"}, {Protocol: "openai_embeddings", Name: geminiKeyEnv}} {
		cfg.Models["other"] = m
		if cfg.validate() == nil {
			t.Error("accepted credential or alias reuse")
		}
	}
}

func geminiPost(t *testing.T, s *Server, body string, headers http.Header, want int) string {
	t.Helper()
	r := httptest.NewRequest("POST", embedPath, strings.NewReader(body))
	r.Header = headers.Clone()
	r.Header.Set("Authorization", "Bearer "+token)
	w := httptest.NewRecorder()
	s.ServeHTTP(w, r)
	if w.Code != want {
		t.Fatalf("got %d want %d", w.Code, want)
	}
	return w.Body.String()
}

func TestGeminiExplicitNativeBatch(t *testing.T) {
	cfg := geminiConfig(t)
	s := retrievalServer(t, cfg)
	calls := 0
	s.providers[geminiAlias].(Chat).client.Transport = geminiTransport(func(r *http.Request) *http.Response {
		calls++
		if r.Method != "POST" || r.URL.String() != geminiEndpoint || r.Header.Get("Authorization") != "Bearer fixture-only" ||
			r.Header.Get("X-Miao-Allow-Cloud") != "" {
			t.Error("bad header or endpoint")
		}
		raw, _ := io.ReadAll(r.Body)
		var payload struct {
			Requests []struct {
				Model   string
				Content struct {
					Parts []struct {
						Text       string
						InlineData *struct {
							MimeType string
							Data     string
						}
					}
				}
			}
		}
		if json.Unmarshal(raw, &payload) != nil || len(payload.Requests) != 3 || strings.Contains(string(raw), "outputDimensionality") ||
			strings.Contains(string(raw), "private") || strings.Contains(string(raw), "request_id") {
			t.Fatal("bad native request")
		}
		for _, q := range payload.Requests {
			if q.Model != "models/gemini-embedding-2" {
				t.Error("wrong model")
			}
		}
		parts := payload.Requests[1].Content.Parts
		last := payload.Requests[2].Content.Parts
		if payload.Requests[0].Content.Parts[0].Text != "first" || len(parts) != 4 || parts[0].Text != "caption" ||
			len(last) != 2 || last[0].Text != "a" || last[1].Text != "b" {
			t.Fatal("changed part ordering")
		}
		for i, kind := range []string{"image/png", "audio/mp3", "video/webm"} {
			v := parts[i+1].InlineData
			if v == nil || v.MimeType != kind || v.Data == "" || !strings.Contains(mixedItem, v.Data) {
				t.Error("bad inline part", i)
			}
		}
		tail := strings.Repeat(",0", 3071)
		reply := fmt.Sprintf(`{"embeddings":[{"values":[1%s]},{"values":[2%s]},{"values":[3%s]}],"usageMetadata":{"promptTokenCount":27,"metadata":"private"}}`, tail, tail, tail)
		return &http.Response{StatusCode: 200, Body: io.NopCloser(strings.NewReader(reply))}
	})
	body := `{"request_id":"gem1","project_id":"private","role_or_model":"model:embed-gemini","dimensions":3072,"input":["first",` + mixedItem + `,[{"type":"text","text":"a"},{"type":"text","text":"b"}]]}`
	allow := http.Header{"X-Miao-Allow-Cloud": {"1"}}
	for _, header := range []http.Header{{}, {"X-Miao-Allow-Cloud": {"yes"}}, {"X-Miao-Allow-Cloud": {"1", "0"}},
		{"X-Miao-Allow-Cloud": {"1"}, "X-Miao-Local-Only": {"0", "1"}},
		{"X-Miao-Allow-Cloud": {"1"}, "X-Miao-Local-Only": {"1"}}} {
		geminiPost(t, s, body, header, 422)
	}
	geminiPost(t, s, strings.Replace(body, "model:embed-gemini", "role:embedding", 1), allow, 422)
	geminiPost(t, s, strings.Replace(body, "3072", "768", 1), allow, 422)
	if calls != 0 {
		t.Fatal("cloud request dispatched without permission")
	}
	got := geminiPost(t, s, body, allow, 200)
	var result retrievalResult
	if json.Unmarshal([]byte(got), &result) != nil || result.Dimensions != 3072 || result.EmbeddingSpace != geminiModel ||
		len(result.Data) != 3 || strings.Contains(got, "private") {
		t.Fatal("wrong response")
	}
	for i, row := range result.Data {
		if row.Index != i || row.Embedding[0] != vectorNumber(i+1) {
			t.Error("batch order lost")
		}
	}
	geminiPost(t, s, body, allow, 409)
	if u := totals(t, s); calls != 1 || u.Spent != 27 || u.Reserved != 0 || u.Models[0].Input != 27 {
		t.Fatal(calls, u)
	}
}

func TestGeminiMalformedBatchAndRedirect(t *testing.T) {
	tail := strings.Repeat(",0", 3071)
	for _, data := range []string{`{"embeddings":[]}`, `{"embeddings":[{"values":[1]}]}`,
		`{"embeddings":[{"index":1,"values":[1` + tail + `]}]}`,
		`{"embeddings":[{"values":[null` + tail + `]}]}`,
		`{"embeddings":[{"values":[0` + tail + `]}]}`,
		`{"error":{"message":"bad"},"embeddings":[{"values":[1` + tail + `]}]}`} {
		if new(retrievalResult).readGemini(strings.NewReader(data), 1) == nil {
			t.Error("accepted malformed batch")
		}
	}
	s := retrievalServer(t, geminiConfig(t))
	calls := 0
	s.providers[geminiAlias].(Chat).client.Transport = geminiTransport(func(r *http.Request) *http.Response {
		calls++
		return &http.Response{StatusCode: 307, Header: http.Header{"Location": {"https://example.invalid/redirect"}},
			Body: io.NopCloser(strings.NewReader(""))}
	})
	geminiPost(t, s, strings.Replace(embedOne, "model:local", "model:embed-gemini", 1), http.Header{"X-Miao-Allow-Cloud": {"1"}}, 502)
	if calls != 1 || totals(t, s).Reserved == 0 {
		t.Error("redirect followed or hold released")
	}
}
