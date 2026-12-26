package service

import (
	"bytes"
	"context"
	_ "embed"
	"encoding/base64"
	"encoding/json"
	"io"
	"net/http"
	"slices"
	"strings"
	"time"
	"unicode/utf8"
)

//go:embed speech.ps1
var windowsVoice string

type speechRequest struct {
	Project  string `json:"project_id"`
	ID       string `json:"request_id"`
	Language string `json:"language"`
	Text     string `json:"text,omitempty"`
	Wave     string `json:"wav,omitempty"`
	Model    string `json:"model,omitempty"`
	Rate     int    `json:"rate,omitempty"`
	Voice    string `json:"voice,omitempty"`
}

func (q speechRequest) valid(read bool) bool {
	if !safeID.MatchString(q.ID) || (q.Language != "zh-CN" && q.Language != "en-US") {
		return false
	}
	if read {
		if q.Model == gemSpeechTTS {
			return q.Rate == 0 && q.Wave == "" && strings.TrimSpace(q.Text) != "" && utf8.RuneCountInString(q.Text) <= 320 &&
				slices.Contains([]string{"", "Kore", "Puck", "Aoede", "Orus"}, q.Voice)
		}
		return q.Voice == "" && q.Model == "" && q.Rate >= -3 && q.Rate <= 3 && q.Wave == "" && strings.TrimSpace(q.Text) != "" && utf8.RuneCountInString(q.Text) <= 320
	}
	if q.Voice != "" || q.Rate != 0 || (q.Model != "" && q.Model != senseModel && q.Model != dictationModel && q.Model != gemSpeechASR) {
		return false
	}
	b, err := base64.StdEncoding.DecodeString(q.Wave)
	return err == nil && q.Text == "" && len(b) > 44 && len(b) <= 4<<20 && string(b[:4]) == "RIFF" && string(b[8:12]) == "WAVE"
}

// Windows SAPI shares one device-independent, local worker slot.
var speechSlot = make(chan struct{}, 1)

func (s *Server) speech(w http.ResponseWriter, r *http.Request, project string) {
	read := r.URL.Path == "/v1/audio/speech"
	windows := s.cfg.WindowsSpeech && speechEnabled()
	var q speechRequest
	dec := json.NewDecoder(http.MaxBytesReader(w, r.Body, 6<<20))
	dec.DisallowUnknownFields()
	if dec.Decode(&q) != nil || dec.Decode(&struct{}{}) != io.EOF || !q.valid(read) {
		fail(w, 400, "invalid_speech")
		return
	}
	if q.Project != project {
		fail(w, 403, "project_denied")
		return
	}
	local, cloud := r.Header.Values("X-Miao-Local-Only"), r.Header.Values("X-Miao-Allow-Cloud")
	if q.Model == gemSpeechASR || q.Model == gemSpeechTTS {
		if !s.cfg.GeminiSpeech || s.cfg.Budgets[project] != 0 || len(local) != 0 || !slices.Equal(cloud, []string{"1"}) {
			fail(w, 403, "cloud_speech_denied")
			return
		}
		geminiSpeech(w, r.Context(), q)
		return
	}
	if len(cloud) != 0 || !slices.Equal(local, []string{"1"}) {
		fail(w, 403, "local_only_required")
		return
	}
	if !windows && (read || !s.cfg.SenseVoice) {
		fail(w, 404, "speech_disabled")
		return
	}
	start := time.Now()
	if !read && (q.Model == senseModel || q.Model == "" && s.cfg.SenseVoice) {
		if !s.cfg.SenseVoice {
			fail(w, 422, "unknown_speech_model")
			return
		}
		senseTranscribe(w, r.Context(), q)
		return
	}
	if !windows {
		fail(w, 422, "unknown_speech_model")
		return
	}
	select {
	case speechSlot <- struct{}{}:
		defer func() { <-speechSlot }()
	case <-r.Context().Done():
		return
	case <-time.After(2 * time.Second):
		fail(w, 429, "speech_busy")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 35*time.Second)
	defer cancel()
	body, _ := json.Marshal(map[string]any{"language": q.Language, "wav": q.Wave, "text": q.Text, "rate": q.Rate})
	out, err := speechRun(ctx, bytes.NewReader(body))
	var result map[string]any
	if err != nil || json.Unmarshal(out, &result) != nil || result == nil {
		fail(w, 502, "windows_speech_unavailable")
		return
	}
	result["model"] = dictationModel
	if read {
		result["model"] = "windows-speech"
	}
	result["elapsed_ms"] = time.Since(start).Milliseconds()
	result["request_id"] = q.ID
	send(w, 200, result)
}
