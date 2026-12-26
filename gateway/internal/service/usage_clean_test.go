package service

import (
	"encoding/json"
	"strings"
	"testing"
)

func TestDiscardUntrustedUsageMetadata(t *testing.T) {
	got := generationUsage(json.RawMessage(`{"prompt_tokens":12,"completion_tokens":3,"metadata":"sensitive","prompt_tokens_details":{"cached_tokens":4,"image_url":"sensitive","image_tokens":"sensitive"}}`))
	a, b, ok := tokens(got)
	if !ok || a != 12 || b != 3 || strings.Contains(string(got), "sensitive") || !strings.Contains(string(got), "cached_tokens") {
		t.Fatal(string(got))
	}
	if generationUsage(json.RawMessage(`{"prompt_tokens":-1,"output_tokens":"abc"}`)) != nil {
		t.Fatal("invalid counts retained")
	}
}
