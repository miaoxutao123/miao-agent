package service

import (
	"bytes"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"hash/crc32"
	"image"
	"image/jpeg"
	"io"
	"math"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
)

func TestMediaImageHeaders(t *testing.T) {
	raw, err := base64.StdEncoding.DecodeString(strings.TrimPrefix(pngURL, "data:image/png;base64,"))
	if err != nil {
		t.Fatal(err)
	}
	for _, test := range []struct {
		w, h uint32
		want int
	}{
		{0, 1, 0}, {1, 1, 256}, {224, 160, 256}, {513, 257, 33 * 17}, {1920, 1080, 120 * 68},
		{16384, 4096, 1024 * 256}, {16385, 1, 0}, {8193, 8192, 0}, {math.MaxUint32, 1, 0},
	} {
		binary.BigEndian.PutUint32(raw[16:], test.w)
		binary.BigEndian.PutUint32(raw[20:], test.h)
		binary.BigEndian.PutUint32(raw[29:], crc32.ChecksumIEEE(raw[12:29]))
		if got := imageTokenEstimate("image/png", raw); got != test.want {
			t.Errorf("%dx%d: got %d, want %d", test.w, test.h, got, test.want)
		}
	}
	var jpg bytes.Buffer
	if err := jpeg.Encode(&jpg, image.NewGray(image.Rect(0, 0, 512, 512)), nil); err != nil || imageTokenEstimate("image/jpeg", jpg.Bytes()) != 1024 {
		t.Fatal("JPEG dimensions", err)
	}
	if imageTokenEstimate("image/jpeg", raw) != 0 || imageTokenEstimate("image/png", raw[:8]) != 0 {
		t.Fatal("invalid image header")
	}
}

func TestMediaWebPHeaders(t *testing.T) {
	chunk := func(kind, data string) string {
		size := binary.LittleEndian.AppendUint32(nil, uint32(len(data)))
		if len(data)%2 == 1 {
			data += "\x00"
		}
		return kind + string(size) + data
	}
	canvas := chunk("VP8X", "\x00\x00\x00\x00\xff\x01\x00\xff\x01\x00")
	frame := chunk("VP8 ", "\x00\x00\x00\x9d\x01\x2a\x00\x02\x00\x02")
	small := chunk("VP8L", "\x2f\x00\x00\x00\x00")
	for _, test := range []struct {
		chunks string
		want   int
	}{
		{frame, 1024}, {canvas + frame, 1024}, {small, 256}, {canvas + small, 0}, {canvas, 0},
		{small + frame, 0}, {chunk("ANIM", "") + small, 0}, {frame + "short", 0}, {"VP8 \xff\xff\xff\xff", 0},
	} {
		data := []byte(chunk("RIFF", "WEBP"+test.chunks))
		if got := imageTokenEstimate("image/webp", data); got != test.want {
			t.Errorf("webp header %x: got %d, want %d", test.chunks, got, test.want)
		}
	}
}

func TestMediaStrataImageEstimateAndBudget(t *testing.T) {
	var estimate atomic.Int32
	estimate.Store(30)
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/v1/models":
			io.WriteString(w, `{"data":[{"id":"fixture","context_length":262144}]}`)
		case "/v1/messages/count_tokens":
			fmt.Fprintf(w, `{"input_tokens":%d}`, estimate.Load())
		default:
			t.Error("preflight-only test reached generation")
		}
	}))
	defer up.Close()
	cfg := testCfg(t)
	t.Setenv("IMAGE_COUNTER", up.URL+"/v1/chat/completions")
	t.Setenv("IMAGE_MODEL", "fixture")
	cfg.Models["local"] = Model{Protocol: "openai_chat", Name: "IMAGE_MODEL", URL: "IMAGE_COUNTER",
		TokenCounter: "strata", Modalities: []string{"text", "image"}, Price: &Price{Input: 1000000, Output: 1000000}}
	cfg.Budgets = map[string]int64{"private": 500}
	s, err := New(cfg, ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	body := mediaInput(textPart, imagePart, imagePart)
	var quote map[string]any
	if err := json.Unmarshal([]byte(measure(t, s, body, 200)), &quote); err != nil ||
		quote["count_method"] != "strata_image_estimate" || quote["estimated"] != true ||
		quote["strata_tokens"] != float64(30) || quote["image_token_estimate"] != float64(512) || quote["input_tokens"] != float64(542) {
		t.Fatal(quote, err)
	}
	if !strings.Contains(post(t, s, body, 429), "budget_exceeded") {
		t.Fatal("reservation omitted image estimate")
	}
	plain := measure(t, s, input, 200)
	if strings.Contains(plain, "estimated") || !strings.Contains(plain, `"count_method":"strata"`) || !strings.Contains(plain, `"input_tokens":30`) {
		t.Fatal(plain)
	}
	estimate.Store(math.MaxInt32)
	if !strings.Contains(measure(t, s, body, 502), "token_counter_unavailable") {
		t.Fatal("unrepresentable total did not fail closed")
	}
}

func TestMediaWindowBeforeAdmission(t *testing.T) {
	var calls atomic.Int32
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/v1/models":
			io.WriteString(w, `{"data":[{"id":"fixture","context_length":485}]}`)
		case "/v1/messages/count_tokens":
			io.WriteString(w, `{"input_tokens":30}`)
		case "/v1/chat/completions":
			calls.Add(1)
			chatResult(w, `{"prompt_tokens":30,"completion_tokens":1}`)
		}
	}))
	defer up.Close()
	t.Setenv("IMAGE_COUNTER", up.URL+"/v1/chat/completions")
	t.Setenv("IMAGE_MODEL", "fixture")
	for _, counter := range []string{"strata", "byte_estimate", ""} {
		cfg := testCfg(t)
		model := Model{Protocol: "openai_chat", Name: "IMAGE_MODEL", URL: "IMAGE_COUNTER",
			TokenCounter: counter, Modalities: []string{"text", "image"}}
		switch counter {
		case "byte_estimate":
			model.Window = 700 // fits serialized text+image only if the visual surcharge is omitted
		case "":
			model.Window = 455 // 256 visual tokens + 200 output cannot fit
		}
		cfg.Models["local"] = model
		s, err := New(cfg, ":memory:")
		if err != nil {
			t.Fatal(err)
		}
		body := mediaInput(textPart, imagePart)
		before := calls.Load()
		if counter != "strata" && !strings.Contains(post(t, s, body, 422), "input_too_large") {
			t.Fatal("direct submission bypassed static window", counter)
		}
		measure(t, s, body, 200)
		if !strings.Contains(post(t, s, body, 422), "input_too_large") || calls.Load() != before || totals(t, s).Models[0].Requests != 0 {
			t.Fatal("oversize submission dispatched or registered", counter)
		}
		if counter == "strata" {
			exact := strings.Replace(body, `"max_output_tokens":200`, `"max_output_tokens":199`, 1)
			measure(t, s, exact, 200)
			post(t, s, exact, 200)
		}
		// The old text-only client owns its own context folding.
		post(t, s, strings.NewReplacer("req1", "text_only", "200", "2048").Replace(input), 200)
		s.Close()
	}
}
