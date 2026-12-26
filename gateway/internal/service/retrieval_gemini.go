package service

import (
	"encoding/json"
	"io"
	"os"
	"strings"
)

const (
	googleEmbeddingAlias = "embed-google"
	googleEmbeddingKey   = "MIAO_GEMINI_KEY"
	googleEmbeddingURL   = "https://generativelanguage.googleapis.com/v1beta/models/" + geminiModel + ":batchEmbedContents"
	geminiAlias          = "embed-gemini"
	geminiModel          = "gemini-embedding-2"
	geminiDimensions     = 3072
	geminiKeyEnv         = "MIAO_PIEXIAN_KEY"
	geminiEndpoint       = "https://api.pie-xian.com/v1beta/models/" + geminiModel + ":batchEmbedContents"
)

func (m Model) validPieBinding(alias string) bool {
	if alias == googleEmbeddingAlias || strings.EqualFold(m.Key, googleEmbeddingKey) ||
		strings.EqualFold(m.URL, googleEmbeddingKey) || strings.EqualFold(m.Name, googleEmbeddingKey) {
		return alias == googleEmbeddingAlias && m.Key == googleEmbeddingKey && m.Protocol == "gemini_embeddings" &&
			m.Name == "MIAO_GOOGLE_EMBED_MODEL" && m.URL == "MIAO_GOOGLE_EMBED_URL" &&
			os.Getenv(m.Name) == geminiModel && os.Getenv(m.URL) == googleEmbeddingURL &&
			m.Dimensions == geminiDimensions && m.EmbeddingSpace == geminiModel && m.ModelVersion != ""
	}
	if m.Protocol == "pie_images" {
		env, ok := imageModels[alias]
		return ok && m.Key == geminiKeyEnv && m.URL == "MIAO_IMAGE_URL" && os.Getenv(m.URL) == imageEndpoint &&
			m.Name == env && os.Getenv(m.Name) == alias && m.TokenCounter == "" && m.Window == 0
	}
	if m.Protocol != "gemini_embeddings" {
		return alias != geminiAlias && !strings.EqualFold(m.Key, geminiKeyEnv) &&
			!strings.EqualFold(m.Name, geminiKeyEnv) && !strings.EqualFold(m.URL, geminiKeyEnv)
	}
	return alias == geminiAlias && m.Key == geminiKeyEnv && m.Name == "MIAO_GEMINI_MODEL" &&
		m.URL == "MIAO_GEMINI_URL" && os.Getenv(m.URL) == geminiEndpoint &&
		os.Getenv(m.Name) == geminiModel && m.Dimensions == geminiDimensions && m.EmbeddingSpace == geminiModel
}

// The common validator has already checked all parts and data URLs. Build
// one batch without exposing selectors, client IDs, or arbitrary options.
func geminiBody(messages []Message) []byte {
	requests := make([]any, len(messages))
	for i, m := range messages {
		var parts []any
		if m.Parts == nil {
			parts = []any{map[string]string{"text": m.Content}}
		} else {
			for _, part := range m.Parts {
				if part.Type == "text" {
					parts = append(parts, map[string]string{"text": part.Text})
				} else {
					mime, data := part.media()
					parts = append(parts, map[string]any{"inlineData": map[string]string{"mimeType": mime, "data": data}})
				}
			}
		}
		requests[i] = map[string]any{"model": "models/" + geminiModel, "content": map[string]any{"parts": parts}}
	}
	body, _ := json.Marshal(map[string]any{"requests": requests})
	return body
}

func (out *retrievalResult) readGemini(reader io.Reader, count int) error {
	var reply struct {
		Embeddings json.RawMessage `json:"embeddings"`
		Usage      json.RawMessage `json:"usageMetadata"`
		Error      json.RawMessage `json:"error"`
	}
	body, err := io.ReadAll(io.LimitReader(reader, maxRetrievalResponse+1))
	if err != nil || len(body) > maxRetrievalResponse || json.Unmarshal(body, &reply) != nil ||
		reply.Error != nil && string(reply.Error) != "null" {
		return errIncomplete
	}
	var usage struct {
		Input int32 `json:"promptTokenCount"`
	}
	if json.Unmarshal(reply.Usage, &usage) == nil && usage.Input > 0 {
		out.Usage, _ = json.Marshal(map[string]int32{"input_tokens": usage.Input, "output_tokens": 0})
	}
	// Native embeddings are positional. Never silently accept missing rows
	// or attempt to obtain missing samples via a second billable request.
	rows, ok := decodeArray[json.RawMessage](reply.Embeddings, count)
	if !ok || len(rows) != count {
		return errIncomplete
	}
	out.Data = make([]embeddingRow, count)
	for i, row := range rows {
		var entry struct {
			Values json.RawMessage `json:"values"`
			Index  *int            `json:"index"`
		}
		if json.Unmarshal(row, &entry) != nil || entry.Index != nil && *entry.Index != i {
			return errIncomplete
		}
		values, ok := embeddingValues(entry.Values, geminiDimensions)
		if !ok {
			return errIncomplete
		}
		out.Data[i] = embeddingRow{i, values}
	}
	out.Dimensions = geminiDimensions
	return nil
}
