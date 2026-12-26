package service

import (
	"context"
	"encoding/json"
	"fmt"
	"net"
	"net/url"
	"os"
	"regexp"
	"slices"
	"strings"
)

type Client struct {
	TokenEnv string `json:"token_env"`
	Project  string `json:"project"`
}
type Model struct {
	Protocol            string        `json:"protocol"`
	Modalities          []string      `json:"input_modalities,omitempty"`
	Dimensions          int           `json:"dimensions,omitempty"`
	EmbeddingSpace      string        `json:"embedding_space,omitempty"`
	ModelVersion        string        `json:"model_version,omitempty"`
	Tools               bool          `json:"tools"`
	URL                 string        `json:"url_env"`
	Key                 string        `json:"key_env"`
	Name                string        `json:"model_env"`
	Temperature         *float64      `json:"temperature,omitempty"`
	TokenCounter        string        `json:"token_counter,omitempty"`
	MaxInflight         int           `json:"max_inflight,omitempty"`
	MaxCompletionTokens bool          `json:"max_completion_tokens,omitempty"`
	Window              int           `json:"window_tokens,omitempty"`
	Price               *Price        `json:"price,omitempty"`
	ImagePrice          *int64        `json:"image_price_micros,omitempty"`
	ReasoningEffort     string        `json:"reasoning_effort,omitempty"`
	Subscription        bool          `json:"subscription,omitempty"`
	profile             *QuickProfile // Private runtime connection. Never part of Config JSON.
}
type Price struct {
	Input  int32 `json:"input_micros_per_million"`
	Output int32 `json:"output_micros_per_million"`
}
type Config struct {
	GeminiSpeech  bool                `json:"gemini_speech,omitempty"`
	SenseVoice    bool                `json:"sensevoice,omitempty"`
	WindowsSpeech bool                `json:"windows_speech,omitempty"`
	KimiProxy     string              `json:"kimi_proxy,omitempty"`
	OpenAIProxy   string              `json:"openai_proxy,omitempty"`
	Listen        string              `json:"listen"`
	Clients       map[string]Client   `json:"clients"`
	Projects      map[string][]string `json:"projects"`
	Roles         map[string][]string `json:"roles"`
	Models        map[string]Model    `json:"models"`
	MaxInflight   int                 `json:"max_inflight"`
	MaxQueue      int                 `json:"max_queue,omitempty"`
	Deadline      int                 `json:"deadline_seconds"`
	Budgets       map[string]int64    `json:"project_budget_micros,omitempty"`
}
type Tool struct {
	Name        string         `json:"name"`
	Description string         `json:"description"`
	Parameters  map[string]any `json:"parameters"`
}
type Call struct {
	ID        string         `json:"id"`
	Name      string         `json:"name"`
	Arguments map[string]any `json:"arguments"`
}
type Message struct {
	Role    string        `json:"role"`
	Content string        `json:"content"`
	Parts   []ContentPart `json:"-"`
	Calls   []Call        `json:"tool_calls,omitempty"`
	CallID  string        `json:"tool_call_id,omitempty"`
}
type Request struct {
	ID                  string    `json:"request_id"`
	Project             string    `json:"project_id"`
	Selector            string    `json:"role_or_model"`
	Messages            []Message `json:"messages"`
	Tools               []Tool    `json:"tools,omitempty"`
	MaxTokens           int       `json:"max_output_tokens"`
	client              string
	localOnly           bool
	allowCloud          bool   // Set only by an explicit request header.
	operation           string // Set by the endpoint handler only.
	retrievalDimensions int
	retrievalBytes      int
	imageEstimate       int // Derived locally from validated image headers.
	mediaInput          bool
}
type Answer struct {
	Message Message
	Usage   json.RawMessage
}
type Emit func(string, any) error
type Adapter interface {
	Generate(context.Context, Request, Emit) (Answer, error)
}

var safeID = regexp.MustCompile("^[a-zA-Z0-9_-]{1,96}$")
var embeddingLabel = regexp.MustCompile("^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}$")

func (m Model) operation() string {
	switch m.Protocol {
	case "openai_embeddings", "miao_embeddings", "gemini_embeddings":
		return "embedding"
	case "rerank":
		return "rerank"
	case "pie_images":
		return "image_generation"
	default:
		return "generation"
	}
}

func (m Model) validCapabilities() bool {
	operation := m.operation()
	if operation != "generation" && (m.Tools || m.Temperature != nil || m.MaxCompletionTokens) {
		return false
	}
	if operation != "embedding" && (m.Dimensions != 0 || m.EmbeddingSpace != "" || m.ModelVersion != "") {
		return false
	}
	if m.Dimensions < 0 || m.Dimensions > 16384 ||
		m.EmbeddingSpace != "" && !embeddingLabel.MatchString(m.EmbeddingSpace) ||
		m.ModelVersion != "" && !embeddingLabel.MatchString(m.ModelVersion) {
		return false
	}
	for i, kind := range m.Modalities {
		if slices.Contains(m.Modalities[:i], kind) || !m.supportsKind(kind) {
			return false
		}
	}
	return true
}

func (m Model) validPrice() bool {
	if m.Protocol == "pie_images" {
		return m.Price == nil && (m.ImagePrice == nil || *m.ImagePrice > 0)
	}
	if m.ImagePrice != nil {
		return false
	}
	if m.Price == nil {
		return true
	}
	if *m.Price == (Price{}) {
		// A mixed project can explicitly price local inference at zero API spend.
		u, err := url.Parse(os.Getenv(m.URL))
		return m.Subscription || err == nil && net.ParseIP(u.Hostname()).IsLoopback()
	}
	// Retrieval only bills input. Keep the two positive rates for generation.
	return m.Price.Input > 0 && (m.Price.Output > 0 || m.Price.Output == 0 && m.operation() != "generation")
}

func (m Model) validEndpoint(u *url.URL) bool {
	if u.Hostname() == "" || u.User != nil || u.RawQuery != "" || u.Fragment != "" || u.ForceQuery ||
		strings.TrimSpace(os.Getenv(m.Name)) == "" || m.Key != "" && strings.TrimSpace(os.Getenv(m.Key)) == "" {
		return false
	}
	// The packaged client supports local/offline conversation imports, but does
	// not dispatch requests to Anthropic endpoints or named Claude models.
	host := strings.TrimSuffix(strings.ToLower(u.Hostname()), ".")
	model := strings.ToLower(strings.TrimSpace(os.Getenv(m.Name)))
	if host == "anthropic.com" || strings.HasSuffix(host, ".anthropic.com") ||
		strings.EqualFold(m.Key, "ANTHROPIC_API_KEY") || strings.HasPrefix(model, "claude-") ||
		strings.HasPrefix(model, "anthropic/") || strings.HasPrefix(model, "anthropic.claude") {
		return false
	}
	local := net.ParseIP(u.Hostname()).IsLoopback()
	if !local && (m.Protocol == "miao_embeddings" || m.Protocol == "rerank" && !slices.Equal(m.inputModalities(), []string{"text"})) {
		return false
	}
	return u.Scheme == "https" || u.Scheme == "http" && local
}

func (c Config) validate() error {
	if c.GeminiSpeech && strings.TrimSpace(os.Getenv("MIAO_GEMINI_KEY")) == "" {
		return fmt.Errorf("configure Gemini speech credential")
	}
	if c.SenseVoice && !senseConfigured() {
		return fmt.Errorf("configure standalone local SenseVoice service and temporary token")
	}
	// Keep the cloud credential out of every other protocol, model name,
	// URL and client token, including unassigned entries. Environment
	// variable names are case insensitive on Windows.
	for alias, m := range c.Models {
		if !m.validPieBinding(alias) {
			return fmt.Errorf("invalid provider model or credential binding for %s", alias)
		}
	}
	for _, cl := range c.Clients {
		if strings.EqualFold(cl.TokenEnv, geminiKeyEnv) || strings.EqualFold(cl.TokenEnv, googleEmbeddingKey) {
			return fmt.Errorf("provider credential cannot be used as a client token")
		}
	}
	for label, endpoint := range map[string]string{"openai_proxy": c.OpenAIProxy, "kimi_proxy": c.KimiProxy} {
		if endpoint == "" {
			continue
		}
		u, err := url.Parse(endpoint)
		if err != nil || (u.Scheme != "http" && u.Scheme != "socks5") || !net.ParseIP(u.Hostname()).IsLoopback() ||
			u.Port() == "" || u.User != nil || u.Path != "" || u.RawQuery != "" || u.Fragment != "" {
			return fmt.Errorf("%s requires a loopback HTTP or SOCKS5 proxy and port", label)
		}
	}
	host, _, err := net.SplitHostPort(c.Listen)
	if err != nil || !net.ParseIP(host).IsLoopback() || c.MaxInflight < 1 || c.MaxQueue < 0 || c.Deadline < 1 || len(c.Clients) == 0 {
		return fmt.Errorf("require loopback, clients and positive limits")
	}
	for project, limit := range c.Budgets {
		if limit <= 0 || len(c.Projects[project]) == 0 {
			return fmt.Errorf("invalid budget for %s", project)
		}
		for _, alias := range c.Projects[project] {
			m := c.Models[alias]
			if m.Protocol == "pie_images" && m.ImagePrice != nil {
				continue
			}
			if m.TokenCounter == "" || m.Price == nil {
				return fmt.Errorf("budgeted project %s requires a token counter and price for %s", project, alias)
			}
		}
	}
	for _, cl := range c.Clients {
		aliases := c.Projects[cl.Project]
		if len(aliases) == 0 {
			return fmt.Errorf("no models configured for project %s", cl.Project)
		}
		for _, alias := range aliases {
			m := c.Models[alias]
			if !m.validCapabilities() {
				return fmt.Errorf("invalid model capabilities for %s", alias)
			}
			if m.MaxInflight < 0 || !m.validPrice() {
				return fmt.Errorf("invalid model limit or price for %s", alias)
			}
			if m.TokenCounter != "" && !(m.TokenCounter == "strata" && m.Protocol == "openai_chat" ||
				m.TokenCounter == "byte_estimate" && m.Window > 0 && (m.Protocol == "openai_chat" || m.Protocol == "openai_responses" || nativeGeneration(m.Protocol) || m.Protocol == "custom" || m.operation() != "generation")) {
				return fmt.Errorf("unsupported token counter for %s", alias)
			}
			if m.ReasoningEffort != "" && (m.Protocol != "openai_responses" || !slices.Contains([]string{"low", "medium", "high"}, m.ReasoningEffort)) {
				return fmt.Errorf("invalid reasoning effort for %s", alias)
			}
			switch m.Protocol {
			case "mock":
			case "openai_chat", "openai_responses", "anthropic_messages", "ollama_chat", "gemini_generate", "custom", "openai_embeddings", "miao_embeddings", "gemini_embeddings", "rerank", "pie_images":
				if m.profile != nil {
					p, err := NormalizeProfile(*m.profile)
					if err != nil || p != *m.profile || p.Alias != alias || p.Protocol != m.Protocol ||
						m.URL != "" || m.Key != "" || m.Name != "" {
						return fmt.Errorf("invalid connection profile for %s", alias)
					}
					continue
				}
				if m.Protocol == "custom" {
					return fmt.Errorf("custom model %s requires a connection profile", alias)
				}
				u, err := url.Parse(os.Getenv(m.URL))
				if err != nil || !m.validEndpoint(u) {
					return fmt.Errorf("invalid or missing endpoint settings for %s", alias)
				}
				var official string
				switch m.Protocol {
				case "openai_chat":
					official = "https://api.openai.com/v1/chat/completions"
				case "openai_responses":
					official = "https://api.openai.com/v1/responses"
				case "openai_embeddings":
					official = "https://api.openai.com/v1/embeddings"
				}
				key := strings.TrimSpace(os.Getenv(m.Key))
				if m.Key == "MIAO_OPENAI_KEY" && (u.String() != official || key == strings.TrimSpace(os.Getenv("MIAO_STRATA_KEY"))) {
					return fmt.Errorf("use an independent credential and the official endpoint for %s", alias)
				}
				if m.Key == "MIAO_KIMI_KEY" && (m.Protocol != "openai_chat" ||
					(u.String() != "https://api.kimi.com/coding/v1/chat/completions" && u.String() != "https://api.kimi.ai/coding/v1/chat/completions") ||
					key == strings.TrimSpace(os.Getenv("MIAO_STRATA_KEY")) || key == strings.TrimSpace(os.Getenv("MIAO_OPENAI_KEY"))) {
					return fmt.Errorf("use an independent coding credential and endpoint for %s", alias)
				}
			default:
				return fmt.Errorf("unknown model or protocol %s", alias)
			}
		}
	}
	return nil
}

func (c Config) candidates(q Request) []string {
	kind, name, ok := strings.Cut(q.Selector, ":")
	if !ok || kind != "model" && kind != "role" {
		return nil
	}
	aliases := c.Roles[name]
	if kind == "model" {
		aliases = []string{name}
	}
	operation := q.operation
	if operation == "" {
		operation = "generation"
	}
	required := q.requiredModalities()
	var allowed []string
	for _, a := range aliases {
		m := c.Models[a]
		if !slices.Contains(c.Projects[q.Project], a) || len(q.Tools) != 0 && !m.Tools || m.operation() != operation ||
			(m.Protocol == "gemini_embeddings" || m.Protocol == "pie_images") && (kind != "model" || !q.allowCloud || q.localOnly) ||
			q.retrievalDimensions > 0 && m.Dimensions > 0 && q.retrievalDimensions != m.Dimensions ||
			!m.accepts(required) {
			continue
		}
		allowed = append(allowed, a)
	}
	return allowed
}

func (c Config) limit(alias string) int {
	if n := c.Models[alias].MaxInflight; n > 0 {
		return min(n, c.MaxInflight)
	}
	return c.MaxInflight
}
