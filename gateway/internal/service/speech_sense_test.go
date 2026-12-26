package service

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestSenseVoicePinnedEndpoint(t *testing.T) {
	t.Setenv("MIAO_SENSEVOICE_TOKEN", strings.Repeat("t", 27))
	for _, raw := range []string{"http://localhost:9191", "https://example.invalid", "http://127.0.0.1:8080/abc", "http://127.0.0.1:8080?forward", "http://127.0.0.1:0"} {
		t.Setenv("MIAO_SENSEVOICE_URL", raw)
		if senseConfigured() {
			t.Fatal(raw)
		}
	}
	t.Setenv("MIAO_SENSEVOICE_URL", "http://127.0.0.1:8110")
	if !senseConfigured() {
		t.Fatal("valid endpoint refused")
	}
	t.Setenv("MIAO_SENSEVOICE_TOKEN", "")
	if senseConfigured() {
		t.Fatal("missing authentication")
	}
}

func TestSenseVoiceRecognition(t *testing.T) {
	calls := 0
	token := strings.Repeat("x", 32)
	t.Setenv("MIAO_SENSEVOICE_TOKEN", token)
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls++
		if r.URL.Path != "/v1/audio/transcriptions" || r.Header.Get("Authorization") != "Bearer "+token {
			t.Errorf("unexpected route or credentials")
		}
		var body map[string]string
		if json.NewDecoder(r.Body).Decode(&body) != nil || len(body) != 2 || body["language"] != "zh-CN" || body["wav"] == "" {
			t.Error("client metadata leaked")
		}
		if calls == 1 {
			fmt.Fprint(w, `{"text":"广场","duration_ms":2340,"extra":"not_for_client"}`)
		} else {
			http.Redirect(w, r, "/redirect", 307)
		}
	}))
	defer backend.Close()
	t.Setenv("MIAO_SENSEVOICE_URL", backend.URL)
	s := &Server{cfg: Config{SenseVoice: true}}
	b := base64.StdEncoding.EncodeToString([]byte("RIFF0000WAVE" + strings.Repeat("0", 90)))
	handle := func(name, guard string) *httptest.ResponseRecorder {
		body, _ := json.Marshal(speechRequest{Project: "p", ID: "v_1", Wave: b, Language: "zh-CN", Model: name})
		req := httptest.NewRequest(http.MethodPost, "/v1/audio/transcriptions", strings.NewReader(string(body)))
		req.Header.Set("X-Miao-Local-Only", guard)
		w := httptest.NewRecorder()
		s.speech(w, req, "p")
		return w
	}
	if handle("unknown", "1").Code != 400 || handle(senseModel, "").Code != 403 || calls != 0 {
		t.Fatal("unexpected admission")
	}
	got := handle(senseModel, "1")
	if got.Code != 200 || strings.Contains(got.Body.String(), "not_for_client") || !strings.Contains(got.Body.String(), `"confidence":null`) ||
		!strings.Contains(got.Body.String(), "广场") || !strings.Contains(got.Body.String(), senseModel) {
		t.Fatal(got.Body)
	}
	if handle("", "1").Code != 502 || calls != 2 {
		t.Fatal("redirect followed or implicit retry")
	}
}

func TestSenseVoiceCancellation(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	received := make(chan struct{})
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var args map[string]any
		_ = json.NewDecoder(r.Body).Decode(&args)
		close(received)
		select {
		case <-r.Context().Done():
		case <-time.After(3 * time.Second):
			t.Error("upstream not cancelled")
		}
	}))
	defer backend.Close()
	t.Setenv("MIAO_SENSEVOICE_URL", backend.URL)
	t.Setenv("MIAO_SENSEVOICE_TOKEN", strings.Repeat("Y", 32))
	go func() { <-received; cancel() }()
	w := httptest.NewRecorder()
	senseTranscribe(w, ctx, speechRequest{})
	if w.Code == 200 {
		t.Fatal("interrupted request delivered")
	}
}
