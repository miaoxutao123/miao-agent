package service

import (
	"fmt"
	"io"
	"net/http"
	"strings"
	"testing"
)

func TestDirectGoogleEmbedding(t *testing.T) {
	cfg := geminiConfig(t)
	spec := cfg.Models[geminiAlias]
	spec.Key = googleEmbeddingKey
	spec.URL = "MIAO_GOOGLE_EMBED_URL"
	spec.Name = "MIAO_GOOGLE_EMBED_MODEL"
	spec.ModelVersion = "google-embedding-2-v1beta"
	t.Setenv(spec.Key, "official-fixture")
	t.Setenv(spec.Name, geminiModel)
	t.Setenv(spec.URL, googleEmbeddingURL)
	cfg.Models[googleEmbeddingAlias] = spec
	cfg.Projects["private"] = append(cfg.Projects["private"], googleEmbeddingAlias)
	s := retrievalServer(t, cfg)
	calls := 0
	s.providers[googleEmbeddingAlias].(Chat).client.Transport = geminiTransport(func(r *http.Request) *http.Response {
		calls++
		if r.URL.String() != googleEmbeddingURL || r.Header.Get("x-goog-api-key") != "official-fixture" || r.Header.Get("Authorization") != "" {
			t.Error("wrong cloud binding")
		}
		reply := fmt.Sprintf(`{"embeddings":[{"values":[1%s]}],"usageMetadata":{"promptTokenCount":8}}`, strings.Repeat(",0", 3071))
		return &http.Response{StatusCode: 200, Body: io.NopCloser(strings.NewReader(reply))}
	})
	body := `{"project_id":"private","request_id":"google1","role_or_model":"model:embed-google","input":["hello"]}`
	geminiPost(t, s, body, http.Header{}, 422)
	geminiPost(t, s, body, http.Header{"X-Miao-Local-Only": {"1"}, "X-Miao-Allow-Cloud": {"1"}}, 422)
	geminiPost(t, s, body, http.Header{"X-Miao-Allow-Cloud": {"1"}}, 200)
	if calls != 1 {
		t.Fatal("unexpected request count")
	}
	for _, url := range []string{geminiEndpoint, googleEmbeddingURL + "?key=bad", "http://127.0.0.1:1234"} {
		t.Setenv(spec.URL, url)
		if cfg.validate() == nil {
			t.Fatal("untrusted Google endpoint")
		}
	}
	t.Setenv(spec.URL, googleEmbeddingURL)
	other := cfg.Models[geminiAlias]
	other.Key = googleEmbeddingKey
	cfg.Models[geminiAlias] = other
	if cfg.validate() == nil {
		t.Fatal("Google credential should never reach pie-xian")
	}
}
