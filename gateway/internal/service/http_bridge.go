package service

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"time"
)

// HTTPBridge maps a text-generation JSON API to the gateway without running
// plugin code. Placeholders replace whole JSON values, never raw JSON text.
type HTTPBridge struct {
	Path        string `json:"path"`
	Header      string `json:"auth_header"`
	Prefix      string `json:"auth_prefix"`
	Body        string `json:"body"`
	Result      string `json:"result_path"`
	ModelsPath  string `json:"models_path"`
	ModelsField string `json:"models_field"`
}

var bridgeHeader = regexp.MustCompile("^[A-Za-z][A-Za-z0-9_-]{0,63}$")
var bridgePrefix = regexp.MustCompile("^[ -~]{0,64}$")

func bridgeTemplate(raw string) (any, bool) {
	if len(raw) > 1<<20 || !json.Valid([]byte(raw)) {
		return nil, false
	}
	decoder := json.NewDecoder(strings.NewReader(raw))
	decoder.UseNumber()
	var value any
	if decoder.Decode(&value) != nil {
		return nil, false
	}
	switch value.(type) {
	case map[string]any, []any:
		return value, true
	}
	return nil, false
}

// Visit decoded values, not quoted fragments. A marker in a key or a
// longer string does not supply the user's prompt to the model.
func bridgeHasInput(value any) bool {
	switch v := value.(type) {
	case string:
		return v == "$prompt" || v == "$messages"
	case map[string]any:
		for _, child := range v {
			if bridgeHasInput(child) {
				return true
			}
		}
	case []any:
		for _, child := range v {
			if bridgeHasInput(child) {
				return true
			}
		}
	}
	return false
}

func validateBridge(p QuickProfile) error {
	b := p.Bridge
	if b == nil || b.Path == "" || b.Result == "" || (b.ModelsPath != "" && b.ModelsField == "") {
		return errors.New("请填写自定义请求路径、JSON 模板和返回文本位置")
	}
	if p.Tools || p.Vision {
		return errors.New("自定义 JSON 模板仅支持文本对话，请关闭工具和图像选项")
	}
	for _, field := range []string{b.Result, b.ModelsField} {
		if field == "" {
			continue
		}
		if len(field) > 1024 || strings.Count(field, ".") > 63 {
			return errors.New("返回字段路径过长")
		}
		for _, step := range strings.Split(field, ".") {
			if strings.TrimSpace(step) == "" {
				return errors.New("请检查返回字段路径")
			}
		}
	}
	for _, path := range []string{b.Path, b.ModelsPath} {
		if path == "" {
			continue
		}
		u, err := url.Parse(path)
		if err != nil || u.IsAbs() || !strings.HasPrefix(path, "/") || strings.ContainsAny(path, "\\?#%") || strings.Contains(path, "//") || u.EscapedPath() != path || excludedModel.MatchString(path) {
			return errors.New("接口路径须以单个 / 开头并使用同一服务地址")
		}
		for _, part := range strings.Split(path, "/") {
			if part == ".." || part == "." {
				return errors.New("请填写规范的接口路径")
			}
		}
	}
	if b.Header != "" || p.APIKey != "" {
		if !bridgeHeader.MatchString(b.Header) || !bridgePrefix.MatchString(b.Prefix) {
			return errors.New("请检查密钥请求头名称与前缀")
		}
		switch strings.ReplaceAll(strings.ToLower(b.Header), "_", "-") {
		case "host", "cookie", "connection", "transfer-encoding", "content-type", "content-length", "proxy-authorization", "upgrade", "accept", "location", "te", "trailer", "expect", "referer", "user-agent", "accept-encoding", "forwarded", "x-forwarded-host", "proxy-connection":
			return errors.New("该请求头不能用于 API Key")
		}
	}
	object, valid := bridgeTemplate(b.Body)
	if !valid || !bridgeHasInput(object) {
		return errors.New("JSON 对象或数组中需要使用 \"$messages\" 或 \"$prompt\" 作为完整字段值")
	}
	if p.APIKey != "" && len(p.APIKey) >= 6 {
		for _, field := range []string{b.Path, b.ModelsPath, b.Body, b.Header, b.Prefix, b.Result, b.ModelsField} {
			if strings.Contains(field, p.APIKey) {
				return errors.New("请只在 API Key 栏填写密钥")
			}
		}
	}
	return nil
}

type bridgeAdapter struct {
	p        QuickProfile
	client   *http.Client
	throttle func(time.Time)
}

func (p QuickProfile) customAdapter(c *http.Client, throttle func(time.Time)) Adapter {
	return &bridgeAdapter{p, c, throttle}
}
func (a *bridgeAdapter) endpointURL() string { return a.p.BaseURL + a.p.Bridge.Path }

func replaceJSON(v any, vars map[string]any) any {
	switch item := v.(type) {
	case string:
		if x, ok := vars[item]; ok {
			return x
		}
	case map[string]any:
		for k, child := range item {
			item[k] = replaceJSON(child, vars)
		}
	case []any:
		for i, child := range item {
			item[i] = replaceJSON(child, vars)
		}
	}
	return v
}

func (a *bridgeAdapter) body(q Request) []byte {
	object, ok := bridgeTemplate(a.p.Bridge.Body)
	if !ok || len(q.Tools) > 0 {
		return nil
	}
	prompt := ""
	messages := make([]Message, 0, len(q.Messages))
	for _, m := range q.Messages {
		if len(m.Calls) != 0 || m.CallID != "" || m.Role == "tool" {
			return nil
		}
		if len(m.Parts) != 0 {
			var text strings.Builder
			for _, part := range m.Parts {
				if part.Type != "text" {
					return nil
				}
				text.WriteString(part.Text)
			}
			m.Content, m.Parts = text.String(), nil
		}
		messages = append(messages, m)
		if m.Role == "user" {
			prompt = m.Content
		}
	}
	payload, _ := json.Marshal(replaceJSON(object, map[string]any{
		"$model": a.p.Model, "$messages": messages, "$prompt": prompt, "$max_tokens": q.MaxTokens,
	}))
	return payload
}

// Numeric segments index arrays. A wildcard collects values across the
// model list, e.g. data.*.id, without evaluating user-supplied expressions.
func bridgeStrings(obj any, path string) []string {
	nodes := []any{obj}
	for _, field := range strings.Split(path, ".") {
		var next []any
		for _, value := range nodes {
			switch v := value.(type) {
			case map[string]any:
				if x, ok := v[field]; ok {
					next = append(next, x)
				}
			case []any:
				if field == "*" {
					next = append(next, v...)
				} else if i, err := strconv.Atoi(field); err == nil && i >= 0 && i < len(v) {
					next = append(next, v[i])
				}
			}
		}
		nodes = next
	}
	var items []string
	for _, value := range nodes {
		if s, ok := value.(string); ok && strings.TrimSpace(s) != "" {
			items = append(items, s)
		}
	}
	return items
}

func (p QuickProfile) bridgeRequest(ctx context.Context, client *http.Client, path string, data []byte, throttle func(time.Time)) (any, error) {
	method := http.MethodGet
	if data != nil {
		method = http.MethodPost
	}
	req, err := http.NewRequestWithContext(ctx, method, p.BaseURL+path, bytes.NewReader(data))
	if err != nil {
		return nil, errors.New("无法建立自定义请求")
	}
	req.Header.Set("Accept", "application/json")
	if data != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	if p.APIKey != "" {
		req.Header.Set(p.Bridge.Header, p.Bridge.Prefix+p.APIKey)
	}
	resp, err := client.Do(req)
	if err != nil {
		return nil, profileError(ctx, 0, err)
	}
	defer resp.Body.Close()
	if resp.StatusCode/100 != 2 || resp.StatusCode == http.StatusPartialContent || resp.StatusCode == http.StatusAccepted {
		if resp.StatusCode == 429 && throttle != nil {
			throttle(time.Now().Add(30 * time.Second))
		}
		if data != nil {
			switch resp.StatusCode {
			case 400, 401, 403, 404, 405, 413, 422, 429:
				return nil, errRejected
			}
		}
		return nil, profileError(ctx, resp.StatusCode, errRejected)
	}
	const maxReply = 4 << 20
	raw, err := io.ReadAll(io.LimitReader(resp.Body, maxReply+1))
	var v any
	if err != nil || len(raw) > maxReply || json.Unmarshal(raw, &v) != nil {
		return nil, errIncomplete
	}
	if obj, ok := v.(map[string]any); ok && obj["error"] != nil && obj["error"] != false && obj["error"] != "" {
		return nil, errIncomplete
	}
	return v, nil
}
func (a *bridgeAdapter) Generate(ctx context.Context, q Request, emit Emit) (Answer, error) {
	body := a.body(q)
	if body == nil {
		return Answer{}, errRejected
	}
	obj, err := a.p.bridgeRequest(ctx, a.client, a.p.Bridge.Path, body, a.throttle)
	if err != nil {
		return Answer{}, err
	}
	values := bridgeStrings(obj, a.p.Bridge.Result)
	if len(values) == 0 {
		return Answer{}, errIncomplete
	}
	text := strings.Join(values, "")
	if a.p.APIKey != "" && strings.Contains(text, a.p.APIKey) {
		return Answer{}, errIncomplete
	}
	if err := emit("text_delta", text); err != nil {
		return Answer{}, err
	}
	return Answer{Message: Message{Role: "assistant", Content: text}}, nil
}
func (p QuickProfile) customModels(ctx context.Context) ([]string, error) {
	if p.Bridge == nil || p.Bridge.ModelsPath == "" {
		return nil, errors.New("未配置模型列表接口，可直接填写模型名称")
	}
	c := p.client()
	defer c.CloseIdleConnections()
	v, err := p.bridgeRequest(ctx, c, p.Bridge.ModelsPath, nil, nil)
	if err != nil {
		if errors.Is(err, errIncomplete) {
			return nil, errors.New("无法解析自定义模型目录响应")
		}
		return nil, err
	}
	var models []string
	seen := map[string]bool{}
	for _, id := range bridgeStrings(v, p.Bridge.ModelsField) {
		if validModelID(id) && !seen[id] && (p.APIKey == "" || !strings.Contains(id, p.APIKey)) {
			models = append(models, id)
			seen[id] = true
		}
	}
	if len(models) == 0 {
		return nil, errors.New("未找到可用模型，请检查列表字段路径或手动填写")
	}
	return models, nil
}
