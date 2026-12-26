package service

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"sync/atomic"
	"testing"
)

func quickTestProfile(base string) QuickProfile {
	return QuickProfile{Alias: "a.b-2_Q", BaseURL: base, Model: "vendor/model:7b", Tools: true, Vision: true}
}

func TestQuickProfileNormalize(t *testing.T) {
	for _, row := range []struct{ base, endpoint, protocol string }{
		{" http://localhost:17893/ ", "http://127.0.0.1:17893/v1/chat/completions", "openai_chat"},
		{"http://[::1]:12345/v1/", "http://[::1]:12345/v1/chat/completions", "openai_chat"},
		{"https://example.invalid/prefix/v1/", "https://example.invalid/prefix/v1/chat/completions", "openai_chat"},
		{"https://example.invalid/openai", "https://example.invalid/openai/chat/completions", "openai_chat"},
		{"https://example.invalid/responses", "https://example.invalid/responses", "openai_responses"},
		{"https://example.invalid/prefix/v1/chat/completions/", "https://example.invalid/prefix/v1/chat/completions", "openai_chat"},
		{"https://example.invalid/prefix/responses", "https://example.invalid/prefix/responses", "openai_responses"},
	} {
		p := quickTestProfile(row.base)
		if strings.HasPrefix(row.base, "https://") {
			p.APIKey = "test-key"
		}
		n, err := NormalizeProfile(p)
		if err != nil || n.Protocol != row.protocol || n.prefix()+n.suffix() != row.endpoint || n.MaxInflight != 1 || n.WindowTokens != 65536 {
			t.Errorf("%s: %v", row.base, err)
		}
		if again, err := NormalizeProfile(n); err != nil || n != again {
			t.Errorf("unstable normalization of %s", row.base)
		}
	}
	for _, url := range []string{"http://remote.invalid:3000", "http://localhost.invalid", "https://x@y.invalid", "https://x?", "https://x#",
		"https://x/../v1", "https://x:65536", "https://api.anthropic.com./v1", "https://x/#a", "https://x/v1?k=xx", "https://x/anthropic/v1"} {
		p := quickTestProfile(url)
		p.APIKey = "test-key"
		if _, err := NormalizeProfile(p); err == nil {
			t.Errorf("accepted %s", url)
		}
	}
	for _, change := range []func(*QuickProfile){
		func(p *QuickProfile) { p.Alias = ".bad" }, func(p *QuickProfile) { p.Alias = strings.Repeat("a", 65) },
		func(p *QuickProfile) { p.Model = "Claude-3" }, func(p *QuickProfile) { p.Model = "provider/anthropic/other" },
		func(p *QuickProfile) { p.Model = "" }, func(p *QuickProfile) { p.Model = "a\nb" },
		func(p *QuickProfile) { p.APIKey = "x\r\nX-Header: injection" },
		func(p *QuickProfile) { p.Proxy = "http://proxy.invalid:3128" },
		func(p *QuickProfile) { p.Proxy = "socks5://127.0.0.1:1080/path" },
		func(p *QuickProfile) { p.MaxInflight = 33 }, func(p *QuickProfile) { p.WindowTokens = 1023 },
		func(p *QuickProfile) { p.WindowTokens = 2097153 }, func(p *QuickProfile) { p.Protocol = "unknown" },
		func(p *QuickProfile) { p.BaseURL = "https://example.invalid" },
	} {
		p := quickTestProfile("http://127.0.0.1:17893/v1")
		change(&p)
		if _, err := NormalizeProfile(p); err == nil {
			t.Error("accepted invalid connection")
		}
	}
}

func TestQuickProbeAndDiscovery(t *testing.T) {
	var calls atomic.Int32
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		if _, ok := r.Header["Authorization"]; ok {
			t.Error("empty Bearer header")
		}
		if r.URL.Path == "/prefix/models" && r.Method == "GET" {
			fmt.Fprint(w, `{"data":[{"id":"z"},{"id":"a"},{"id":"z"},{"id":"anthropic/test"},{"id":"bad\nid"},{"id":"本机 模型 (Q4)"}]}`)
			return
		}
		body, _ := io.ReadAll(r.Body)
		if r.Method != "POST" || !strings.Contains(string(body), `"stream":true`) || !strings.Contains(string(body), `"model":"vendor/model:7b"`) {
			t.Error("not a streaming probe")
		}
		switch r.URL.Path {
		case "/prefix/chat/completions":
			chatResult(w, "null")
		case "/prefix/responses":
			fmt.Fprint(w, `data: {"type":"response.completed","response":{"status":"completed","output":[{"type":"message","content":[{"type":"output_text","text":"OK"}]}]}}

`)
		default:
			t.Error("wrong endpoint", r.URL.Path)
		}
	}))
	defer up.Close()
	p := quickTestProfile(up.URL + "/prefix")
	p.Alias = ""
	for _, protocol := range []string{"openai_chat", "openai_responses"} {
		p.Protocol = protocol
		if err := ProbeProfile(context.Background(), p); err != nil {
			t.Fatal(err)
		}
	}
	p.Model = ""
	got, err := DiscoverModels(context.Background(), p)
	if err != nil || !slices.Equal(got, []string{"a", "z", "本机 模型 (Q4)"}) || calls.Load() != 3 {
		t.Fatal(got, err, calls.Load())
	}
}

func TestQuickApplyProjectAndIsolation(t *testing.T) {
	cfg := testCfg(t)
	main := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer private-test-key" || r.URL.Path != "/v1/chat/completions" {
			t.Error("wrong profile route")
		}
		chatResult(w, "null")
	}))
	defer main.Close()
	t.Setenv("QUICK_EMBED_URL", main.URL+"/embed")
	t.Setenv("QUICK_EMBED_NAME", "embedding")
	cfg.Models["keep"] = Model{Protocol: "openai_embeddings", URL: "QUICK_EMBED_URL", Name: "QUICK_EMBED_NAME"}
	cfg.Projects["private"] = []string{"local", "keep"}
	cfg.Projects["other"] = []string{"cloud"}
	a := quickTestProfile(main.URL)
	a.APIKey = "private-test-key"
	b := quickTestProfile(main.URL)
	b.Alias, b.Tools, b.Vision, b.Proxy = "second", false, false, "socks5://localhost:10808"
	if err := ApplyProfiles(&cfg, []QuickProfile{a, b}, a.Alias); err != nil {
		t.Fatal(err)
	}
	if cfg.Clients["agent"].Project != "private" || !slices.Equal(cfg.Projects["other"], []string{"cloud"}) ||
		!slices.Equal(cfg.Projects["private"], []string{a.Alias, "second", "keep"}) || cfg.Models["local"].Protocol != "" {
		t.Fatal("unexpected project route")
	}
	for _, role := range []string{"main", "code", "review", "fast"} {
		if !slices.Equal(cfg.Roles[role], []string{a.Alias}) {
			t.Error(role)
		}
	}
	raw, _ := json.Marshal(cfg)
	if strings.Contains(string(raw), a.APIKey) || strings.Contains(string(raw), main.URL) {
		t.Fatal("profile details in public config")
	}
	s, err := New(cfg, ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	if strings.Contains(get(t, s, "/v1/models", 200), a.APIKey) {
		t.Error("credential in catalog")
	}
	if !s.localEndpoint(a.Alias) || s.localEndpoint("second") {
		t.Error("proxy misclassified as direct local")
	}
	if !strings.Contains(post(t, s, input, 200), "event: completed") {
		t.Error("active profile unreachable")
	}
	if s.cfg.Models["second"].Tools || !s.cfg.Models[a.Alias].accepts(map[string]bool{"image": true}) {
		t.Error("capability mismatch")
	}
	if err := ApplyProfiles(&cfg, []QuickProfile{a, b}, "second"); err != nil || cfg.Roles["main"][0] != "second" {
		t.Fatal("switch failed")
	}
	if err := ApplyProfiles(&cfg, []QuickProfile{a, a}, a.Alias); err == nil || cfg.Roles["main"][0] != "second" {
		t.Error("partial overwrite")
	}
	cfg.Budgets = map[string]int64{"private": 1}
	if ApplyProfiles(&cfg, []QuickProfile{a}, a.Alias) == nil {
		t.Error("budget silently discarded")
	}
}

func TestQuickStatusPrivacy(t *testing.T) {
	const private = "fixture-should-not-leak"
	var redirected atomic.Int32
	other := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { redirected.Add(1) }))
	defer other.Close()
	for _, test := range []struct {
		code     int
		expected string
	}{
		{401, "密钥"}, {403, "权限"}, {404, "接口"}, {429, "限流"}, {500, "上游"}, {307, "重定向"},
	} {
		up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.Header.Get("Authorization") != "Bearer "+private {
				t.Error("profile credential missing")
			}
			if test.code == 307 {
				w.Header().Set("Location", other.URL+"/?secret="+private)
			}
			w.WriteHeader(test.code)
			fmt.Fprint(w, private)
		}))
		p := quickTestProfile(up.URL)
		p.APIKey = private
		_, discovery := DiscoverModels(context.Background(), p)
		for _, err := range []error{discovery, ProbeProfile(context.Background(), p)} {
			if err == nil || !strings.Contains(err.Error(), test.expected) || strings.Contains(err.Error(), private) || strings.Contains(err.Error(), up.URL) {
				t.Error("unexpected error category or unsafe diagnostic", test.code)
			}
		}
		up.Close()
	}
	if redirected.Load() != 0 {
		t.Error("unexpected redirect")
	}
}

func TestQuickProxyAndCancellation(t *testing.T) {
	const private = "synthetic-credential"
	var calls atomic.Int32
	proxy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		if !r.URL.IsAbs() || r.URL.Host != "127.0.0.1:1" || r.Header.Get("Authorization") != "Bearer "+private {
			t.Error("proxy not applied")
		}
		if r.Method == "GET" {
			fmt.Fprintf(w, `{"data":[{"id":"%s"},{"id":"ok"}]}`, private)
			return
		}
		fmt.Fprint(w, "data: "+`{"choices":[{"delta":{"content":" "},"finish_reason":"stop"}]}`+"\n\ndata: [DONE]\n\n")
	}))
	defer proxy.Close()
	p := quickTestProfile("http://127.0.0.1:1")
	p.Proxy, p.APIKey = proxy.URL, private
	ids, err := DiscoverModels(context.Background(), p)
	if err != nil || !slices.Equal(ids, []string{"ok"}) {
		t.Error("unsafe model discovery")
	}
	if ProbeProfile(context.Background(), p) == nil || calls.Load() != 2 {
		t.Error("accepted empty response")
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if err := ProbeProfile(ctx, p); err == nil || !strings.Contains(err.Error(), "取消") {
		t.Error("missing cancellation")
	}
}
