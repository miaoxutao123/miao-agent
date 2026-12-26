package service

import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"errors"
	"slices"
	"strings"
)

const (
	maxInferenceBytes = 12 << 20
	maxMediaBytes     = 8 << 20
	maxMediaItems     = 8
	maxContentParts   = 128
)

// Only inline content crosses the gateway. There is no path resolver, URL
// downloader or media store associated with these types.
type ContentPart struct {
	Type       string      `json:"type"`
	Text       string      `json:"text,omitempty"`
	ImageURL   *MediaURL   `json:"image_url,omitempty"`
	InputAudio *InputAudio `json:"input_audio,omitempty"`
	VideoURL   *MediaURL   `json:"video_url,omitempty"`
}

type MediaURL struct {
	URL string `json:"url"`
}

type InputAudio struct {
	Data   string `json:"data"`
	Format string `json:"format"`
}

// Keep the original string representation for text, including its field
// order in persisted request fingerprints. Arrays also participate in the
// digest, so changing even one attachment invalidates a budget preflight.
type plainMessage Message

func (m Message) MarshalJSON() ([]byte, error) {
	if m.Parts == nil {
		return json.Marshal(plainMessage(m))
	}
	return json.Marshal(struct {
		plainMessage
		Content []ContentPart `json:"content"`
	}{plainMessage(m), m.Parts})
}

func (m *Message) UnmarshalJSON(raw []byte) error {
	var wire struct {
		plainMessage
		Content json.RawMessage `json:"content"`
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&wire); err != nil {
		return err
	}
	*m = Message(wire.plainMessage)
	if len(wire.Content) == 0 {
		return nil // Assistant tool calls may omit content.
	}
	if wire.Content[0] != '[' {
		return json.Unmarshal(wire.Content, &m.Content)
	}
	var ok bool
	if m.Parts, ok = decodeArray[ContentPart](wire.Content, maxContentParts); !ok {
		return errors.New("invalid content array")
	}
	return nil
}

func (p ContentPart) modality() string {
	switch p.Type {
	case "text":
		return "text"
	case "image_url":
		return "image"
	case "input_audio":
		return "audio"
	case "video_url":
		return "video"
	default:
		return ""
	}
}

func (m Model) inputModalities() []string {
	if len(m.Modalities) == 0 {
		return []string{"text"}
	}
	return m.Modalities
}

func (m Model) supportsKind(kind string) bool {
	switch kind {
	case "text":
		return true
	case "image":
		return m.Protocol == "openai_chat" || m.Protocol == "openai_responses" || nativeGeneration(m.Protocol) || m.Protocol == "custom" ||
			m.Protocol == "miao_embeddings" || m.Protocol == "gemini_embeddings" || m.Protocol == "rerank"
	case "audio", "video":
		if m.Protocol == "miao_embeddings" || m.Protocol == "gemini_embeddings" || m.Protocol == "rerank" {
			return true
		}
		return m.Protocol == "openai_chat" && m.TokenCounter != "strata" &&
			m.Key != "MIAO_STRATA_KEY" && m.Key != "MIAO_KIMI_KEY" &&
			(kind != "video" || m.Key != "MIAO_OPENAI_KEY")
	default:
		return false
	}
}

func (q Request) requiredModalities() map[string]bool {
	required := make(map[string]bool)
	for _, m := range q.Messages {
		if len(m.Parts) == 0 {
			required["text"] = true
		}
		for _, p := range m.Parts {
			required[p.modality()] = true
		}
	}
	return required
}

func (m Model) accepts(required map[string]bool) bool {
	for kind := range required {
		if !slices.Contains(m.inputModalities(), kind) {
			return false
		}
	}
	return true
}

func (q *Request) validMedia() bool {
	items, size := 0, 0
	q.imageEstimate = 0
	for _, m := range q.Messages {
		if m.Parts == nil {
			continue
		}
		if m.Role != "user" || m.Content != "" || len(m.Calls) > 0 || m.CallID != "" ||
			len(m.Parts) == 0 || len(m.Parts) > maxContentParts {
			return false
		}
		for _, p := range m.Parts {
			if p.Type == "text" {
				if p.Text == "" || p.ImageURL != nil || p.InputAudio != nil || p.VideoURL != nil {
					return false
				}
				continue
			}
			items++
			if p.Text != "" || items > maxMediaItems {
				return false
			}
			mime, data := p.media()
			if mime == "" || data == "" || len(data) > base64.StdEncoding.EncodedLen(maxMediaBytes-size) ||
				strings.ContainsAny(data, "\r\n") {
				return false
			}
			b, err := base64.StdEncoding.Strict().DecodeString(data)
			size += len(b)
			if err != nil || size > maxMediaBytes {
				return false
			}
			if p.Type == "image_url" {
				tokens := imageTokenEstimate(mime, b)
				if tokens == 0 {
					return false
				}
				q.imageEstimate += tokens
			} else if !mediaHeader(mime, b) {
				return false
			}
		}
	}
	q.mediaInput = items > 0
	return true
}

// Return only the MIME type and unmodified payload of a single well-formed
// part. In particular, never interpret arbitrary strings as locations.
func (p ContentPart) media() (string, string) {
	var url, prefix string
	switch {
	case p.Type == "image_url" && p.ImageURL != nil && p.VideoURL == nil && p.InputAudio == nil:
		url, prefix = p.ImageURL.URL, "image/"
	case p.Type == "video_url" && p.VideoURL != nil && p.ImageURL == nil && p.InputAudio == nil:
		url, prefix = p.VideoURL.URL, "video/"
	case p.Type == "input_audio" && p.InputAudio != nil && p.ImageURL == nil && p.VideoURL == nil:
		return "audio/" + p.InputAudio.Format, p.InputAudio.Data
	default:
		return "", ""
	}
	header, data, ok := strings.Cut(url, ";base64,")
	if !ok || !strings.HasPrefix(header, "data:"+prefix) {
		return "", ""
	}
	return strings.TrimPrefix(header, "data:"), data
}

// These checks catch mismatched file types without parsing or decompressing
// untrusted media. Decoding and codec support remain the provider's job.
func mediaHeader(mime string, b []byte) bool {
	switch mime {
	case "audio/wav":
		return len(b) >= 12 && string(b[:4]) == "RIFF" && string(b[8:12]) == "WAVE"
	case "audio/mp3":
		return bytes.HasPrefix(b, []byte("ID3")) || len(b) >= 3 && b[0] == 0xff && b[1]&0xe6 == 0xe2
	case "video/mp4":
		return len(b) >= 12 && string(b[4:8]) == "ftyp"
	case "video/webm":
		return bytes.HasPrefix(b, []byte("\x1a\x45\xdf\xa3"))
	default:
		return false
	}
}
