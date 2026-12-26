package service

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net/http"
	"os"
	"strconv"
	"strings"
	"time"
)

const (
	senseModel     = "sensevoice-small"
	dictationModel = "windows-dictation"
)

func senseConfigured() bool {
	base := os.Getenv("MIAO_SENSEVOICE_URL")
	port, err := strconv.Atoi(strings.TrimPrefix(base, "http://127.0.0.1:"))
	return err == nil && port > 0 && port <= 65535 && base == "http://127.0.0.1:"+strconv.Itoa(port) &&
		len(os.Getenv("MIAO_SENSEVOICE_TOKEN")) >= 24
}

// An independently launched offline recognizer. No proxy, redirect, retries or text fallback.
var senseClient = http.Client{
	Transport:     &http.Transport{},
	Timeout:       35 * time.Second,
	CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
}

func senseTranscribe(w http.ResponseWriter, ctx context.Context, q speechRequest) {
	start := time.Now()
	data, _ := json.Marshal(map[string]string{"wav": q.Wave, "language": q.Language})
	req, err := http.NewRequestWithContext(ctx, "POST", os.Getenv("MIAO_SENSEVOICE_URL")+"/v1/audio/transcriptions", bytes.NewReader(data))
	if err != nil {
		fail(w, 502, "sensevoice_unavailable")
		return
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Authorization", "Bearer "+os.Getenv("MIAO_SENSEVOICE_TOKEN"))
	res, err := senseClient.Do(req)
	if err != nil {
		fail(w, 502, "sensevoice_unavailable")
		return
	}
	defer res.Body.Close()
	if res.StatusCode != 200 {
		fail(w, 502, "sensevoice_unavailable")
		return
	}
	var result struct {
		Text     *string `json:"text"`
		Duration int     `json:"duration_ms"`
	}
	body, err := io.ReadAll(io.LimitReader(res.Body, 65537))
	if err != nil || len(body) > 65536 || json.Unmarshal(body, &result) != nil || result.Text == nil || result.Duration < 1 || result.Duration > 30000 {
		fail(w, 502, "invalid_speech_reply")
		return
	}
	segments := []map[string]any{}
	if text := strings.TrimSpace(*result.Text); text != "" {
		segments = append(segments, map[string]any{"text": text, "duration_ms": result.Duration, "confidence": nil})
	}
	send(w, 200, map[string]any{"model": senseModel, "request_id": q.ID, "elapsed_ms": time.Since(start).Milliseconds(), "segments": segments})
}
