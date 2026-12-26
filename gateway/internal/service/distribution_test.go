package service

import "testing"

func TestDistributionRoutes(t *testing.T) {
	cfg := testCfg(t)
	for _, row := range []struct {
		url, name, key string
		want           bool
	}{
		{"https://api.anthropic.com/v1/messages", "custom", "PROVIDER", false},
		{"https://API.ANTHROPIC.COM./v1/messages", "custom", "PROVIDER", false},
		{"https://example.org/v1/chat/completions", "Claude-sample", "PROVIDER", false},
		{"https://example.org/v1/chat/completions", "anthropic/claude-sample", "PROVIDER", false},
		{"http://127.0.0.1:8080/v1/chat/completions", "example", "ANTHROPIC_API_KEY", false},
		{"http://127.0.0.1:8080/v1/chat/completions", "local", "PROVIDER", true},
	} {
		cfg.Models["local"] = Model{Protocol: "openai_chat", Key: row.key, URL: "TEST_URL", Name: "TEST_NAME"}
		t.Setenv("TEST_URL", row.url)
		t.Setenv("TEST_NAME", row.name)
		t.Setenv(row.key, "fixture")
		if (cfg.validate() == nil) != row.want {
			t.Fatalf("unexpected route for %s", row.name)
		}
	}
}
