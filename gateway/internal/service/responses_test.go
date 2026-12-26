package service

import (
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestResponsesToolRoundTripAndCost(t *testing.T) {
	payloads := make(chan []byte, 2)
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/v1/responses" || r.Header.Get("Authorization") != "Bearer fixture" || r.Method != "POST" {
			t.Error("wrong endpoint or credentials")
		}
		raw, _ := io.ReadAll(r.Body)
		payloads <- raw
		w.Header().Set("Content-Type", "text/event-stream")
		var output string
		if strings.Contains(string(raw), "function_call_output") {
			fmt.Fprint(w, "data: {\"type\":\"response.output_text.delta\",\"delta\":\"通过\"}\n\n")
			output = `{"type":"message","status":"completed","phase":"final_answer","content":[{"type":"output_text","text":"通过"}]}`
		} else {
			fmt.Fprint(w, "data: {\"type\":\"response.function_call_arguments.delta\",\"delta\":\"{\"}\n\n")
			output = `{"type":"reasoning","id":"rs_123","encrypted_content":"opaque","summary":[{"text":"do-not-log"}]},` +
				`{"type":"function_call","id":"fc_1","call_id":"call_a","name":"read_file","arguments":"{\"path\":\"a.py\"}"},` +
				`{"type":"function_call","id":"fc_2","call_id":"call_b","name":"read_file","arguments":"{\"path\":\"b.py\"}"}`
		}
		fmt.Fprintf(w, "event: response.completed\ndata: "+`{"type":"response.completed","response":{"status":"completed","output":[%s],"usage":{"input_tokens":123,"output_tokens":9,"total_tokens":132,"output_tokens_details":{"reasoning_tokens":3}}}}`+"\n\n", output)
	}))
	defer up.Close()

	t.Setenv("FIXTURE_ENDPOINT", up.URL+"/v1/responses")
	t.Setenv("FIXTURE_MODEL", "test-model")
	t.Setenv("FIXTURE_TOKEN", "fixture")
	cfg := testCfg(t)
	cfg.Models["local"] = Model{Protocol: "openai_responses", URL: "FIXTURE_ENDPOINT", Key: "FIXTURE_TOKEN", Name: "FIXTURE_MODEL", Tools: true,
		TokenCounter: "byte_estimate", Window: 65536, Price: &Price{Input: 1000000, Output: 2000000}}
	cfg.Budgets = map[string]int64{"private": 100000}
	s, err := New(cfg, ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	q := Request{ID: "first", Project: "private", Selector: "role:code", MaxTokens: 800,
		Messages: []Message{{Role: "system", Content: "review"}, {Role: "user", Content: "earlier"}, {Role: "assistant", Content: "OK"}, {Role: "user", Content: "go"}},
		Tools:    []Tool{{Name: "read_file", Description: "read", Parameters: map[string]any{"type": "object"}}}}
	sendTurn := func() (string, []map[string]any) {
		b, _ := json.Marshal(q)
		var quote struct {
			Input int `json:"input_tokens"`
		}
		if json.Unmarshal([]byte(measure(t, s, string(b), 200)), &quote) != nil || len(payloads) != 0 {
			t.Fatal("unexpected upstream preflight")
		}
		stream := post(t, s, string(b), 200)
		if !strings.Contains(stream, "event: completed") || !strings.Contains(stream, "event: usage") ||
			strings.Contains(stream, "opaque") || strings.Contains(stream, "do-not-log") || strings.Contains(stream, "fixture") {
			t.Fatal("bad completion or private data exposed")
		}
		raw := <-payloads
		if quote.Input != len(raw)+64 {
			t.Fatal("preflight used a different request format")
		}
		var payload struct {
			Store        *bool
			Stream       bool
			Model        string
			Input, Tools []map[string]any
			Reasoning    struct{ Effort string }
			MaxTokens    int `json:"max_output_tokens"`
		}
		if json.Unmarshal(raw, &payload) != nil || payload.Store == nil || *payload.Store || !payload.Stream || payload.Model != "test-model" ||
			payload.Reasoning.Effort != "low" || payload.MaxTokens != 800 || len(payload.Tools) != 1 || payload.Tools[0]["strict"] != false ||
			payload.Tools[0]["type"] != "function" || payload.Tools[0]["name"] != "read_file" || payload.Tools[0]["parameters"] == nil {
			t.Fatal("unexpected Responses request")
		}
		return stream, payload.Input
	}
	stream, inputs := sendTurn()
	if len(inputs) != 4 || inputs[2]["role"] != "assistant" || inputs[2]["content"] != "OK" || strings.Count(stream, "event: tool_delta") != 2 {
		t.Fatal("missing history or parallel tool calls")
	}
	var completed struct{ Data Message }
	_, last, _ := strings.Cut(stream, "event: completed\ndata: ")
	if json.Unmarshal([]byte(last), &completed) != nil || len(completed.Data.Calls) != 2 || completed.Data.Calls[0].ID != "call_a" ||
		completed.Data.Calls[1].Arguments["path"] != "b.py" {
		t.Fatal("invalid native completion")
	}
	q.ID = "second"
	q.Messages = append(q.Messages, completed.Data, Message{Role: "tool", CallID: "call_a", Content: "one"}, Message{Role: "tool", CallID: "call_b", Content: "two"})
	stream, inputs = sendTurn()
	if len(inputs) != 9 || inputs[4]["encrypted_content"] != "opaque" || inputs[5]["type"] != "function_call" ||
		inputs[5]["call_id"] != "call_a" || inputs[5]["arguments"] != `{"path":"a.py"}` ||
		inputs[7]["type"] != "function_call_output" || inputs[8]["call_id"] != "call_b" || inputs[8]["output"] != "two" {
		t.Fatal("missing continuation or mismatched tool output")
	}
	if !strings.Contains(stream, "event: text_delta") || !strings.Contains(stream, `"content":"通过"`) {
		t.Fatal("missing final text")
	}
	usage := totals(t, s)
	if usage.Spent != 282 || usage.Reserved != 0 || usage.Models[0].Input != 246 || usage.Models[0].Output != 18 {
		t.Fatal("Responses usage did not settle at actual input/output counts")
	}
	if strings.Contains(get(t, s, "/v1/requests/first", 200), "opaque") {
		t.Fatal("continuation persisted in receipt")
	}
}

func TestResponsesOnlyCompletedItemsAreActionable(t *testing.T) {
	p := &Responses{}
	accept := func(string, any) error { return nil }
	const tool = `{"type":"function_call","name":"read_file","call_id":"one","arguments":"{}"}`
	completed := func(output string) string {
		return `data: {"type":"response.completed","response":{"status":"completed","output":[` + output + `]}}`
	}
	for _, stream := range []string{
		`data: {"type":"response.output_text.done","text":"partial"}`,
		`data: {"type":"response.function_call_arguments.done","arguments":"{}"}`,
		`data: {"type":"response.incomplete","response":{"usage":{"input_tokens":3}}}`,
		`data: {"type":"response.failed"}`,
		`data: {"type":"error"}`,
		`data: {"type":"response.completed","response":{"status":"failed"}}`,
		`data: [DONE]`, completed(tool + "," + tool), completed(strings.Replace(tool, `"{}"`, `"[]"`, 1)),
		completed(`{"type":"function_call","name":"edit_files","call_id":"a","arguments":"{"}`),
		completed(`{"type":"reasoning","encrypted_content":"opaque"}`),
	} {
		a, err := p.parse(strings.NewReader(stream), Request{}, accept)
		if err != errIncomplete || len(a.Message.Calls) != 0 {
			t.Fatal("accepted partial response")
		}
	}
	answer, err := p.parse(strings.NewReader(completed(`{"type":"message","phase":"commentary","content":[{"type":"output_text","text":"working"}]},`+
		`{"type":"message","phase":"final_answer","content":[{"type":"output_text","text":"PASS"}]}`)), Request{}, accept)
	if err != nil || answer.Message.Content != "PASS" {
		t.Fatal("review text polluted by progress")
	}
}

func TestResponsesContinuationScopeAndBound(t *testing.T) {
	p := &Responses{}
	k := key{"a", "project", "one"}
	p.remember(k, []any{"opaque"})
	if p.prior(k) == nil || p.prior(key{"other", "project", "one"}) != nil || p.prior(key{"a", "other", "one"}) != nil ||
		p.prior(key{"a", "project", "other"}) != nil || (&Responses{}).prior(k) != nil {
		t.Fatal("wrong scope")
	}
	p.recent[0].until = time.Now().Add(-time.Minute)
	if p.prior(k) != nil {
		t.Fatal("reused expired continuation")
	}
	for i := 0; i < 64; i++ {
		p.remember(key{"a", "project", fmt.Sprint(i)}, []any{"opaque"})
	}
	if len(p.recent) > 32 || p.prior(key{"a", "project", "1"}) != nil {
		t.Fatal("unbounded cache")
	}
}

func TestKimiAndResponsesEndpointsAndSubscription(t *testing.T) {
	cfg := testCfg(t)
	t.Setenv("FIXTURE_MODEL", "m")
	t.Setenv("MIAO_KIMI_KEY", "fixture-kimi")
	t.Setenv("MIAO_STRATA_KEY", "fixture-local")
	t.Setenv("MIAO_OPENAI_KEY", "fixture-openai")
	const coding = "https://api.kimi.com/coding/v1/chat/completions"
	const responses = "https://api.openai.com/v1/responses"
	model := Model{Protocol: "openai_chat", URL: "FIXTURE_ENDPOINT", Name: "FIXTURE_MODEL", Key: "MIAO_KIMI_KEY", Price: &Price{}, Subscription: true}
	check := func(endpoint string, ok bool) {
		cfg.Models["local"] = model
		t.Setenv("FIXTURE_ENDPOINT", endpoint)
		if (cfg.validate() == nil) != ok {
			t.Fatalf("invalid validation for %s", endpoint)
		}
	}
	check("https://api.kimi.ai/coding/v1/chat/completions", true)
	check("https://api.kimi.ai.example.invalid/coding/v1/chat/completions", false)
	check(coding, true)
	s, err := New(cfg, ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	if !strings.Contains(get(t, s, "/v1/models", 200), `"subscription":true`) {
		t.Fatal("missing flag")
	}
	check(responses, false)
	for _, secret := range []string{"fixture-local", "fixture-openai"} {
		t.Setenv("MIAO_KIMI_KEY", secret)
		check(coding, false)
	}
	t.Setenv("MIAO_KIMI_KEY", "fixture-kimi")
	model.Subscription = false
	check(coding, false)
	model.Price = nil
	model.Protocol = "openai_responses"
	check(coding, false)
	model.Key = "MIAO_OPENAI_KEY"
	check(responses, true)
	check("https://api.openai.com/v1/chat/completions", false)
	model.TokenCounter = "strata"
	check(responses, false)
}
