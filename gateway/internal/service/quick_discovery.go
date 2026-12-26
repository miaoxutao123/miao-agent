package service

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"net/url"
	"slices"
	"strings"
	"time"
)

func nativeGeneration(protocol string) bool {
	return protocol == "anthropic_messages" || protocol == "gemini_generate" || protocol == "ollama_chat"
}

func profileAuth(req *http.Request, protocol, token string) {
	if protocol == "anthropic_messages" {
		req.Header.Set("anthropic-version", "2023-06-01")
	}
	if token == "" {
		return
	}
	switch protocol {
	case "anthropic_messages":
		req.Header.Set("x-api-key", token)
	case "gemini_generate":
		req.Header.Set("x-goog-api-key", token)
	default:
		req.Header.Set("Authorization", "Bearer "+token)
	}
}

// Normalize syntactically explicit routes without probing. A pasted API
// prefix is retained, even when hosted under an arbitrary reverse proxy.
func (p *QuickProfile) normalizeEndpoint(u *url.URL) error {
	if p.Protocol == "custom" {
		p.BaseURL = u.String()
		return nil
	}
	if strings.HasSuffix(u.Path, "/v1/models") || strings.HasSuffix(u.Path, "/v1beta/models") {
		u.Path = strings.TrimSuffix(u.Path, "/models")
	}
	explicit := ""
	switch {
	case strings.HasSuffix(u.Path, "/chat/completions"):
		explicit = "openai_chat"
	case strings.HasSuffix(u.Path, "/responses"):
		explicit = "openai_responses"
	case strings.HasSuffix(u.Path, "/messages"):
		explicit = "anthropic_messages"
	case strings.HasSuffix(u.Path, "/api/chat"):
		explicit = "ollama_chat"
	case strings.HasSuffix(u.Path, ":generateContent"):
		idx := strings.LastIndex(u.Path, "/models/")
		if idx < 0 {
			return errors.New("请使用包含模型名的 Gemini 生成接口")
		}
		name := strings.TrimSuffix(u.Path[idx+len("/models/"):], ":generateContent")
		if p.Model != "" && p.Model != "discover" && strings.TrimPrefix(p.Model, "models/") != name {
			return errors.New("模型名称与 Gemini 接口路径不符")
		}
		p.Model = name
		explicit = "gemini_generate"
	}
	if explicit != "" {
		if p.Protocol != "" && p.Protocol != "auto" && p.Protocol != explicit {
			return errors.New("完整接口路径与所选协议不匹配")
		}
		p.Protocol = explicit
	}
	if p.Protocol == "" {
		p.Protocol = "openai_chat"
	}
	if p.Protocol == "auto" {
		switch {
		// The official catalog is shared by Chat and Responses models. Do not
		// guess Chat from its data[] envelope for Responses-only models.
		case u.Hostname() == "api.openai.com" && (u.Path == "" || u.Path == "/v1"):
			p.Protocol = "openai_responses"
		case strings.HasSuffix(u.Path, "/api"), strings.HasSuffix(u.Path, "/api/tags"):
			p.Protocol = "ollama_chat"
		case strings.HasSuffix(u.Path, "/v1beta"), strings.HasSuffix(u.Path, "/v1beta/models"):
			p.Protocol = "gemini_generate"
		case strings.HasSuffix(u.Path, "/anthropic/v1"):
			p.Protocol = "anthropic_messages"
		}
	}
	if p.Protocol != "openai_chat" && p.Protocol != "openai_responses" && p.Protocol != "auto" && !nativeGeneration(p.Protocol) {
		return errors.New("请选择支持的模型协议")
	}
	if excludedModel.MatchString(u.Path) && p.Protocol != "anthropic_messages" {
		return errors.New("请使用受支持的服务地址")
	}
	if p.Protocol == "gemini_generate" {
		p.Model = strings.TrimPrefix(p.Model, "models/")
		if strings.Contains(p.Model, "/") || p.Model == "." {
			return errors.New("Gemini 模型名称无效")
		}
	}
	if explicit != "" {
		// Preserve a versionless full endpoint so it remains distinct from
		// a bare origin, which uses the protocol's standard version prefix.
		if u.Path != p.suffix() {
			u.Path = strings.TrimSuffix(u.Path, p.suffix())
		}
	} else if p.Protocol == "ollama_chat" {
		u.Path = strings.TrimSuffix(u.Path, "/tags")
		if !strings.HasSuffix(u.Path, "/api") {
			u.Path += "/api"
		}
	} else if u.Path == "" && p.Protocol != "auto" {
		u.Path = "/v1"
		if p.Protocol == "gemini_generate" {
			u.Path = "/v1beta"
		}
	}
	p.BaseURL = u.String()
	return nil
}

func DetectProfile(ctx context.Context, p QuickProfile) (QuickProfile, error) {
	n, err := NormalizeProfile(p)
	if err != nil || n.Protocol != "auto" {
		return n, err
	}
	resolved, _, err := DiscoverProfile(ctx, n)
	return resolved, err
}

func DiscoverProfile(ctx context.Context, p QuickProfile) (QuickProfile, []string, error) {
	if strings.TrimSpace(p.Alias) == "" {
		p.Alias = "discovery"
	}
	if strings.TrimSpace(p.Model) == "" {
		p.Model = "discover"
	}
	p, err := NormalizeProfile(p)
	if err != nil {
		return QuickProfile{}, nil, err
	}
	ctx, cancel := context.WithTimeout(ctx, 20*time.Second)
	defer cancel()
	if p.Protocol == "custom" {
		ids, err := p.customModels(ctx)
		if err != nil {
			return QuickProfile{}, nil, err
		}
		return p, ids, nil
	}
	client := p.client()
	defer client.CloseIdleConnections()
	candidates := []string{p.Protocol}
	if p.Protocol == "auto" {
		candidates = []string{"openai_chat"}
		u, _ := url.Parse(p.BaseURL)
		// Never guess another credential destination. Only an unkeyed,
		// direct loopback origin may try alternate read-only catalog paths.
		if u.Path == "" && net.ParseIP(u.Hostname()).IsLoopback() && p.APIKey == "" && p.Proxy == "" {
			candidates = []string{"ollama_chat", "openai_chat", "gemini_generate"}
		}
	}
	for _, protocol := range candidates {
		candidate := p
		candidate.Protocol = protocol
		candidate, err = NormalizeProfile(candidate)
		if err != nil {
			return QuickProfile{}, nil, err
		}
		rows, status, err := candidate.fetchCatalog(ctx, client)
		if err != nil {
			if len(candidates) > 1 && (status == 404 || status == 405 || status == 200) {
				continue
			}
			return QuickProfile{}, nil, err
		}
		// A catch-all proxy may answer every URL with the same data[].
		// Only a native tags response can prove Ollama support.
		if p.Protocol == "auto" && protocol == "ollama_chat" && rows.Models == nil {
			continue
		}
		ids, detected := rows.ids(candidate)
		if p.Protocol == "auto" && detected != "" {
			candidate.Protocol = detected
			candidate, err = NormalizeProfile(candidate)
			if err != nil {
				return QuickProfile{}, nil, err
			}
		}
		if len(ids) > 0 {
			return candidate, ids, nil
		}
	}
	return QuickProfile{}, nil, errors.New("未发现可用模型，请手动选择协议并填写模型名")
}

type profileCatalog struct {
	Data   []struct{ ID, Type string } `json:"data"`
	Models []struct {
		Name, Model string
		Methods     []string `json:"supportedGenerationMethods"`
	} `json:"models"`
	More *bool `json:"has_more"`
}

func (p QuickProfile) fetchCatalog(ctx context.Context, client *http.Client) (profileCatalog, int, error) {
	var rows profileCatalog
	path := "/models"
	if p.Protocol == "ollama_chat" {
		path = "/tags"
	}
	req, err := http.NewRequestWithContext(ctx, "GET", p.prefix()+path, nil)
	if err != nil {
		return rows, 0, errors.New("无法解析模型目录地址")
	}
	req.Header.Set("Accept", "application/json")
	profileAuth(req, p.Protocol, p.APIKey)
	resp, err := client.Do(req)
	if err != nil {
		return rows, 0, profileError(ctx, 0, err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		return rows, resp.StatusCode, profileError(ctx, resp.StatusCode, nil)
	}
	const limit = 2 << 20
	data, err := io.ReadAll(io.LimitReader(resp.Body, limit+1))
	if err != nil || len(data) > limit || json.Unmarshal(data, &rows) != nil {
		return rows, 200, errors.New("无法解析模型列表，请手动填写模型名")
	}
	return rows, 200, nil
}

func (rows profileCatalog) ids(p QuickProfile) ([]string, string) {
	var ids []string
	add := func(id string) {
		if validModelID(id) && (p.APIKey == "" || !strings.Contains(id, p.APIKey)) {
			ids = append(ids, id)
		}
	}
	detected := ""
	if p.Protocol == "ollama_chat" && rows.Models != nil {
		for _, row := range rows.Models {
			if row.Model != "" {
				add(row.Model)
			} else {
				add(row.Name)
			}
		}
	} else if rows.Data == nil && (p.Protocol == "gemini_generate" || p.Protocol == "openai_chat" && len(rows.Models) > 0) {
		for _, row := range rows.Models {
			if row.Methods != nil && !slices.Contains(row.Methods, "generateContent") {
				continue
			}
			if strings.HasPrefix(row.Name, "models/") {
				detected = "gemini_generate"
				add(strings.TrimPrefix(row.Name, "models/"))
			}
		}
	} else {
		for _, row := range rows.Data {
			if row.Type == "model" && rows.More != nil {
				detected = "anthropic_messages"
			}
			add(row.ID)
		}
	}
	slices.Sort(ids)
	return slices.Compact(ids), detected
}
