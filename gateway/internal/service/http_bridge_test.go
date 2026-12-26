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

func bridgeFixture(base string) QuickProfile {
	return QuickProfile{Alias: "mine", Protocol: "custom", BaseURL: base, Model: "自托管 模型", APIKey: "synthetic-credential",
		Bridge: &HTTPBridge{Path: "/submit", Header: "X-Private-Token", Prefix: "Token ",
			Body:   `{"settings":{"number":9007199254740993,"model":"$model","limit":"$max_tokens","inputs":["$prompt",{"turns":"$messages"}],"literal":"before $prompt"}}`,
			Result: "choices.0.output.*.text", ModelsPath: "/catalog", ModelsField: "groups.*.items.*.id"}}
}

func TestHTTPBridgeProfileProbeAndInference(t *testing.T) {
	var posts atomic.Int32
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("X-Private-Token") != "Token synthetic-credential" || r.Header.Get("Authorization") != "" {
			t.Error("wrong bridge credentials")
		}
		if r.Method == "GET" && r.URL.Path == "/service/catalog" {
			fmt.Fprint(w, `{"groups":[{"items":[{"id":"自托管 模型"},{"id":"q:7b"},{"id":"synthetic-credential"}]},{"items":[{"id":"q:7b"},{"id":"Claude-3"}]}]}`)
			return
		}
		if r.Method != "POST" || r.URL.Path != "/service/submit" {
			t.Error("wrong method or prefix", r.URL.Path)
		}
		index := posts.Add(1)
		raw, _ := io.ReadAll(r.Body)
		if strings.Contains(string(raw), "synthetic-credential") || !strings.Contains(string(raw), "9007199254740993") {
			t.Error("wrong template expansion")
		}
		var payload struct {
			Settings struct {
				Model, Literal string
				Limit          int
				Inputs         []json.RawMessage
			}
		}
		if json.Unmarshal(raw, &payload) != nil || payload.Settings.Model != "自托管 模型" || payload.Settings.Literal != "before $prompt" ||
			payload.Settings.Limit == 0 || len(payload.Settings.Inputs) != 2 {
			t.Error("missing bridge fields")
			w.WriteHeader(400)
			return
		}
		if index == 2 && string(payload.Settings.Inputs[0]) != `"test"` {
			t.Error("wrong final prompt")
		}
		fmt.Fprint(w, `{"choices":[{"output":[{"text":"hello"},{"text":" world"}]}]}`)
	}))
	defer up.Close()
	p := bridgeFixture(up.URL + "/service/")
	resolved, ids, err := DiscoverProfile(context.Background(), p)
	if err != nil || resolved.Protocol != "custom" || resolved.BaseURL != up.URL+"/service" || !slices.Equal(ids, []string{"自托管 模型", "q:7b"}) {
		t.Fatal(err, ids)
	}
	if err := ProbeProfile(context.Background(), p); err != nil {
		t.Fatal(err)
	}
	cfg := testCfg(t)
	if err := ApplyProfiles(&cfg, []QuickProfile{p}, p.Alias); err != nil {
		t.Fatal(err)
	}
	p.Bridge.Path = "/modified"
	s := retrievalServer(t, cfg)
	if !s.localEndpoint("mine") {
		t.Fatal("wrong local status")
	}
	measure(t, s, input, 200)
	out := post(t, s, input, 200)
	if posts.Load() != 2 || !strings.Contains(out, `"content":"hello world"`) || strings.Contains(out, p.APIKey) {
		t.Error("wrong bridge output")
	}
	if strings.Contains(get(t, s, "/v1/models", 200), p.APIKey) {
		t.Error("credential in public catalog")
	}
}

func TestHTTPBridgeArraysAreValues(t *testing.T) {
	p := bridgeFixture("http://127.0.0.1:1")
	p.Bridge.Body = `["$prompt",{"history":"$messages","options":["$model","$max_tokens"]}]`
	p, err := NormalizeProfile(p)
	if err != nil {
		t.Fatal(err)
	}
	const injection = `"},"force":true,"arg":"$model`
	q := Request{Messages: []Message{{Role: "user", Content: "first"}, {Role: "assistant", Content: "next"}, {Role: "user", Content: injection}}, MaxTokens: 71}
	a := p.customAdapter(nil, nil).(*bridgeAdapter)
	var rows []json.RawMessage
	if json.Unmarshal(a.body(q), &rows) != nil || len(rows) != 2 {
		t.Fatal("not an array")
	}
	var prompt string
	var nested struct {
		History []Message
		Options []any
	}
	if json.Unmarshal(rows[0], &prompt) != nil || prompt != injection || json.Unmarshal(rows[1], &nested) != nil ||
		len(nested.History) != 3 || nested.History[2].Content != injection || !slices.Equal(nested.Options, []any{p.Model, float64(71)}) {
		t.Error("user input reinterpreted as template syntax")
	}
	if got := bridgeStrings([]any{[]any{"one", "second"}, []any{"three", "four"}}, "*.1"); !slices.Equal(got, []string{"second", "four"}) {
		t.Error(got)
	}
	q.Tools = []Tool{{Name: "write"}}
	if a.body(q) != nil {
		t.Error("unsupported tools silently dropped")
	}
}

func TestHTTPBridgeUnsafeSettings(t *testing.T) {
	for _, bad := range []string{"//other.invalid/run", "https://other.invalid/path", "/../outside", "/a/./b", "/%2e%2e/path", "/a?key=bad", "/a#frag", "/a\\b", "/a\nb"} {
		for _, catalog := range []bool{false, true} {
			p := bridgeFixture("http://127.0.0.1:1")
			if catalog {
				p.Bridge.ModelsPath = bad
			} else {
				p.Bridge.Path = bad
			}
			if _, err := NormalizeProfile(p); err == nil {
				t.Error("accepted path", bad)
			}
		}
	}
	for _, header := range []string{"", "Host", "Content-Length", "PrOxy-Authorization", "X-Forwarded-Host", "X\nInjected", "Accept", "Transfer_Encoding"} {
		p := bridgeFixture("http://127.0.0.1:1")
		p.Bridge.Header = header
		if _, err := NormalizeProfile(p); err == nil {
			t.Error("accepted header", header)
		}
	}
	for _, change := range []func(*QuickProfile){
		func(p *QuickProfile) { p.Bridge.Prefix = "Token\r\nInjected: yes" },
		func(p *QuickProfile) { p.Bridge.Body = `{"$prompt":"never expanded"}` },
		func(p *QuickProfile) { p.Bridge.Body = `{"v":"$prompt literal"}` },
		func(p *QuickProfile) { p.Bridge.Body = `{"v":"$prompt","key":"synthetic-credential"}` },
		func(p *QuickProfile) { p.Bridge.Body = `["$messages"] {}` },
		func(p *QuickProfile) { p.Bridge.Result = "value..text" },
		func(p *QuickProfile) { p.Tools = true },
		func(p *QuickProfile) { p.Vision = true },
		func(p *QuickProfile) { p.Protocol = "openai_chat" },
	} {
		p := bridgeFixture("http://127.0.0.1:1")
		change(&p)
		if _, err := NormalizeProfile(p); err == nil || strings.Contains(err.Error(), p.APIKey) {
			t.Error("invalid or unsafe validation")
		}
	}
}

func TestHTTPBridgeRejectsPartialErrorsAndRedirects(t *testing.T) {
	var hit atomic.Int32
	other := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { hit.Add(1) }))
	defer other.Close()
	for _, test := range []struct {
		code  int
		reply string
	}{
		{307, `{}`}, {401, `{"text":"synthetic-credential"}`}, {202, `{"text":"pending"}`}, {206, `{"text":"partial"}`},
		{200, `{"text":"forbidden","error":{"message":"private"}}`}, {200, `{"text":"synthetic-credential"}`},
		{200, `{"text":true}`}, {200, `{"text":"ok"}` + strings.Repeat(" ", 4<<20)},
	} {
		up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if test.code == 307 {
				w.Header().Set("Location", other.URL)
			}
			w.WriteHeader(test.code)
			fmt.Fprint(w, test.reply)
		}))
		p := bridgeFixture(up.URL)
		p.Bridge.Result = "text"
		if err := ProbeProfile(context.Background(), p); err == nil || strings.Contains(err.Error(), p.APIKey) {
			t.Error("unsafe result", test.code)
		}
		up.Close()
	}
	if hit.Load() != 0 {
		t.Error("followed redirect")
	}
}
