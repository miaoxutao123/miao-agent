package service

import (
	"encoding/base64"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"sync/atomic"
	"testing"
)

const (
	pngURL    = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
	imagePart = `{"type":"image_url","image_url":{"url":"` + pngURL + `"}}`
	audioPart = `{"type":"input_audio","input_audio":{"data":"UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YQAAAAA=","format":"wav"}}`
	videoPart = `{"type":"video_url","video_url":{"url":"data:video/mp4;base64,AAAAGGZ0eXBpc29tAAAAAGlzb21tcDQy"}}`
	textPart  = `{"type":"text","text":"按顺序观察"}`
)

func mediaInput(parts ...string) string {
	return strings.Replace(input, `"test"`, "["+strings.Join(parts, ",")+"]", 1)
}

func TestMediaTextCompatibility(t *testing.T) {
	var q Request
	if err := json.Unmarshal([]byte(input), &q); err != nil || q.Messages[0].Content != "test" || !q.validMedia() {
		t.Fatal("text request lost", err)
	}
	if wire, _ := json.Marshal(q); string(wire) != input {
		t.Fatal("legacy fingerprint would change", string(wire))
	}
}

func TestMediaLocalOnlyPreflightCannotFallBackToRemote(t *testing.T) {
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/v1/models":
			w.WriteHeader(http.StatusServiceUnavailable)
		case "/v1/chat/completions":
			io.WriteString(w, "data: "+`{"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}`+"\n\ndata: [DONE]\n\n")
		default:
			t.Error("unexpected route")
		}
	}))
	defer up.Close()
	cfg := testCfg(t)
	t.Setenv("MEDIA_LOCAL_URL", up.URL+"/v1/chat/completions")
	t.Setenv("MEDIA_REMOTE_URL", "https://example.invalid/v1/chat/completions")
	t.Setenv("MEDIA_NAME", "fixture")
	cfg.Projects["private"] = []string{"local", "cloud"}
	cfg.Roles["code"] = []string{"local", "cloud"}
	cfg.Models["local"] = Model{Protocol: "openai_chat", URL: "MEDIA_LOCAL_URL", Name: "MEDIA_NAME", TokenCounter: "strata", Modalities: []string{"text", "image"}}
	cfg.Models["cloud"] = Model{Protocol: "openai_chat", URL: "MEDIA_REMOTE_URL", Name: "MEDIA_NAME", TokenCounter: "byte_estimate", Window: 8192, Modalities: []string{"text", "image"}}
	s, err := New(cfg, ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	remote := s.providers["cloud"].(Chat)
	remote.client = &http.Client{Transport: diagnosticTransport{code: 403}}
	s.providers["cloud"] = remote
	body := mediaInput(textPart, imagePart)
	// First pin the remote adapter without a restriction. Its byte counter
	// requires no network connection. Reuse the ID under a local-only policy.
	if !strings.Contains(measure(t, s, body, 200), `"model":"cloud"`) {
		t.Fatal("remote counter was not selected for the control")
	}
	local := func(path string, status int, want string) {
		req := httptest.NewRequest("POST", path, strings.NewReader(body))
		req.Header.Set("Authorization", "Bearer "+token)
		req.Header.Set("X-Miao-Local-Only", "1")
		w := httptest.NewRecorder()
		s.ServeHTTP(w, req)
		if w.Code != status || !strings.Contains(w.Body.String(), want) {
			t.Fatal(w.Code, w.Body.String())
		}
	}
	local("/v1/context", 502, "token_counter_unavailable")
	local("/v1/inference", 200, `"model":"local"`)
}

func TestMediaMixedChatPreflightAndBudget(t *testing.T) {
	body := mediaInput(textPart, imagePart, audioPart, videoPart)
	var calls atomic.Int32
	var sentSize atomic.Int64
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		data, _ := io.ReadAll(r.Body)
		sentSize.Store(int64(len(data)))
		if !strings.Contains(string(data), "["+strings.Join([]string{textPart, imagePart, audioPart, videoPart}, ",")+"]") {
			t.Error("incorrect media or changed ordering")
		}
		io.WriteString(w, "data: "+`{"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}],"usage":{"prompt_tokens":8,"completion_tokens":1}}`+"\n\ndata: [DONE]\n\n")
	}))
	defer up.Close()
	cfg := testCfg(t)
	t.Setenv("MEDIA_URL", up.URL)
	t.Setenv("MEDIA_NAME", "fixture")
	cfg.Models["local"] = Model{Protocol: "openai_chat", URL: "MEDIA_URL", Name: "MEDIA_NAME",
		Modalities: []string{"text", "image", "audio", "video"}, TokenCounter: "byte_estimate", Window: 65536,
		Price: &Price{Input: 1000000, Output: 2000000}}
	cfg.Budgets = map[string]int64{"private": 1000000}
	s, err := New(cfg, ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	var pre struct {
		Input int64 `json:"input_tokens"`
	}
	if json.Unmarshal([]byte(measure(t, s, body, 200)), &pre) != nil || pre.Input < 1 {
		t.Fatal("missing media cost estimate")
	}
	edited := strings.Replace(body, "eXBpc29t", "eXBtcDQy", 1)
	if !strings.Contains(post(t, s, edited, 422), "context_required") || calls.Load() != 0 {
		t.Fatal("changed video must require measurement")
	}
	got := post(t, s, body, 200)
	if !strings.Contains(got, "event: completed") || strings.Contains(got, "base64") ||
		sentSize.Load()+64+256 != pre.Input || calls.Load() != 1 {
		t.Fatal("inference and measurement differ", got)
	}
	if !strings.Contains(post(t, s, edited, 409), "request_conflict") || calls.Load() != 1 {
		t.Fatal("video content ignored in request fingerprint")
	}
	if v, err := s.usage("private"); err != nil || v.Spent != 10 || v.Reserved != 0 {
		t.Fatal("failed settlement", v, err)
	}
}

func TestMediaInputRejectedBeforeRouting(t *testing.T) {
	s, err := New(testCfg(t), ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	for i, body := range []string{
		mediaInput(),
		mediaInput(`{"type":"image_url"}`),
		mediaInput(`{"type":"text","text":"ok","path":"ignored"}`),
		mediaInput(strings.Replace(imagePart, pngURL, "file:///tmp/file.png", 1)),
		mediaInput(strings.Replace(imagePart, pngURL, "https://example.invalid/p.png", 1)),
		mediaInput(strings.Replace(imagePart, pngURL, "C:/private.png", 1)),
		mediaInput(strings.Replace(imagePart, "image/png", "image/jpeg", 1)),
		mediaInput(strings.Replace(imagePart, "iVBOR", "!!BOR", 1)),
		mediaInput(strings.Replace(imagePart, `"url":`, `"extra":1,"url":`, 1)),
		mediaInput(strings.Replace(audioPart, "wav", "mp3", 1)),
		mediaInput(strings.Replace(videoPart, "video/mp4", "audio/mp4", 1)),
		mediaInput(strings.Replace(imagePart, `"type":`, `"text":"secret","type":`, 1)),
		strings.Replace(mediaInput(imagePart), `"user"`, `"system"`, 1),
		strings.Replace(mediaInput(imagePart), `"user"`, `"assistant"`, 1),
		strings.Replace(mediaInput(imagePart), `"user"`, `"user","tool_call_id":"x"`, 1),
		mediaInput(slices.Repeat([]string{imagePart}, maxMediaItems+1)...),
		mediaInput(slices.Repeat([]string{textPart}, maxContentParts+1)...),
	} {
		if strings.Contains(post(t, s, body, 400), "base64") || strings.Contains(measure(t, s, body, 400), "base64") {
			t.Fatalf("case %d leaked input", i)
		}
	}
	post(t, s, mediaInput(imagePart), 422)
	measure(t, s, mediaInput(audioPart), 422)
}

func TestMediaAggregateSizeAcrossMessages(t *testing.T) {
	raw := make([]byte, maxMediaBytes/2+1)
	copy(raw, "RIFF0000WAVE")
	part := ContentPart{Type: "input_audio", InputAudio: &InputAudio{Format: "wav", Data: base64.StdEncoding.EncodeToString(raw)}}
	msg := Message{Role: "user", Parts: []ContentPart{part}}
	single, pair := Request{Messages: []Message{msg}}, Request{Messages: []Message{msg, msg}}
	if !single.validMedia() || pair.validMedia() {
		t.Fatal("decoded media quota must apply across messages")
	}
}

func TestMediaResponsesAndStrataPayloads(t *testing.T) {
	var q Request
	if err := json.Unmarshal([]byte(mediaInput(textPart, imagePart)), &q); err != nil || !q.validMedia() {
		t.Fatal(err)
	}
	p := &Responses{}
	result := string(p.body(q))
	if !strings.Contains(result, `"type":"input_text"`) || !strings.Contains(result, `"type":"input_image"`) ||
		!strings.Contains(result, `"image_url":"`+pngURL+`"`) || strings.Contains(result, `"url":`) {
		t.Fatal("wrong Responses image shape")
	}
	count := string(p.Chat.countBody(q))
	if !strings.Contains(count, `"type":"image"`) || !strings.Contains(count, `"media_type":"image/png"`) ||
		!strings.Contains(count, `"type":"base64"`) || !strings.Contains(count, `"data":"iVBOR`) || strings.Contains(count, "image_url") {
		t.Fatal("wrong Strata Messages image block")
	}
	for _, part := range []string{audioPart, videoPart} {
		if err := json.Unmarshal([]byte(mediaInput(part)), &q); err != nil || !q.validMedia() || p.body(q) != nil || p.Chat.countBody(q) != nil {
			t.Fatal("unsupported content in a restricted adapter", err)
		}
	}
}

func TestMediaRouteRequiresWholeRequest(t *testing.T) {
	cfg := testCfg(t)
	aliases := []string{"local", "embed", "rank", "vision", "av", "all"}
	cfg.Roles["code"], cfg.Projects["private"] = aliases, aliases
	all := []string{"text", "image", "audio", "video"}
	cfg.Models["embed"] = Model{Protocol: "miao_embeddings", Modalities: all, Dimensions: 1024}
	cfg.Models["rank"] = Model{Protocol: "rerank", Modalities: all}
	cfg.Models["vision"] = Model{Protocol: "openai_responses", Modalities: []string{"text", "image"}}
	cfg.Models["av"] = Model{Protocol: "openai_chat", Modalities: []string{"text", "audio", "video"}}
	cfg.Models["all"] = Model{Protocol: "openai_chat", Modalities: all}
	var q Request
	if err := json.Unmarshal([]byte(mediaInput(imagePart)), &q); err != nil {
		t.Fatal(err)
	}
	if got := cfg.candidates(q); !slices.Equal(got, []string{"vision", "all"}) {
		t.Fatal("image candidates", got)
	}
	var mixed Request
	if err := json.Unmarshal([]byte(mediaInput(textPart, audioPart, videoPart)), &mixed); err != nil {
		t.Fatal(err)
	}
	q.Messages = append(q.Messages, mixed.Messages...)
	for op, want := range map[string]string{"": "all", "generation": "all", "embedding": "embed", "rerank": "rank"} {
		q.operation = op
		if got := cfg.candidates(q); !slices.Equal(got, []string{want}) {
			t.Fatal("wrong route", op, got)
		}
	}
	q.operation = "embedding"
	q.retrievalDimensions = 1536
	if len(cfg.candidates(q)) != 0 {
		t.Fatal("embedding dimension mismatch")
	}
	q.operation = "generation"
	q.Selector = "model:vision"
	if len(cfg.candidates(q)) != 0 {
		t.Fatal("explicit alias bypassed modality check")
	}
}

func TestMediaProtocolConfigAndCredentials(t *testing.T) {
	cfg := testCfg(t)
	t.Setenv("MEDIA_MODEL", "fixture")
	t.Setenv("MIAO_OPENAI_KEY", "fixture-openai")
	t.Setenv("MIAO_STRATA_KEY", "fixture-strata")
	t.Setenv("MIAO_KIMI_KEY", "fixture-kimi")
	check := func(m Model, url string, want bool) {
		t.Helper()
		t.Setenv("MEDIA_URL", url)
		m.URL, m.Name = "MEDIA_URL", "MEDIA_MODEL"
		cfg.Models["local"] = m
		if err := cfg.validate(); (err == nil) != want {
			t.Fatalf("%s %v should validate=%v, err=%v", m.Protocol, m.Modalities, want, err)
		}
	}
	const loop = "http://127.0.0.1:8080/v1/test"
	const remote = "https://example.invalid/v1/test"
	const official = "https://api.openai.com/v1/embeddings"
	for _, m := range []Model{
		{Protocol: "openai_chat", Modalities: []string{"image", "image"}},
		{Protocol: "openai_chat", Modalities: []string{"speech"}},
		{Protocol: "openai_chat", TokenCounter: "strata", Modalities: []string{"video"}},
		{Protocol: "openai_responses", Modalities: []string{"audio"}},
		{Protocol: "mock", Modalities: []string{"image"}},
		{Protocol: "openai_embeddings", Modalities: []string{"image"}},
		{Protocol: "openai_embeddings", Dimensions: 16385},
		{Protocol: "openai_embeddings", EmbeddingSpace: "bad label"},
		{Protocol: "openai_embeddings", EmbeddingSpace: ".hidden"},
		{Protocol: "openai_embeddings", ModelVersion: "_version"},
		{Protocol: "miao_embeddings", Tools: true},
		{Protocol: "rerank", Tools: true},
		{Protocol: "rerank", ModelVersion: "v2"},
		{Protocol: "rerank", TokenCounter: "strata"},
	} {
		check(m, loop, false)
	}
	check(Model{Protocol: "openai_chat", Modalities: []string{"text", "image"}, TokenCounter: "strata"}, loop, true)
	check(Model{Protocol: "openai_chat", Modalities: []string{"video"}, Key: "MIAO_OPENAI_KEY"}, "https://api.openai.com/v1/chat/completions", false)
	check(Model{Protocol: "miao_embeddings", Modalities: []string{"audio"}}, remote, false)
	check(Model{Protocol: "rerank", Modalities: []string{"image"}}, remote, false)
	check(Model{Protocol: "rerank"}, remote, true)
	check(Model{Protocol: "rerank", Key: "MIAO_OPENAI_KEY"}, official, false)
	check(Model{Protocol: "miao_embeddings", Key: "MIAO_KIMI_KEY"}, loop, false)
	embedding := Model{Protocol: "openai_embeddings", Key: "MIAO_OPENAI_KEY", Dimensions: 1024, EmbeddingSpace: "v1", ModelVersion: "test:1.2"}
	check(embedding, remote, false)
	check(embedding, official, true)
	cfg.Budgets = map[string]int64{"private": 1}
	check(embedding, official, false)
	embedding.Price = &Price{Input: 10}
	embedding.TokenCounter, embedding.Window = "byte_estimate", 8192
	check(embedding, official, true)
}
