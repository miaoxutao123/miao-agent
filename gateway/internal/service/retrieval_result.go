package service

import (
	"encoding/json"
	"io"
	"math"
	"slices"
	"strconv"
)

const maxRetrievalResponse = 32 << 20

type retrievalResult struct {
	RequestID      string          `json:"request_id"`
	Model          string          `json:"model"`
	Dimensions     int             `json:"dimensions,omitempty"`
	EmbeddingSpace string          `json:"embedding_space,omitempty"`
	ModelVersion   string          `json:"model_version,omitempty"`
	Data           []embeddingRow  `json:"data,omitempty"`
	Results        []rankRow       `json:"results,omitempty"`
	Usage          json.RawMessage `json:"usage"`
}

type embeddingRow struct {
	Index     int            `json:"index"`
	Embedding []vectorNumber `json:"embedding"`
}

type rankRow struct {
	Index          int     `json:"index"`
	RelevanceScore float64 `json:"relevance_score"`
}

// encoding/json accepts null in a float64 slice and turns it into zero.
type vectorNumber float64

func (n *vectorNumber) UnmarshalJSON(b []byte) error {
	v, err := strconv.ParseFloat(string(b), 64)
	if err != nil || math.IsNaN(v) || math.Abs(v) >= 1e100 {
		return errIncomplete
	}
	*n = vectorNumber(v)
	return nil
}

// Don't echo provider metadata or arbitrary usage fields into the ledger.
// A total alone is not an input count. The two retrieval operations produce
// no generated tokens, regardless of the number of scores or coordinates.
func retrievalUsage(raw json.RawMessage) json.RawMessage {
	var u struct {
		Prompt *int32 `json:"prompt_tokens"`
		Input  *int32 `json:"input_tokens"`
	}
	if json.Unmarshal(raw, &u) != nil || u.Prompt != nil && u.Input != nil && *u.Prompt != *u.Input {
		return nil
	}
	if u.Input == nil {
		u.Input = u.Prompt
	}
	if u.Input == nil || *u.Input < 1 {
		return nil
	}
	usage, _ := json.Marshal(map[string]int32{"input_tokens": *u.Input, "output_tokens": 0})
	return usage
}

func (out *retrievalResult) read(reader io.Reader, p retrievalPayload, dimensions int) error {
	var reply struct {
		Data    json.RawMessage `json:"data"`
		Results json.RawMessage `json:"results"`
		Usage   json.RawMessage `json:"usage"`
		Error   json.RawMessage `json:"error"`
	}
	body, err := io.ReadAll(io.LimitReader(reader, maxRetrievalResponse+1))
	if err != nil || len(body) > maxRetrievalResponse || json.Unmarshal(body, &reply) != nil ||
		reply.Error != nil && string(reply.Error) != "null" {
		return errIncomplete
	}
	out.Usage = retrievalUsage(reply.Usage)
	if len(p.Input) > 0 {
		if p.Dimensions != 0 {
			dimensions = p.Dimensions
		}
		return out.vectors(reply.Data, len(p.Input), dimensions)
	}
	return out.ranking(reply.Results, len(p.Documents), p.TopN)
}

// Match the vector store's cosine-search domain. A zero vector cannot
// be normalized even if its shape is otherwise valid.
func embeddingValues(raw json.RawMessage, dimensions int) ([]vectorNumber, bool) {
	values, ok := decodeArray[vectorNumber](raw, 16384)
	return values, ok && (dimensions == 0 || dimensions == len(values)) &&
		slices.ContainsFunc(values, func(v vectorNumber) bool { return v != 0 })
}

func (out *retrievalResult) vectors(data json.RawMessage, count, dimensions int) error {
	rows, ok := decodeArray[json.RawMessage](data, count)
	if !ok || len(rows) != count {
		return errIncomplete
	}
	out.Data = make([]embeddingRow, count)
	for _, raw := range rows {
		var row struct {
			Index     *int            `json:"index"`
			Embedding json.RawMessage `json:"embedding"`
		}
		if json.Unmarshal(raw, &row) != nil || row.Index == nil || *row.Index < 0 || *row.Index >= count || out.Data[*row.Index].Embedding != nil {
			return errIncomplete
		}
		values, ok := embeddingValues(row.Embedding, dimensions)
		if !ok {
			return errIncomplete
		}
		dimensions = len(values)
		out.Data[*row.Index] = embeddingRow{*row.Index, values}
	}
	out.Dimensions = dimensions
	return nil
}

func (out *retrievalResult) ranking(data json.RawMessage, count, topN int) error {
	rows, ok := decodeArray[json.RawMessage](data, topN)
	if !ok || len(rows) != topN {
		return errIncomplete
	}
	seen := make([]bool, count)
	for _, raw := range rows {
		var row struct {
			Index *int     `json:"index"`
			Score *float64 `json:"relevance_score"`
		}
		if json.Unmarshal(raw, &row) != nil || row.Index == nil || *row.Index < 0 || *row.Index >= count || seen[*row.Index] ||
			row.Score == nil || math.Abs(*row.Score) >= 1e100 || len(out.Results) > 0 && *row.Score > out.Results[len(out.Results)-1].RelevanceScore {
			return errIncomplete
		}
		seen[*row.Index] = true
		out.Results = append(out.Results, rankRow{*row.Index, *row.Score})
	}
	return nil
}
