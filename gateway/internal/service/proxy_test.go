package service

import (
	"context"
	"errors"
	"net"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"sync/atomic"
	"testing"
)

func TestKimiRetriesOnlyAStalledHandshake(t *testing.T) {
	for _, tc := range []struct {
		err    error
		cancel bool
		want   int
	}{
		{nil, false, 1},
		{errors.New("refused"), false, 1},
		{context.DeadlineExceeded, false, 2},
		{context.DeadlineExceeded, true, 1},
	} {
		ctx, cancel := context.WithCancel(context.Background())
		calls := 0
		dial := kimiDialer(func(first context.Context, _, _ string) (net.Conn, error) {
			calls++
			if tc.cancel {
				cancel()
			}
			if _, bounded := first.Deadline(); bounded != (calls == 1) {
				t.Error("incorrect dial deadline")
			}
			return nil, tc.err
		})
		_, err := dial(ctx, "tcp", "api.kimi.com:443")
		cancel()
		if calls != tc.want || err != tc.err {
			t.Fatalf("got %d attempts and %v", calls, err)
		}
	}
}

func TestProxyOnlyForOfficialOpenAI(t *testing.T) {
	cfg := testCfg(t)
	for _, invalid := range []string{"http://example.invalid:10808", "http://user:pass@127.0.0.1:10808", "http://127.0.0.1:10808/other", "socks5://127.0.0.1"} {
		cfg.OpenAIProxy = invalid
		if cfg.validate() == nil {
			t.Fatal("invalid proxy accepted")
		}
		cfg.OpenAIProxy = ""
		cfg.KimiProxy = invalid
		if cfg.validate() == nil {
			t.Fatal("invalid Kimi proxy accepted")
		}
		cfg.KimiProxy = ""
	}
	var connects atomic.Int32
	proxy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		connects.Add(1)
		if r.Method != "CONNECT" || r.Host != "api.openai.com:443" || r.Header.Get("Authorization") != "" {
			t.Error("unexpected tunnel request")
		}
		http.Error(w, "test", http.StatusBadGateway)
	}))
	defer proxy.Close()
	t.Setenv("HTTPS_PROXY", proxy.URL)
	t.Setenv("OAI_URL", "https://api.openai.com/v1/responses")
	t.Setenv("MIAO_OPENAI_KEY", "openai-fixture")
	t.Setenv("KIMI_URL", "https://api.kimi.com/coding/v1/chat/completions")
	t.Setenv("MIAO_KIMI_KEY", "kimi-fixture")
	t.Setenv("NAME", "fixture")
	cfg.Projects["private"] = []string{"openai", "kimi"}
	cfg.Models = map[string]Model{
		"openai": {Protocol: "openai_responses", URL: "OAI_URL", Name: "NAME", Key: "MIAO_OPENAI_KEY"},
		"kimi":   {Protocol: "openai_chat", URL: "KIMI_URL", Name: "NAME", Key: "MIAO_KIMI_KEY"},
	}
	cfg.OpenAIProxy = proxy.URL
	server, err := New(cfg, filepath.Join(t.TempDir(), "test.db"))
	if err != nil {
		t.Fatal(err)
	}
	defer server.Close()
	if server.providers["kimi"].(Chat).client.Transport.(*http.Transport).Proxy != nil {
		t.Fatal("unrelated provider received a proxy")
	}
	_, err = server.providers["openai"].Generate(context.Background(), Request{}, func(string, any) error { return nil })
	if err == nil || connects.Load() != 1 {
		t.Fatal("expected exactly one rejected tunnel")
	}
	var kimiConnects atomic.Int32
	local := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		kimiConnects.Add(1)
		if r.Method != "CONNECT" || r.Host != "api.kimi.com:443" || r.Header.Get("Authorization") != "" {
			t.Error("unexpected Kimi tunnel request")
		}
		http.Error(w, "test", http.StatusBadGateway)
	}))
	defer local.Close()
	cfg.KimiProxy = local.URL
	separate, err := New(cfg, filepath.Join(t.TempDir(), "test.db"))
	if err != nil {
		t.Fatal(err)
	}
	defer separate.Close()
	_, err = separate.providers["kimi"].Generate(context.Background(), Request{}, func(string, any) error { return nil })
	if err == nil || kimiConnects.Load() != 1 || connects.Load() != 1 {
		t.Fatal("Kimi must use its own explicit proxy")
	}
}
