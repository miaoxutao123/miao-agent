package service

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"io"
	"mime"
	"net/http"
	"os"
	"strings"
	"time"
)

const (
	gemSpeechASR  = "gemini-3.5-transcribe"
	gemSpeechTTS  = "gemini-3.8-flash-tts"
	gemSpeechBase = "https://generativelanguage.googleapis.com/v1beta/models/"
)

// The official speech path is separate from chat and the pie-xian relay.
// Cancel via request context, never retry POST or forward the key on redirects.
var gemSpeechClient = http.Client{
	Transport:     &http.Transport{ForceAttemptHTTP2: true},
	Timeout:       90 * time.Second,
	CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
}

func gemSpeechBody(q speechRequest) []byte {
	var part, gen map[string]any
	if q.Model == gemSpeechTTS {
		voice := q.Voice
		if voice == "" {
			voice = "Kore"
		}
		part = map[string]any{"text": q.Text}
		gen = map[string]any{"responseModalities": []string{"AUDIO"},
			"speechConfig": map[string]any{"voiceConfig": map[string]any{"prebuiltVoiceConfig": map[string]string{"voiceName": voice}}}}
	} else {
		part = map[string]any{"inlineData": map[string]string{"mimeType": "audio/wav", "data": q.Wave}}
		gen = map[string]any{"audioTranscriptionConfig": map[string]any{"languageCodes": []string{q.Language}, "mode": "VERBATIM"}}
	}
	body, _ := json.Marshal(map[string]any{"contents": []any{map[string]any{"role": "user", "parts": []any{part}}}, "generationConfig": gen})
	return body
}

// Only canonical PCM from AgentFlow is accepted for cloud upload. Container
// tags, filenames and unaccounted chunks do not travel to the provider.
func gemWaveDuration(raw []byte) int {
	le := binary.LittleEndian
	if len(raw) <= 44 || string(raw[:4]) != "RIFF" || int(le.Uint32(raw[4:])) != len(raw)-8 ||
		string(raw[8:16]) != "WAVEfmt " || le.Uint32(raw[16:]) != 16 || le.Uint16(raw[20:]) != 1 ||
		le.Uint16(raw[34:]) != 16 || string(raw[36:40]) != "data" || int(le.Uint32(raw[40:])) != len(raw)-44 {
		return 0
	}
	channels := int(le.Uint16(raw[22:]))
	rate := int(le.Uint32(raw[24:]))
	if (channels != 1 && channels != 2) || rate < 8000 || rate > 48000 || (len(raw)-44)%(channels*2) != 0 ||
		int(le.Uint32(raw[28:])) != rate*channels*2 || int(le.Uint16(raw[32:])) != channels*2 {
		return 0
	}
	return ((len(raw)-44)*1000 + rate*channels - 1) / (rate * channels * 2)
}

type gemVoicePart struct {
	Text    string `json:"text"`
	Thought bool   `json:"thought"`
	Inline  *struct {
		MIME string `json:"mimeType"`
		Data string `json:"data"`
	} `json:"inlineData"`
}

func gemSpeechResult(raw []byte, model string, duration int) map[string]any {
	var res struct {
		Candidates []struct {
			Finish  string `json:"finishReason"`
			Content struct {
				Parts []gemVoicePart `json:"parts"`
			} `json:"content"`
		} `json:"candidates"`
	}
	if json.Unmarshal(raw, &res) != nil || len(res.Candidates) != 1 || res.Candidates[0].Finish != "STOP" {
		return nil
	}
	var text strings.Builder
	wav := ""
	for _, p := range res.Candidates[0].Content.Parts {
		if p.Thought {
			continue
		}
		if model == gemSpeechASR {
			text.WriteString(p.Text)
			continue
		}
		if p.Inline == nil {
			continue
		}
		kind, _, err := mime.ParseMediaType(p.Inline.MIME)
		data, decodeErr := base64.StdEncoding.DecodeString(p.Inline.Data)
		if err != nil || decodeErr != nil || wav != "" || kind != "audio/wav" || len(data) > 8<<20 ||
			len(data) < 44 || string(data[:4]) != "RIFF" || string(data[8:12]) != "WAVE" {
			return nil
		}
		wav = base64.StdEncoding.EncodeToString(data)
	}
	if model == gemSpeechTTS && wav != "" {
		return map[string]any{"wav": wav}
	}
	if model == gemSpeechASR && text.Len() <= 65536 && strings.TrimSpace(text.String()) != "" {
		return map[string]any{"segments": []any{map[string]any{"text": strings.TrimSpace(text.String()), "duration_ms": duration, "confidence": nil}}}
	}
	return nil
}

func geminiSpeech(w http.ResponseWriter, ctx context.Context, q speechRequest) {
	start := time.Now()
	duration := 0
	if q.Model == gemSpeechASR {
		wave, err := base64.StdEncoding.DecodeString(q.Wave)
		duration = gemWaveDuration(wave)
		if err != nil || duration < 1 || duration > 30000 {
			fail(w, 400, "invalid_speech")
			return
		}
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, gemSpeechBase+q.Model+":generateContent", bytes.NewReader(gemSpeechBody(q)))
	if err != nil {
		fail(w, 400, "invalid_speech")
		return
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("x-goog-api-key", strings.TrimSpace(os.Getenv("MIAO_GEMINI_KEY")))
	res, err := gemSpeechClient.Do(req)
	if err != nil {
		fail(w, 502, "gemini_speech_unknown")
		return
	}
	defer res.Body.Close()
	if res.StatusCode != 200 {
		send(w, 502, map[string]any{"error": "gemini_speech_unavailable", "upstream_status": res.StatusCode})
		return
	}
	body, err := io.ReadAll(io.LimitReader(res.Body, 12<<20+1))
	if err != nil || len(body) > 12<<20 {
		fail(w, 502, "invalid_speech_reply")
		return
	}
	result := gemSpeechResult(body, q.Model, duration)
	if result == nil {
		fail(w, 502, "invalid_speech_reply")
		return
	}
	result["request_id"] = q.ID
	result["model"] = q.Model
	result["elapsed_ms"] = time.Since(start).Milliseconds()
	send(w, 200, result)
}
