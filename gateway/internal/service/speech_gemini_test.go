package service

import (
	"bytes"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

type gemVoiceTransport func(*http.Request) (*http.Response, error)

func (f gemVoiceTransport) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

func silenceWave(seconds int) []byte {
	raw := make([]byte, 44+32000*seconds)
	copy(raw, "RIFF")
	copy(raw[8:], "WAVEfmt ")
	copy(raw[36:], "data")
	for off, value := range map[int]int{4: len(raw) - 8, 16: 16, 20: 65537, 24: 16000, 28: 32000, 32: 16<<16 | 2, 40: len(raw) - 44} {
		binary.LittleEndian.PutUint32(raw[off:], uint32(value))
	}
	return raw
}

func TestGemSpeechWaveLimit(t *testing.T) {
	for _, seconds := range []int{1, 5, 30, 31} {
		raw := silenceWave(seconds)
		if gemWaveDuration(raw) != 1000*seconds {
			t.Fatal("wrong duration")
		}
		if gemWaveDuration(append(raw, 1)) != 0 {
			t.Fatal("trailing data accepted")
		}
		raw[24] = 0
		if gemWaveDuration(raw) != 0 {
			t.Fatal("inconsistent header")
		}
	}
}

func TestGemSpeechPermissionsAndRoute(t *testing.T) {
	t.Setenv("MIAO_GEMINI_KEY", "synthetic-token")
	calls := 0
	mode := "ok"
	original := gemSpeechClient.Transport
	t.Cleanup(func() { gemSpeechClient.Transport = original })
	wav := base64.StdEncoding.EncodeToString(silenceWave(1))
	gemSpeechClient.Transport = gemVoiceTransport(func(req *http.Request) (*http.Response, error) {
		calls++
		if req.Header.Get("x-goog-api-key") != "synthetic-token" || req.Header.Get("Authorization") != "" ||
			req.Method != "POST" || req.URL.Host != "generativelanguage.googleapis.com" || req.URL.Scheme != "https" || req.URL.RawQuery != "" {
			t.Fatal("unexpected host, auth or request")
		}
		body, err := io.ReadAll(req.Body)
		if err != nil || bytes.Contains(body, []byte("project_id")) || bytes.Contains(body, []byte("request_id")) || bytes.Contains(body, []byte("synthetic-token")) {
			t.Fatal("unexpected upstream fields")
		}
		form := map[string]any{}
		if err = json.Unmarshal(body, &form); err != nil {
			t.Fatal(err)
		}
		parts := form["contents"].([]any)[0].(map[string]any)["parts"].([]any)
		if len(parts) != 1 {
			t.Fatal("one item required")
		}
		part := parts[0].(map[string]any)
		cfg := form["generationConfig"].(map[string]any)
		out := `{"text":"测试"}`
		switch req.URL.Path {
		case "/v1beta/models/gemini-3.8-flash-tts:generateContent":
			voice := cfg["speechConfig"].(map[string]any)["voiceConfig"].(map[string]any)["prebuiltVoiceConfig"].(map[string]any)["voiceName"]
			if part["text"] != "测试" || voice != "Kore" || cfg["responseModalities"].([]any)[0] != "AUDIO" {
				t.Fatal("unexpected speech contract")
			}
			out = `{"inlineData":{"mimeType":"audio/wav","data":"` + wav + `"}}`
		case "/v1beta/models/gemini-3.5-transcribe:generateContent":
			if part["inlineData"].(map[string]any)["data"] != wav || cfg["audioTranscriptionConfig"].(map[string]any)["mode"] != "VERBATIM" {
				t.Fatal("unexpected recognition contract")
			}
		default:
			t.Fatal("wrong operation")
		}
		reply := &http.Response{StatusCode: 200, Body: io.NopCloser(strings.NewReader(`{"candidates":[{"finishReason":"STOP","content":{"parts":[` + out + `]}}],"private":"omit"}`))}
		if mode == "redirect" {
			reply.StatusCode = 307
			reply.Header = http.Header{"Location": []string{"https://example.invalid/never"}}
		}
		return reply, nil
	})
	s := &Server{cfg: Config{GeminiSpeech: true}}
	post := func(path string, q speechRequest, headers ...string) *httptest.ResponseRecorder {
		body, _ := json.Marshal(q)
		req := httptest.NewRequest(http.MethodPost, path, bytes.NewReader(body))
		for _, key := range headers {
			req.Header.Add(key, "1")
		}
		w := httptest.NewRecorder()
		s.speech(w, req, "demo")
		return w
	}
	speak := "/v1/audio/speech"
	transcribe := "/v1/audio/transcriptions"
	allow := "X-Miao-Allow-Cloud"
	tts := speechRequest{Project: "demo", Language: "zh-CN", ID: "tts", Model: gemSpeechTTS, Text: "测试"}
	asr := speechRequest{Project: "demo", Language: "zh-CN", ID: "asr", Model: gemSpeechASR, Wave: wav}
	bad := asr
	bad.Wave = base64.StdEncoding.EncodeToString(silenceWave(31))
	if post(speak, tts).Code != 403 || post(speak, tts, allow, allow).Code != 403 ||
		post(speak, tts, allow, "X-Miao-Local-Only").Code != 403 || post(speak, asr, allow).Code != 400 ||
		post(transcribe, bad, allow).Code != 400 {
		t.Fatal("missing permission or invalid operation")
	}
	s.cfg.GeminiSpeech = false
	if post(speak, tts, allow).Code != 403 {
		t.Fatal("disabled")
	}
	s.cfg.GeminiSpeech = true
	s.cfg.Budgets = map[string]int64{"demo": 1}
	if post(transcribe, asr, allow).Code != 403 || calls != 0 {
		t.Fatal("unpriced request on metered profile")
	}
	s.cfg.Budgets = nil
	if r := post(speak, tts, allow); r.Code != 200 || !strings.Contains(r.Body.String(), wav) || strings.Contains(r.Body.String(), "omit") {
		t.Fatal("bad TTS receipt")
	}
	if r := post(transcribe, asr, allow); r.Code != 200 || !strings.Contains(r.Body.String(), "测试") ||
		!strings.Contains(r.Body.String(), `"confidence":null`) || strings.Contains(r.Body.String(), wav) {
		t.Fatal("bad ASR receipt")
	}
	mode = "redirect"
	if post(speak, tts, allow).Code != 502 || calls != 3 {
		t.Fatal("followed a redirect or replayed")
	}
}

func TestGemSpeechEmptyOrTruncated(t *testing.T) {
	for _, body := range []string{
		`{"candidates":[{"finishReason":"STOP","content":{"parts":[{}]}}]}`,
		`{"candidates":[{"finishReason":"MAX_TOKENS","content":{"parts":[{"text":"partial"}]}}]}`,
		`{"candidates":[{"finishReason":"STOP","content":{"parts":[{"text":"private","thought":true}]}}]}`,
	} {
		if gemSpeechResult([]byte(body), gemSpeechASR, 500) != nil {
			t.Fatal("accepted incomplete transcript")
		}
	}
}
