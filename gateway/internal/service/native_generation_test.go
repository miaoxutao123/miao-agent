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

type nativeTestCase struct {
	protocol, list, path, catalog, text, call, header, auth string
}

var nativeCases = []nativeTestCase{
	{"anthropic_messages", "/v1/models", "/v1/messages",
		`{"data":[{"type":"model","id":"demo"},{"type":"model","id":"claude-test"}],"has_more":false}`,
		`{"type":"message","role":"assistant","content":[{"type":"thinking","thinking":"private"},{"type":"text","text":"OK"}],"stop_reason":"end_turn","usage":{"input_tokens":7,"output_tokens":2}}`,
		`{"type":"message","role":"assistant","content":[{"type":"tool_use","id":"tool-1","name":"read_item","input":{"n":1}}],"stop_reason":"tool_use"}`,
		"x-api-key", "fixture-key"},
	{"gemini_generate", "/v1beta/models", "/v1beta/models/demo:generateContent",
		`{"models":[{"name":"models/demo","supportedGenerationMethods":["generateContent"]},{"name":"models/vector","supportedGenerationMethods":["embedContent"]}]}`,
		`{"candidates":[{"finishReason":"STOP","content":{"role":"model","parts":[{"thought":true,"text":"private"},{"text":"OK"}]}}],"usageMetadata":{"promptTokenCount":7,"candidatesTokenCount":1,"thoughtsTokenCount":1}}`,
		`{"candidates":[{"finishReason":"STOP","content":{"role":"model","parts":[{"thoughtSignature":"opaque-signature","functionCall":{"name":"read_item","args":{"n":1}}}]}}]}`,
		"x-goog-api-key", "fixture-key"},
	{"ollama_chat", "/api/tags", "/api/chat",
		`{"models":[{"name":"demo","model":"demo"},{"name":"demo"}]}`,
		`{"message":{"role":"assistant","content":"OK","thinking":"private"},"done":true,"done_reason":"stop","prompt_eval_count":7,"eval_count":2}`,
		`{"message":{"role":"assistant","content":"","tool_calls":[{"function":{"name":"read_item","arguments":{"n":1}}}]},"done":true}`,
		"Authorization", "Bearer fixture-key"},
}

func TestNativeProfileRoundTrip(t *testing.T) {
	for _, test := range nativeCases {
		t.Run(test.protocol, func(t *testing.T) {
			var generated atomic.Int32
			upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.Header.Get(test.header) != test.auth || r.URL.RawQuery != "" {
					t.Error("wrong authentication")
				}
				if test.header != "Authorization" && r.Header.Get("Authorization") != "" {
					t.Error("duplicate auth")
				}
				if test.protocol == "anthropic_messages" && r.Header.Get("anthropic-version") != "2023-06-01" {
					t.Error("missing messages version")
				}
				switch {
				case r.Method == "GET" && r.URL.Path == test.list:
					fmt.Fprint(w, test.catalog)
				case r.Method == "POST" && r.URL.Path == test.path:
					generated.Add(1)
					raw, _ := io.ReadAll(r.Body)
					if !json.Valid(raw) || strings.Contains(string(raw), "fixture-key") || strings.Contains(string(raw), `"stream":true`) {
						t.Error("unexpected request")
					}
					fmt.Fprint(w, test.text)
				default:
					t.Error("unexpected request", r.URL.Path)
					w.WriteHeader(400)
				}
			}))
			defer upstream.Close()
			p := QuickProfile{Alias: "native", Protocol: test.protocol, BaseURL: upstream.URL, APIKey: "fixture-key", Tools: true, Vision: true}
			resolved, ids, err := DiscoverProfile(context.Background(), p)
			if err != nil || !slices.Equal(ids, []string{"demo"}) || resolved.Protocol != test.protocol {
				t.Fatal(ids, err)
			}
			p.Model = "demo"
			if err := ProbeProfile(context.Background(), p); err != nil {
				t.Fatal(err)
			}
			cfg := testCfg(t)
			if err := ApplyProfiles(&cfg, []QuickProfile{p}, p.Alias); err != nil {
				t.Fatal(err)
			}
			s := retrievalServer(t, cfg)
			if !s.localEndpoint(p.Alias) {
				t.Fatal("local endpoint misclassified")
			}
			measure(t, s, input, 200)
			got := post(t, s, input, 200)
			if !strings.Contains(got, `"content":"OK"`) || strings.Contains(got, "private") || !strings.Contains(got, "event: completed") {
				t.Fatal(got)
			}
			post(t, s, input, 409)
			row := totals(t, s).Models[0]
			if row.Input != 7 || row.Output != 2 || row.Completed != 1 || generated.Load() != 2 {
				t.Error(row)
			}
			// A fully qualified endpoint remains stable across save, list and probe.
			full := p
			full.Protocol = "auto"
			full.BaseURL = upstream.URL + test.path
			n, err := DetectProfile(context.Background(), full)
			if err != nil || n.Protocol != test.protocol || n.prefix()+n.suffix() != full.BaseURL {
				t.Error(n.Protocol, err)
			}
		})
	}
}

func TestNativeVisionAndToolRoundTrip(t *testing.T) {
	for _, test := range nativeCases {
		t.Run(test.protocol, func(t *testing.T) {
			p := newNative(Chat{model: "demo"}, test.protocol)
			var parts []ContentPart
			if err := json.Unmarshal([]byte(mixedItem), &parts); err != nil {
				t.Fatal(err)
			}
			q := Request{ID: "test", client: "c", Project: "project", MaxTokens: 128,
				Messages: []Message{{Role: "system", Content: "instructions"}, {Role: "user", Parts: parts[:2]}},
				Tools:    []Tool{{Name: "read_item", Description: "read", Parameters: map[string]any{"type": "object"}}}}
			if !q.validMedia() {
				t.Fatal("bad fixture")
			}
			body := string(p.body(q))
			if !strings.Contains(body, "iVBOR") || strings.Contains(body, "data:image") || !strings.Contains(body, "instructions") ||
				!strings.Contains(body, "read_item") || !strings.Contains(body, "caption") {
				t.Fatal(body)
			}
			var events []string
			a, err := p.read(strings.NewReader(test.call), q, func(name string, v any) error { events = append(events, name); return nil })
			if err != nil || !slices.Equal(events, []string{"tool_delta"}) || len(a.Message.Calls) != 1 {
				t.Fatal(err, events)
			}
			call := a.Message.Calls[0]
			if call.ID == "" || call.Name != "read_item" || call.Arguments["n"] != float64(1) {
				t.Fatal(call)
			}
			q.Messages = append(q.Messages, a.Message, Message{Role: "tool", CallID: call.ID, Content: "result-value"})
			follow := string(p.body(q))
			if !strings.Contains(follow, "result-value") {
				t.Fatal("lost tool result")
			}
			switch test.protocol {
			case "gemini_generate":
				if !strings.Contains(follow, "functionResponse") || !strings.Contains(follow, "opaque-signature") {
					t.Fatal("lost continuation")
				}
				q.Project = "other"
				if strings.Contains(string(p.body(q)), "opaque-signature") {
					t.Fatal("cross-project signature")
				}
			case "anthropic_messages":
				if !strings.Contains(follow, "tool_result") || !strings.Contains(follow, "tool_use_id") {
					t.Fatal("missing linked tool result")
				}
			case "ollama_chat":
				if !strings.Contains(follow, `"tool_name":"read_item"`) {
					t.Fatal("missing tool name")
				}
			}
			q.Messages[1].Parts = parts
			if p.body(q) != nil {
				t.Fatal("unsupported media silently removed")
			}
		})
	}
}

func TestNativeRejectIncompleteAndUndeclaredTools(t *testing.T) {
	for _, test := range nativeCases {
		p := newNative(Chat{}, test.protocol)
		invalid := strings.NewReplacer("end_turn", "max_tokens", "STOP", "MAX_TOKENS", `"done":true`, `"done":false`).Replace(test.text)
		for _, raw := range []string{test.call, invalid, test.text + "{}", test.text[:len(test.text)-1], `{"error":"private"}`} {
			_, err := p.read(strings.NewReader(raw), Request{}, func(string, any) error { t.Fatal("partial output"); return nil })
			if err != errIncomplete {
				t.Error(test.protocol, err)
			}
		}
	}
}

func TestNativeAutoCatalogConfined(t *testing.T) {
	for _, test := range nativeCases {
		t.Run(test.protocol, func(t *testing.T) {
			var count atomic.Int32
			up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				count.Add(1)
				if r.Method != "GET" {
					t.Error("discovery generated text")
				}
				if r.URL.Path != test.list {
					w.WriteHeader(404)
					return
				}
				fmt.Fprint(w, test.catalog)
			}))
			defer up.Close()
			p := QuickProfile{BaseURL: up.URL, Protocol: "auto"}
			found, ids, err := DiscoverProfile(context.Background(), p)
			if err != nil || found.Protocol != test.protocol || len(ids) != 1 || ids[0] != "demo" {
				t.Fatal(found.Protocol, ids, err)
			}
			count.Store(0)
			p.APIKey = "fixture-key"
			_, _, _ = DiscoverProfile(context.Background(), p)
			if count.Load() != 1 {
				t.Error("attempted alternate path with secret")
			}
		})
	}
}

func TestAutoCompatibleListAndPathPrefixes(t *testing.T) {
	var calls atomic.Int32
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		if r.Method != "GET" {
			t.Error("unexpected inference during discovery")
		}
		fmt.Fprint(w, `{"data":[{"id":"本地 自托管 (Q4)"},{"id":"provider/Claude-v2"}]}`)
	}))
	defer up.Close()
	for _, prefix := range []string{"", "/v1", "/team/v1/models"} {
		n, ids, err := DiscoverProfile(context.Background(), QuickProfile{Protocol: "auto", BaseURL: up.URL + prefix})
		if err != nil || n.Protocol != "openai_chat" || !slices.Equal(ids, []string{"本地 自托管 (Q4)"}) {
			t.Fatal(err, ids)
		}
		if prefix != "" && n.BaseURL != up.URL+strings.TrimSuffix(prefix, "/models") {
			t.Error("bad model list base", n.BaseURL)
		}
	}
	before := calls.Load()
	for _, bad := range []QuickProfile{
		{BaseURL: up.URL, Protocol: "not_supported", Model: "test"},
		{BaseURL: up.URL + "/v1/messages", Protocol: "openai_chat", Model: "test"},
		{BaseURL: up.URL, Protocol: "anthropic_messages", Model: "Claude 3.5"},
		{BaseURL: up.URL + "/models/first:generateContent", Protocol: "gemini_generate", Model: "other"},
	} {
		if ProbeProfile(context.Background(), bad) == nil {
			t.Fatal("bad profile accepted")
		}
	}
	if calls.Load() != before {
		t.Fatal("sent invalid profile to upstream")
	}
	for _, row := range []struct{ path, protocol, model, want string }{
		{"/custom/anthropic/v1", "anthropic_messages", "kimi-compatible", "/custom/anthropic/v1/messages"},
		{"/custom/v1beta/models", "gemini_generate", "models/gemini-demo", "/custom/v1beta/models/gemini-demo:generateContent"},
		{"/custom/api/tags", "auto", "model:latest", "/custom/api/chat"},
	} {
		p, err := NormalizeProfile(QuickProfile{Alias: "demo", BaseURL: up.URL + row.path, Protocol: row.protocol, Model: row.model})
		if err != nil || p.prefix()+p.suffix() != up.URL+row.want {
			t.Error(row, err)
		}
	}
}
