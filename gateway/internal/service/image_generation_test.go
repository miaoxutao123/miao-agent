package service

import (
	"bytes"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"image"
	"image/jpeg"
	"image/png"
	"io"
	"log"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

const imageAlias = "gpt-image-2.6"
const drawRequest = `{"request_id":"draw1","project_id":"private","role_or_model":"model:gpt-image-2.6","prompt":"lake"}`

func imageConfig(t *testing.T) Config {
	cfg := testCfg(t)
	t.Setenv(geminiKeyEnv, "fixture-image")
	t.Setenv("MIAO_IMAGE_URL", imageEndpoint)
	t.Setenv("MIAO_IMAGE_MODEL_26", imageAlias)
	price := int64(19)
	cfg.Projects["private"] = []string{imageAlias}
	cfg.Models[imageAlias] = Model{Protocol: "pie_images", URL: "MIAO_IMAGE_URL", Key: geminiKeyEnv, Name: "MIAO_IMAGE_MODEL_26", ImagePrice: &price}
	cfg.Budgets = map[string]int64{"private": 19}
	cfg.Roles["image"] = []string{imageAlias}
	return cfg
}

func drawPost(t *testing.T, s *Server, body string, headers http.Header, code int) string {
	t.Helper()
	r := httptest.NewRequest("POST", "/v1/images/generations", strings.NewReader(body))
	r.Header = headers.Clone()
	r.Header.Set("Authorization", "Bearer "+token)
	w := httptest.NewRecorder()
	s.ServeHTTP(w, r)
	if w.Code != code {
		t.Fatalf("image received %d expected %d", w.Code, code)
	}
	return w.Body.String()
}

func TestImageEndpointPermissions(t *testing.T) {
	cfg := imageConfig(t)
	for _, u := range []string{imageEndpoint + "?key=bad", strings.Replace(imageEndpoint, ".com/", ".com.example.invalid/", 1), geminiEndpoint} {
		t.Setenv("MIAO_IMAGE_URL", u)
		if cfg.validate() == nil {
			t.Fatal("accepted another endpoint")
		}
	}
	t.Setenv("MIAO_IMAGE_URL", imageEndpoint)
	t.Setenv("MIAO_IMAGE_MODEL_26", "another-image")
	if cfg.validate() == nil {
		t.Fatal("accepted another model")
	}
	t.Setenv("MIAO_IMAGE_MODEL_26", imageAlias)
	s := retrievalServer(t, cfg)
	s.providers[imageAlias].(Chat).client.Transport = geminiTransport(func(r *http.Request) *http.Response { t.Fatal("unexpected call"); return nil })
	for _, headers := range []http.Header{{}, {"X-Miao-Allow-Cloud": {"true"}}, {"X-Miao-Allow-Cloud": {"1", "1"}},
		{"X-Miao-Allow-Cloud": {"1"}, "X-Miao-Local-Only": {"1"}}} {
		drawPost(t, s, drawRequest, headers, 422)
	}
	h := http.Header{"X-Miao-Allow-Cloud": {"1"}}
	drawPost(t, s, strings.Replace(drawRequest, "model:"+imageAlias, "role:image", 1), h, 422)
	drawPost(t, s, strings.Replace(drawRequest, "private", "other", 1), h, 403)
	drawPost(t, s, strings.Replace(drawRequest, "lake", "  ", 1), h, 400)
	drawPost(t, s, strings.Replace(drawRequest, "lake", strings.Repeat("山", 513), 1), h, 400)
	drawPost(t, s, strings.Replace(drawRequest, `"lake"`, `"lake","n":2`, 1), h, 400)
	if u := totals(t, s); u.Models[0].Requests != 0 {
		t.Fatal("registered rejected input")
	}
}

func TestImageOneChargeAndReceipt(t *testing.T) {
	s := retrievalServer(t, imageConfig(t))
	var b bytes.Buffer
	if err := png.Encode(&b, image.NewRGBA(image.Rect(0, 0, 5, 5))); err != nil {
		t.Fatal(err)
	}
	data := base64.StdEncoding.EncodeToString(b.Bytes())
	n := 0
	s.providers[imageAlias].(Chat).client.Transport = geminiTransport(func(r *http.Request) *http.Response {
		n++
		if r.URL.String() != imageEndpoint || r.Header.Get("Authorization") != "Bearer fixture-image" ||
			r.Header.Get("X-Miao-Allow-Cloud") != "" {
			t.Fatal("wrong destination")
		}
		var payload map[string]any
		if json.NewDecoder(r.Body).Decode(&payload) != nil || len(payload) != 5 || payload["model"] != imageAlias || payload["size"] != "1024x1024" ||
			payload["response_format"] != "b64_json" || payload["n"] != float64(1) || payload["prompt"] != "lake" {
			t.Fatal("unexpected payload")
		}
		result := `{"data":[{"revised_prompt":"ignored","b64_json":"` + data + `"}],"usage":{"input_tokens":5,"output_tokens":17,"provider":"hidden"}}`
		return &http.Response{StatusCode: 200, Body: io.NopCloser(strings.NewReader(result))}
	})
	h := http.Header{"X-Miao-Allow-Cloud": {"1"}}
	wire := drawPost(t, s, drawRequest, h, 200)
	var result imageResult
	if json.Unmarshal([]byte(wire), &result) != nil || result.Digest != fmt.Sprintf("%x", sha256.Sum256(b.Bytes())) ||
		result.Base64 != data || result.MIME != "image/png" || strings.Contains(wire, "hidden") || strings.Contains(wire, "ignored") {
		t.Fatal("incorrect result")
	}
	if duplicate := drawPost(t, s, drawRequest, h, 409); !strings.Contains(duplicate, "completed") || strings.Contains(duplicate, data) || strings.Contains(duplicate, "lake") {
		t.Fatal("unsafe receipt")
	}
	if other := drawPost(t, s, strings.Replace(drawRequest, "lake", "sea", 1), h, 409); !strings.Contains(other, "request_conflict") {
		t.Fatal(other)
	}
	drawPost(t, s, strings.Replace(drawRequest, "draw1", "draw2", 1), h, 429)
	if u := totals(t, s); u.Spent != 19 || u.Reserved != 0 || u.Models[0].Output != 17 || n != 1 {
		t.Fatal(u, n)
	}
}

func TestImageResultRequiresOneValidRaster(t *testing.T) {
	var b bytes.Buffer
	if err := jpeg.Encode(&b, image.NewRGBA(image.Rect(0, 0, 20, 20)), nil); err != nil {
		t.Fatal(err)
	}
	wrap := func(data []byte) string {
		return `{"data":[{"b64_json":"` + base64.StdEncoding.EncodeToString(data) + `"}]}`
	}
	var v imageResult
	if v.read(strings.NewReader(wrap(b.Bytes()))) != nil || v.MIME != "image/jpeg" {
		t.Fatal("valid JPEG rejected")
	}
	for _, bad := range []string{wrap(b.Bytes()[:b.Len()-32]), wrap([]byte("<svg/>")), `{"data":[{"url":"https://example.org/"}]}`,
		`{"data":[{"b64_json":"wrong"}]}`, `{"data":[{},{}]}`, `{"error":{},"data":[]}`} {
		if new(imageResult).read(strings.NewReader(bad)) == nil {
			t.Fatal("malformed output accepted")
		}
	}
}

func TestImageCancelKeepsUnknownCharge(t *testing.T) {
	s := retrievalServer(t, imageConfig(t))
	started := make(chan struct{})
	s.providers[imageAlias].(Chat).client.Transport = geminiTransport(func(r *http.Request) *http.Response {
		close(started)
		<-r.Context().Done()
		return &http.Response{StatusCode: 500, Body: io.NopCloser(strings.NewReader(""))}
	})
	r := httptest.NewRequest("POST", "/v1/images/generations", strings.NewReader(drawRequest))
	r.Header.Set("Authorization", "Bearer "+token)
	r.Header.Set("X-Miao-Allow-Cloud", "1")
	w := httptest.NewRecorder()
	done := make(chan struct{})
	go func() { defer close(done); s.ServeHTTP(w, r) }()
	select {
	case <-started:
	case <-time.After(2 * time.Second):
		t.Fatal("no dispatch")
	}
	stop := retrievalPost(s, "/v1/requests/draw1/cancel", "")
	if stop.Code != 202 || !strings.Contains(stop.Body.String(), "true") {
		t.Fatal("cancel missed")
	}
	select {
	case <-done:
	case <-time.After(2 * time.Second):
		t.Fatal("cancel timed out")
	}
	if w.Code != 502 || !strings.Contains(w.Body.String(), "cancel_requested") {
		t.Fatal("incorrect state", w.Code)
	}
	if u := totals(t, s); u.Reserved != 19 || u.Spent != 0 {
		t.Fatal("uncertain charge was settled", u)
	}
}

type imageTransportFailure struct{}

func (imageTransportFailure) RoundTrip(*http.Request) (*http.Response, error) {
	return nil, fmt.Errorf("sensitive diagnostic")
}

func TestImageTransportLogRedaction(t *testing.T) {
	var logs bytes.Buffer
	previous := log.Writer()
	log.SetOutput(&logs)
	defer log.SetOutput(previous)
	cfg := imageConfig(t)
	cfg.Budgets = nil
	s := retrievalServer(t, cfg)
	p := s.providers[imageAlias].(Chat)
	p.client.Transport = geminiTransport(func(r *http.Request) *http.Response {
		return &http.Response{StatusCode: 504, Body: io.NopCloser(strings.NewReader("upstream body"))}
	})
	h := http.Header{"X-Miao-Allow-Cloud": {"1"}}
	drawPost(t, s, drawRequest, h, 502)
	p.client.Transport = imageTransportFailure{}
	drawPost(t, s, strings.Replace(drawRequest, "draw1", "draw2", 1), h, 502)
	if raw := logs.String(); !strings.Contains(raw, "upstream_unknown http_504") || !strings.Contains(raw, "upstream_unknown transport") ||
		strings.Contains(raw, imageEndpoint) || strings.Contains(raw, "fixture-image") || strings.Contains(raw, "sensitive diagnostic") ||
		strings.Contains(raw, "upstream body") {
		t.Fatal("provider diagnostic was unsafe or missing")
	}
}

func TestImageNoRedirectOrReplay(t *testing.T) {
	s := retrievalServer(t, imageConfig(t))
	n := 0
	s.providers[imageAlias].(Chat).client.Transport = geminiTransport(func(r *http.Request) *http.Response {
		n++
		return &http.Response{StatusCode: 307, Header: http.Header{"Location": {"https://example.org/img"}}, Body: io.NopCloser(strings.NewReader(""))}
	})
	h := http.Header{"X-Miao-Allow-Cloud": {"1"}}
	drawPost(t, s, drawRequest, h, 502)
	drawPost(t, s, drawRequest, h, 409)
	if u := totals(t, s); u.Reserved != 19 || n != 1 {
		t.Fatal("followed redirect or released pending charge")
	}
}
