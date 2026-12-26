package main

import (
	"miao.local/gateway/internal/service"
	"testing"
)

func TestAutomaticOpenAIRoute(t *testing.T) {
	for _, r := range []struct{ base, proto, want string }{
		{"https://api.openai.com/v1", "auto", "openai_responses"},
		{"https://api.openai.com/v1/models", "auto", "openai_responses"},
		{"https://api.openai.com/v1/chat/completions", "auto", "openai_chat"},
		{"https://api.openai.com/v1", "openai_chat", "openai_chat"},
		{"https://example.org/v1", "auto", "auto"},
	} {
		p, err := service.NormalizeProfile(service.QuickProfile{Alias: "test", BaseURL: r.base, Protocol: r.proto, APIKey: "example-value", Model: "any"})
		if err != nil || p.Protocol != r.want {
			t.Errorf("unexpected auto route: %s (%v)", p.Protocol, err)
		}
	}
}
