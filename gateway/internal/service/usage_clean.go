package service

import "encoding/json"

// Usage appears in both the ledger and SSE. Keep counters, never provider-specific
// strings, attachment URLs or copies of user content.
func generationUsage(raw json.RawMessage) json.RawMessage {
	var fields map[string]json.RawMessage
	if len(raw) == 0 || json.Unmarshal(raw, &fields) != nil {
		return nil
	}
	clean := map[string]any{}
	keep := func(dst map[string]any, src map[string]json.RawMessage, names ...string) {
		for _, name := range names {
			data, ok := src[name]
			if !ok {
				continue
			}
			var count *int32
			if json.Unmarshal(data, &count) == nil && count != nil && *count >= 0 {
				dst[name] = *count
			}
		}
	}
	keep(clean, fields, "prompt_tokens", "completion_tokens", "total_tokens", "input_tokens", "output_tokens",
		"cache_read_input_tokens", "cache_creation_input_tokens")
	for _, k := range []string{"prompt_tokens_details", "completion_tokens_details", "input_tokens_details", "output_tokens_details"} {
		var details map[string]json.RawMessage
		if json.Unmarshal(fields[k], &details) != nil {
			continue
		}
		subset := map[string]any{}
		keep(subset, details, "cached_tokens", "cache_write_tokens", "reasoning_tokens", "audio_tokens", "video_tokens", "image_tokens", "text_tokens", "accepted_prediction_tokens", "rejected_prediction_tokens")
		if len(subset) > 0 {
			clean[k] = subset
		}
	}
	if len(clean) == 0 {
		return nil
	}
	out, _ := json.Marshal(clean)
	return out
}
