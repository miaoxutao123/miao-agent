package service

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"net/http"
	"slices"
	"strings"
	"time"
)

const maxRetrievalBatch = 128

// Construct only the fields accepted by the upstream protocol. Client IDs,
// selectors, project details and arbitrary upstream options stay out of it.
type retrievalPayload struct {
	Model      string `json:"model,omitempty"`
	Input      []any  `json:"input,omitempty"`
	Dimensions int    `json:"dimensions,omitempty"`
	Query      any    `json:"query,omitempty"`
	Documents  []any  `json:"documents,omitempty"`
	TopN       int    `json:"top_n,omitempty"`
}

type retrievalRequest struct {
	ID         string          `json:"request_id"`
	Project    string          `json:"project_id"`
	Selector   string          `json:"role_or_model"`
	Input      json.RawMessage `json:"input"`
	Dimensions json.RawMessage `json:"dimensions"`
	Query      json.RawMessage `json:"query"`
	Documents  json.RawMessage `json:"documents"`
	TopN       json.RawMessage `json:"top_n"`
}

// The outer array is a batch. Each sample is either a string or a complete
// list of parts that together describe one item. Stop at the limit even when
// an otherwise small JSON body contains millions of empty elements.
func decodeArray[T any](raw []byte, limit int) ([]T, bool) {
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.DisallowUnknownFields()
	if tok, err := dec.Token(); err != nil || tok != json.Delim('[') {
		return nil, false
	}
	var result []T
	for dec.More() {
		var v T
		if len(result) >= limit || dec.Decode(&v) != nil {
			return nil, false
		}
		result = append(result, v)
	}
	tok, err := dec.Token()
	return result, err == nil && tok == json.Delim(']') && len(result) > 0
}

func (in retrievalRequest) prepare(op string) (Request, retrievalPayload, bool) {
	q := Request{ID: in.ID, Project: in.Project, Selector: in.Selector, operation: op}
	var p retrievalPayload
	var batch []json.RawMessage
	var ok bool
	if op == "embedding" {
		if len(in.Input) == 0 || in.Query != nil || in.Documents != nil || in.TopN != nil {
			return q, p, false
		}
		if in.Dimensions != nil {
			if json.Unmarshal(in.Dimensions, &p.Dimensions) != nil || p.Dimensions < 1 || p.Dimensions > 16384 {
				return q, p, false
			}
			q.retrievalDimensions = p.Dimensions
		}
		if in.Input[0] == '"' {
			batch = []json.RawMessage{in.Input}
		} else if batch, ok = decodeArray[json.RawMessage](in.Input, maxRetrievalBatch); !ok {
			return q, p, false
		}
	} else {
		if len(in.Query) == 0 || in.Input != nil || in.Dimensions != nil {
			return q, p, false
		}
		if batch, ok = decodeArray[json.RawMessage](in.Documents, maxRetrievalBatch); !ok {
			return q, p, false
		}
		if in.TopN == nil {
			p.TopN = len(batch)
		} else if json.Unmarshal(in.TopN, &p.TopN) != nil || p.TopN < 1 || p.TopN > len(batch) {
			return q, p, false
		}
		batch = append([]json.RawMessage{in.Query}, batch...)
	}
	for _, raw := range batch {
		m := Message{Role: "user"}
		if raw[0] == '"' {
			if json.Unmarshal(raw, &m.Content) != nil || strings.TrimSpace(m.Content) == "" {
				return q, p, false
			}
		} else if m.Parts, ok = decodeArray[ContentPart](raw, maxContentParts); !ok {
			return q, p, false
		}
		q.Messages = append(q.Messages, m)
	}
	if !q.validMedia() {
		return q, p, false
	}
	// Flatten a text-only part list so text embedding endpoints always
	// receive strings. Preserve the complete ordered list for mixed items.
	items := make([]any, len(q.Messages))
	for i, m := range q.Messages {
		if m.Parts == nil {
			items[i] = m.Content
			continue
		}
		var text strings.Builder
		for _, part := range m.Parts {
			if part.Type != "text" {
				items[i] = m.Parts
				break
			}
			text.WriteString(part.Text)
		}
		if items[i] == nil {
			if strings.TrimSpace(text.String()) == "" {
				return q, p, false
			}
			items[i] = text.String()
			if q.Selector == "model:"+geminiAlias {
				// Native parts keep separate text spans distinct.
				items[i] = m.Parts
			}
		}
	}
	if op == "embedding" {
		p.Input = items
	} else {
		p.Query, p.Documents = items[0], items[1:]
	}
	return q, p, true
}

func (s *Server) retrieval(w http.ResponseWriter, r *http.Request, client, project string) {
	var in retrievalRequest
	d := json.NewDecoder(http.MaxBytesReader(w, r.Body, maxInferenceBytes))
	d.DisallowUnknownFields()
	if d.Decode(&in) != nil || d.Decode(&struct{}{}) != io.EOF || !safeID.MatchString(in.ID) {
		fail(w, 400, "bad_request")
		return
	}
	if in.Project != project {
		fail(w, 403, "project_denied")
		return
	}
	op := "embedding"
	if r.URL.Path == "/v1/rerank" {
		op = "rerank"
	}
	q, p, ok := in.prepare(op)
	if !ok {
		fail(w, 400, "bad_request")
		return
	}
	q.client = client
	q.localOnly = slices.Contains(r.Header.Values("X-Miao-Local-Only"), "1")
	q.allowCloud = (q.Selector == "model:"+geminiAlias || q.Selector == "model:"+googleEmbeddingAlias) && slices.Equal(r.Header.Values("X-Miao-Allow-Cloud"), []string{"1"})
	k := key{client, project, q.ID}
	// This digest includes the operation, all input bytes after validation,
	// and retrieval options. The ledger key already binds client/project/ID.
	canonical, _ := json.Marshal(p)
	hash := sha256.New()
	fmt.Fprintf(hash, "%s\x00%t\x00%s\x00", op, q.localOnly, q.Selector)
	hash.Write(canonical)
	if q.allowCloud {
		hash.Write([]byte{0, 1})
	}
	fp := fmt.Sprintf("%x", hash.Sum(nil))
	estimate := int64(len(canonical)) + 64 + int64(q.imageEstimate)
	var nativeBody []byte
	if q.allowCloud && !q.localOnly && op == "embedding" {
		// Native batches repeat the model and content envelope for every
		// sample. Quote the actual wire body, including that overhead.
		nativeBody = geminiBody(q.Messages)
		estimate = int64(len(nativeBody)) + 64 + int64(q.imageEstimate)
	}
	if op == "rerank" {
		// A cross encoder can evaluate the query once per document.
		query, _ := json.Marshal(p.Query)
		one := Request{Messages: q.Messages[:1]}
		if q.imageEstimate > 0 && len(p.Documents) > 1 && !one.validMedia() {
			fail(w, 400, "bad_request")
			return
		}
		estimate += int64(len(query)+one.imageEstimate) * int64(len(p.Documents)-1)
	}
	if estimate > math.MaxInt32 {
		fail(w, 422, "input_too_large")
		return
	}
	q.retrievalBytes = int(estimate)

	ctx, cancel := context.WithTimeout(r.Context(), time.Duration(s.cfg.Deadline)*time.Second)
	defer cancel()
	alias := s.admit(w, r, ctx, cancel, q, k, fp)
	if alias == "" {
		return
	}
	defer s.release(k, alias)
	provider := s.providers[alias].(Chat)
	native := s.cfg.Models[alias].Protocol == "gemini_embeddings"
	p.Model = provider.model
	body := nativeBody
	if !native {
		body, _ = json.Marshal(p)
	}
	var result retrievalResult
	_, err := provider.postWithAccept(ctx, body, nil, func(reader io.Reader, _ Emit) (Answer, error) {
		if native {
			return Answer{}, result.readGemini(reader, len(p.Input))
		}
		return Answer{}, result.read(reader, p, s.cfg.Models[alias].Dimensions)
	}, "application/json")
	if !s.finishJSON(w, ctx, k, alias, err, result.Usage) {
		return
	}
	result.RequestID, result.Model = q.ID, alias
	if op == "embedding" {
		result.EmbeddingSpace, result.ModelVersion = s.embeddingIdentity(alias)
	}
	send(w, http.StatusOK, result)
}

func (s *Server) finishJSON(w http.ResponseWriter, ctx context.Context, k key, alias string, err error, usage json.RawMessage) bool {
	state := "completed"
	status := http.StatusBadGateway
	switch {
	case errors.Is(err, errRejected):
		state = "rejected"
	case ctx.Err() == context.Canceled:
		state = "cancel_requested"
	case ctx.Err() == context.DeadlineExceeded:
		state, status = "unknown", http.StatusGatewayTimeout
	case errors.Is(err, errIncomplete):
		state = "interrupted"
	case err != nil:
		state = "unknown"
	}
	if s.finish(k, alias, state, usage) != nil {
		fail(w, 503, "ledger_unavailable")
		return false
	}
	if state != "completed" {
		fail(w, status, state)
		return false
	}
	return true
}
