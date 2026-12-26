package service

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"image"
	"io"
	"net/http"
	"slices"
	"strings"
	"time"
	"unicode/utf8"
)

const imageEndpoint = "https://api.pie-xian.com/v1/images/generations"

var imageModels = map[string]string{"gpt-image-2.6": "MIAO_IMAGE_MODEL_26", "gpt-image-2.5": "MIAO_IMAGE_MODEL_25", "grok-imagine-image-lite": "MIAO_IMAGE_MODEL_LITE"}

type imageResult struct {
	RequestID string          `json:"request_id"`
	Model     string          `json:"model"`
	MIME      string          `json:"mime"`
	Base64    string          `json:"b64_json"`
	Digest    string          `json:"sha256"`
	Usage     json.RawMessage `json:"usage"`
}

// One inline raster only. Do not fetch upstream URLs, forward revised prompts
// or persist the result in the ledger. AgentFlow owns the asset after delivery.
func (out *imageResult) read(reader io.Reader) error {
	var reply struct {
		Data []struct {
			B64 string `json:"b64_json"`
		} `json:"data"`
		Usage json.RawMessage `json:"usage"`
		Error json.RawMessage `json:"error"`
	}
	raw, err := io.ReadAll(io.LimitReader(reader, maxInferenceBytes+1))
	if err != nil || len(raw) > maxInferenceBytes || json.Unmarshal(raw, &reply) != nil ||
		reply.Error != nil && string(reply.Error) != "null" || len(reply.Data) != 1 {
		return errIncomplete
	}
	out.Usage = generationUsage(reply.Usage)
	data, err := base64.StdEncoding.Strict().DecodeString(reply.Data[0].B64)
	if err != nil || len(data) == 0 || len(data) > maxMediaBytes {
		return errIncomplete
	}
	cfg, format, err := image.DecodeConfig(bytes.NewReader(data))
	if err != nil || (format != "png" && format != "jpeg") || cfg.Width < 1 || cfg.Height < 1 ||
		cfg.Width > 4096 || cfg.Height > 4096 {
		return errIncomplete
	}
	if _, _, err = image.Decode(bytes.NewReader(data)); err != nil {
		return errIncomplete
	}
	out.MIME = "image/" + format
	out.Base64 = base64.StdEncoding.EncodeToString(data)
	out.Digest = fmt.Sprintf("%x", sha256.Sum256(data))
	return nil
}

func (s *Server) generateImage(w http.ResponseWriter, r *http.Request, client, project string) {
	var in struct {
		ID       string `json:"request_id"`
		Project  string `json:"project_id"`
		Selector string `json:"role_or_model"`
		Prompt   string `json:"prompt"`
	}
	d := json.NewDecoder(http.MaxBytesReader(w, r.Body, 16<<10))
	d.DisallowUnknownFields()
	if d.Decode(&in) != nil || d.Decode(&struct{}{}) != io.EOF || !safeID.MatchString(in.ID) ||
		strings.TrimSpace(in.Prompt) == "" || utf8.RuneCountInString(in.Prompt) > 512 {
		fail(w, 400, "bad_request")
		return
	}
	if in.Project != project {
		fail(w, 403, "project_denied")
		return
	}
	q := Request{ID: in.ID, Project: project, Selector: in.Selector, client: client, operation: "image_generation",
		Messages:   []Message{{Role: "user", Content: in.Prompt}},
		allowCloud: slices.Equal(r.Header.Values("X-Miao-Allow-Cloud"), []string{"1"}),
		localOnly:  slices.Contains(r.Header.Values("X-Miao-Local-Only"), "1")}
	k := key{client, project, q.ID}
	ctx, cancel := context.WithTimeout(r.Context(), time.Duration(s.cfg.Deadline)*time.Second)
	defer cancel()
	fp := fmt.Sprintf("%x", sha256.Sum256([]byte("image_generation\x00"+digest(q))))
	alias := s.admit(w, r, ctx, cancel, q, k, fp)
	if alias == "" {
		return
	}
	defer s.release(k, alias)
	p := s.providers[alias].(Chat)
	body, _ := json.Marshal(map[string]any{"model": p.model, "prompt": in.Prompt, "n": 1, "size": "1024x1024", "response_format": "b64_json"})
	result := imageResult{RequestID: q.ID, Model: alias}
	_, err := p.postWithAccept(ctx, body, nil, func(reader io.Reader, _ Emit) (Answer, error) {
		return Answer{}, result.read(reader)
	}, "application/json")
	if s.finishJSON(w, ctx, k, alias, err, result.Usage) {
		send(w, http.StatusOK, result)
	}
}
