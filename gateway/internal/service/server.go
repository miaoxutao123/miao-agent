package service

import (
	"context"
	"crypto/sha256"
	"crypto/subtle"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"slices"
	"strings"
	"sync"
	"time"
)

type Server struct {
	cfg        Config
	db         *sql.DB
	clients    map[string]string
	providers  map[string]Adapter
	mu         sync.Mutex
	cancel     map[key]context.CancelFunc
	inflight   map[string]int
	retryAfter map[string]time.Time
	measured   map[key]measurement
	queue      []*ticket
}

func New(cfg Config, path string) (*Server, error) {
	if err := cfg.validate(); err != nil {
		return nil, err
	}
	s := &Server{cfg: cfg, clients: map[string]string{}, providers: map[string]Adapter{}, cancel: map[key]context.CancelFunc{},
		inflight: map[string]int{}, measured: map[key]measurement{}, retryAfter: map[string]time.Time{}}
	for id, c := range cfg.Clients {
		token := os.Getenv(c.TokenEnv)
		if id == "" || len(token) < 24 || s.clients[token] != "" {
			return nil, fmt.Errorf("each client needs its own token of at least 24 characters")
		}
		s.clients[token] = id
	}
	direct := http.DefaultTransport.(*http.Transport).Clone()
	direct.Proxy = nil
	kimi := direct.Clone()
	if cfg.KimiProxy != "" {
		endpoint, _ := url.Parse(cfg.KimiProxy)
		kimi.Proxy = http.ProxyURL(endpoint)
	} else {
		kimi.DialContext = kimiDialer(direct.DialContext)
	}
	openAI := direct
	if cfg.OpenAIProxy != "" {
		endpoint, _ := url.Parse(cfg.OpenAIProxy)
		openAI = direct.Clone()
		openAI.Proxy = http.ProxyURL(endpoint)
	}
	noRedirect := func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
	for alias, m := range cfg.Models {
		if m.profile != nil {
			s.providers[alias] = m.profile.adapter(m.profile.client(), s.throttle(alias))
		} else if m.Protocol == "mock" {
			s.providers[alias] = Mock{}
		} else {
			transport := direct
			if m.Key == "MIAO_OPENAI_KEY" {
				transport = openAI
			} else if m.Key == "MIAO_KIMI_KEY" {
				transport = kimi
			}
			chat := Chat{
				googleEmbedding: alias == googleEmbeddingAlias,
				client:          &http.Client{Transport: transport, CheckRedirect: noRedirect},
				url:             os.Getenv(m.URL), token: os.Getenv(m.Key),
				model: os.Getenv(m.Name), temperature: m.Temperature, includeUsage: m.Price != nil,
				completionLimit: m.MaxCompletionTokens,
				throttle:        s.throttle(alias),
			}
			if nativeGeneration(m.Protocol) {
				s.providers[alias] = newNative(chat, m.Protocol)
			} else if m.Protocol == "openai_responses" {
				s.providers[alias] = &Responses{Chat: chat, effort: m.ReasoningEffort}
			} else {
				s.providers[alias] = chat
			}
		}
	}
	db, err := openLedger(path)
	if err != nil {
		return nil, err
	}
	s.db = db
	return s, nil
}
func (s *Server) Close() { s.db.Close() }

func (s *Server) throttle(alias string) func(time.Time) {
	return func(until time.Time) {
		s.mu.Lock()
		defer s.mu.Unlock()
		if until.After(s.retryAfter[alias]) {
			s.retryAfter[alias] = until
		}
	}
}

// A stalled TCP handshake has sent no HTTP bytes. Never replay a provider request.
func kimiDialer(dial func(context.Context, string, string) (net.Conn, error)) func(context.Context, string, string) (net.Conn, error) {
	return func(ctx context.Context, network, addr string) (net.Conn, error) {
		first, cancel := context.WithTimeout(ctx, 9*time.Second)
		conn, err := dial(first, network, addr)
		cancel()
		var timeout net.Error
		if ctx.Err() == nil && errors.As(err, &timeout) && timeout.Timeout() {
			return dial(ctx, network, addr)
		}
		return conn, err
	}
}
func send(w http.ResponseWriter, code int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(v)
}
func fail(w http.ResponseWriter, code int, e string) { send(w, code, map[string]string{"error": e}) }

func (s *Server) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	if r.Method == "GET" && r.URL.Path == "/healthz" {
		send(w, 200, map[string]bool{"alive": true})
		return
	}
	client := ""
	for token, id := range s.clients {
		if subtle.ConstantTimeCompare([]byte("Bearer "+token), []byte(r.Header.Get("Authorization"))) == 1 {
			client = id
			break
		}
	}
	if client == "" {
		fail(w, 401, "unauthorized")
		return
	}
	project := s.cfg.Clients[client].Project
	switch {
	case r.Method == "POST" && (r.URL.Path == "/v1/audio/transcriptions" || r.URL.Path == "/v1/audio/speech"):
		s.speech(w, r, project)
		return
	case r.Method == "GET" && (r.URL.Path == "/v1/models" || r.URL.Path == "/v1/usage" || r.URL.Path == "/v1/capabilities"):
		if want := r.URL.Query().Get("project_id"); want != "" && want != project {
			fail(w, 403, "project_denied")
			return
		}
		if r.URL.Path == "/v1/capabilities" {
			send(w, 200, s.capabilities(project))
			return
		}
		if r.URL.Path == "/v1/usage" {
			v, err := s.usage(project)
			if err != nil {
				fail(w, 503, "ledger_unavailable")
				return
			}
			send(w, 200, v)
			return
		}
		stats := map[string]reliability{}
		for _, alias := range s.cfg.Projects[project] {
			v, err := s.recent(project, alias)
			if err != nil {
				fail(w, 503, "ledger_unavailable")
				return
			}
			stats[alias] = v
		}
		models := map[string]any{}
		s.mu.Lock()
		for _, a := range s.cfg.Projects[project] {
			m := s.cfg.Models[a]
			info := map[string]any{"tools": m.Tools, "max_inflight": s.cfg.limit(a),
				"reliability": stats[a],
				"via_proxy":   (m.profile != nil && m.profile.Proxy != "") || (m.Key == "MIAO_OPENAI_KEY" && s.cfg.OpenAIProxy != "") || (m.Key == "MIAO_KIMI_KEY" && s.cfg.KimiProxy != ""),
				"inflight":    s.inflight[a], "queued": s.queued(project, a),
				"price": m.Price, "window_tokens": m.Window, "subscription": m.Subscription}
			info["operation"] = m.operation()
			info["input_modalities"] = m.inputModalities()
			info["local_endpoint"] = s.localEndpoint(a)
			if m.operation() == "image_generation" {
				info["image_price_micros"] = m.ImagePrice
			}
			if m.operation() == "embedding" {
				info["embedding_space"], info["model_version"] = s.embeddingIdentity(a)
				info["dimensions"] = m.Dimensions
			}
			// The immutable adapter, not a model alias or a newly read env var,
			// determines whether a tool-free local review can include source.
			if p, ok := s.providers[a].(Chat); ok && m.TokenCounter == "strata" {
				u, err := url.Parse(p.url)
				if err == nil && net.ParseIP(u.Hostname()).IsLoopback() {
					info["local_strata"] = true
				}
			}
			if until := s.retryAfter[a]; until.After(time.Now()) {
				info["retry_at"] = until.Unix()
			}
			models[a] = info
		}
		s.mu.Unlock()
		send(w, 200, models)
	case r.Method == "POST" && r.URL.Path == "/v1/images/generations":
		s.generateImage(w, r, client, project)
	case r.Method == "POST" && (r.URL.Path == "/v1/embeddings" || r.URL.Path == "/v1/rerank"):
		s.retrieval(w, r, client, project)
	case r.Method == "POST" && (r.URL.Path == "/v1/inference" || r.URL.Path == "/v1/context"):
		var q Request
		d := json.NewDecoder(http.MaxBytesReader(w, r.Body, maxInferenceBytes))
		d.DisallowUnknownFields()
		if d.Decode(&q) != nil || d.Decode(&struct{}{}) != io.EOF || !safeID.MatchString(q.ID) || len(q.Messages) == 0 || !q.validMedia() || q.MaxTokens < 1 || q.MaxTokens > 8192 {
			fail(w, 400, "bad_request")
			return
		}
		if project != q.Project {
			fail(w, 403, "project_denied")
			return
		}
		q.client = client
		q.localOnly = r.Header.Get("X-Miao-Local-Only") == "1"
		k := key{client, project, q.ID}
		if r.URL.Path == "/v1/context" {
			s.measure(w, r, q, k)
			return
		}
		s.infer(w, r, q, k)
	case strings.HasPrefix(r.URL.Path, "/v1/requests/"):
		id, cmd, _ := strings.Cut(strings.TrimPrefix(r.URL.Path, "/v1/requests/"), "/")
		k := key{client, project, id}
		if r.Method == "GET" && cmd == "" {
			v, _, err := s.lookup(k)
			if err != nil {
				fail(w, 404, "not_found")
				return
			}
			send(w, 200, v)
			return
		}
		if r.Method == "POST" && cmd == "cancel" {
			s.mu.Lock()
			cancel := s.cancel[k]
			if cancel == nil {
				for _, t := range s.queue {
					if t.k == k {
						cancel = t.cancel
						break
					}
				}
			}
			s.mu.Unlock()
			if cancel != nil {
				cancel()
			}
			send(w, 202, map[string]bool{"cancel_requested": cancel != nil})
			return
		}
		fail(w, 404, "not_found")
	default:
		fail(w, 404, "not_found")
	}
}

func digest(q Request) string {
	b, _ := json.Marshal(q)
	if q.localOnly {
		b = append(b, 0, 1)
	}
	return fmt.Sprintf("%x", sha256.Sum256(b))
}

// Called with mu held. A preflight may inspect a busy model without taking
// a slot. Its matching inference must then use the same tokenizer or wait.
func (s *Server) route(k key, q Request) (string, measurement) {
	allowed := s.candidates(q)
	if len(allowed) == 0 {
		return "", measurement{}
	}
	m := s.measured[k]
	if time.Now().Before(m.until) && slices.Contains(allowed, m.model) {
		return m.model, m
	}
	wait := ""
	for _, a := range allowed {
		if s.retryAfter[a].After(time.Now()) {
			continue
		}
		if s.inflight[a] < s.cfg.limit(a) {
			return a, measurement{}
		}
		if wait == "" {
			wait = a
		}
	}
	if wait != "" {
		return wait, measurement{}
	}
	return allowed[0], measurement{}
}

func (s *Server) admitLocked(k key, q Request, fp string, cancel context.CancelFunc) (string, string, error) {
	model, m := s.route(k, q)
	if model == "" {
		return "", "no_allowed_model", nil
	}
	if s.retryAfter[model].After(time.Now()) {
		return "", "upstream_rate_limited", nil
	}
	if len(s.cancel) >= s.cfg.MaxInflight || s.inflight[model] >= s.cfg.limit(model) {
		return "", "busy", nil
	}
	hold, reason, err := s.reserve(q, model, m)
	if reason != "" || err != nil {
		return "", reason, err
	}
	fresh, err := s.register(k, fp, model, hold)
	if !fresh || err != nil {
		return "", "", err
	}
	delete(s.measured, k)
	s.inflight[model]++
	s.cancel[k] = cancel
	return model, "", nil
}

// Use one identity and concurrency domain across operations.
func (s *Server) admit(w http.ResponseWriter, r *http.Request, ctx context.Context, cancel context.CancelFunc, q Request, k key, fp string) string {
	model, reason, err := s.acquire(ctx, k, q, fp, cancel, r.Header.Get("X-Miao-Priority"))
	if err != nil {
		fail(w, 503, "ledger_unavailable")
		return ""
	}
	if model == "" {
		v, prev, err := s.lookup(k)
		if errors.Is(err, sql.ErrNoRows) {
			code := 429
			if reason == "no_allowed_model" || reason == "context_required" || reason == "input_too_large" {
				code = 422
			}
			fail(w, code, reason)
			return ""
		}
		if err != nil {
			fail(w, 503, "ledger_unavailable")
			return ""
		}
		if prev != fp {
			fail(w, 409, "request_conflict")
			return ""
		}
		send(w, 409, v)
		return ""
	}
	return model
}

func (s *Server) infer(w http.ResponseWriter, r *http.Request, q Request, k key) {
	fp := digest(q)
	ctx, cancel := context.WithTimeout(r.Context(), time.Duration(s.cfg.Deadline)*time.Second)
	defer cancel()
	model := s.admit(w, r, ctx, cancel, q, k, fp)
	if model == "" {
		return
	}
	defer s.release(k, model)
	w.Header().Set("Content-Type", "text/event-stream")
	rc := http.NewResponseController(w)
	seq := 0
	emit := func(name string, value any) error {
		seq++
		data, e := json.Marshal(map[string]any{"seq": seq, "request_id": q.ID, "data": value})
		if e != nil {
			return e
		}
		_ = rc.SetWriteDeadline(time.Now().Add(10 * time.Second))
		if _, e = fmt.Fprintf(w, "event: %s\ndata: %s\n\n", name, data); e != nil {
			return e
		}
		e = rc.Flush()
		_ = rc.SetWriteDeadline(time.Time{})
		return e
	}
	if emit("started", map[string]string{"model": model}) != nil {
		_ = s.finish(k, model, "rejected", nil)
		return
	}
	a, err := s.providers[model].Generate(ctx, q, emit)
	a.Usage = generationUsage(a.Usage)
	state := "completed"
	switch {
	case errors.Is(err, errRejected):
		state = "rejected"
	case ctx.Err() == context.Canceled:
		state = "cancel_requested"
	case errors.Is(err, errIncomplete) || err != nil && seq > 1:
		state = "interrupted"
	case err != nil:
		state = "unknown"
	}
	if s.finish(k, model, state, a.Usage) != nil {
		_ = emit("error", "ledger_unavailable")
		return
	}
	if state != "completed" {
		_ = emit("error", state)
		return
	}
	if len(a.Usage) > 0 {
		_ = emit("usage", a.Usage)
	}
	_ = emit("completed", a.Message)
}

func (s *Server) embeddingIdentity(alias string) (space, version string) {
	m := s.cfg.Models[alias]
	space, version = m.EmbeddingSpace, m.ModelVersion
	if space == "" {
		space = "default"
	}
	if version == "" {
		p, _ := s.providers[alias].(Chat)
		sum := sha256.Sum256([]byte(m.Protocol + "\x00" + p.url + "\x00" + p.model))
		version = fmt.Sprintf("endpoint-%x", sum[:12])
	}
	return
}

func (s *Server) localEndpoint(alias string) bool {
	if p := s.cfg.Models[alias].profile; p != nil && p.Proxy != "" {
		return false
	}
	var p Chat
	switch adapter := s.providers[alias].(type) {
	case Chat:
		p = adapter
	case *Responses:
		p = adapter.Chat
	case interface{ endpointURL() string }:
		p.url = adapter.endpointURL()
	default:
		return false
	}
	u, err := url.Parse(p.url)
	return err == nil && net.ParseIP(u.Hostname()).IsLoopback()
}

// Filtering must precede both token preflight and admission, including any fallback.
func (s *Server) candidates(q Request) []string {
	aliases := s.cfg.candidates(q)
	if q.localOnly {
		return slices.DeleteFunc(aliases, func(alias string) bool { return !s.localEndpoint(alias) })
	}
	return aliases
}

func (s *Server) capabilities(project string) map[string]any {
	operations := map[string]any{}
	for op, path := range map[string]string{"generation": "/v1/inference", "embedding": "/v1/embeddings", "rerank": "/v1/rerank", "image_generation": "/v1/images/generations"} {
		models := map[string][]string{}
		for _, alias := range s.cfg.Projects[project] {
			if m := s.cfg.Models[alias]; m.operation() == op {
				models[alias] = m.inputModalities()
			}
		}
		operations[op] = map[string]any{"endpoint": path, "available": len(models) > 0, "models": models}
	}
	for _, op := range []string{"asr", "audio_generation", "video_generation"} {
		operations[op] = map[string]any{"available": false, "status": "reserved"}
	}
	asr, tts := map[string][]string{}, map[string][]string{}
	if s.cfg.GeminiSpeech && s.cfg.Budgets[project] == 0 {
		asr[gemSpeechASR] = []string{"audio"}
		tts[gemSpeechTTS] = []string{"text"}
	}
	if s.cfg.SenseVoice {
		asr[senseModel] = []string{"audio"}
	}
	if s.cfg.WindowsSpeech && speechEnabled() {
		asr[dictationModel] = []string{"audio"}
		tts["windows-speech"] = []string{"text"}
	}
	if len(tts) > 0 {
		operations["tts"] = map[string]any{"endpoint": "/v1/audio/speech", "available": true, "models": tts}
	}
	if len(asr) > 0 {
		operations["asr"] = map[string]any{"endpoint": "/v1/audio/transcriptions", "available": true, "models": asr}
	}
	return map[string]any{"schema": "miao.gateway.capabilities.v1", "operations": operations}
}
