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

// Only a normalized profile can reach this point. Ignore inherited proxy
// settings and never forward a credential or prompt through a redirect.
func (p QuickProfile) client() *http.Client {
	transport := http.DefaultTransport.(*http.Transport).Clone()
	transport.Proxy = nil
	if p.Proxy != "" {
		endpoint, _ := url.Parse(p.Proxy)
		transport.Proxy = http.ProxyURL(endpoint)
	}
	return &http.Client{Transport: transport, CheckRedirect: func(*http.Request, []*http.Request) error {
		return http.ErrUseLastResponse
	}}
}

func (p QuickProfile) adapter(client *http.Client, throttle func(time.Time)) Adapter {
	chat := Chat{client: client, url: p.prefix() + p.suffix(), model: p.Model, token: p.APIKey, throttle: throttle}
	if p.Protocol == "openai_responses" {
		return &Responses{Chat: chat}
	}
	return chat
}

// Keep the HTTP status for diagnosis, never an upstream response body,
// credential, or transport error containing request URLs.
type probeTransport struct {
	base   http.RoundTripper
	status int
}

func (t *probeTransport) RoundTrip(req *http.Request) (*http.Response, error) {
	resp, err := t.base.RoundTrip(req)
	if resp != nil {
		t.status = resp.StatusCode
	}
	return resp, err
}

func profileError(ctx context.Context, status int, err error) error {
	var wire net.Error
	switch {
	case ctx.Err() == context.Canceled:
		return errors.New("连接测试已取消")
	case ctx.Err() == context.DeadlineExceeded || errors.As(err, &wire) && wire.Timeout():
		return errors.New("连接超时，请检查地址、代理或模型状态")
	case status == 401 || status == 403:
		return errors.New("鉴权失败，请检查 API 密钥和模型权限")
	case status == 402:
		return errors.New("服务余额或配额不足")
	case status == 404 || status == 405:
		return errors.New("未找到接口或模型，请检查 API Base、协议和模型名")
	case status == 407:
		return errors.New("代理需要身份验证")
	case status == 429:
		return errors.New("服务限流，请稍后再试")
	case status >= 300 && status < 400:
		return errors.New("接口返回重定向，请填写最终 API Base")
	case status >= 500:
		return errors.New("上游服务暂时不可用")
	case status >= 400:
		return errors.New("服务拒绝请求，请检查模型名和所选协议")
	case status == 0:
		return errors.New("无法连接服务，请检查地址、证书或代理")
	}
	return errors.New("未收到完整有效的响应，请检查协议和流式输出支持")
}

// ProbeProfile performs one real, bounded streaming call with a fixed prompt.
// It returns only a status, even if a provider reflects input or secrets.
func ProbeProfile(ctx context.Context, p QuickProfile) error {
	if strings.TrimSpace(p.Alias) == "" {
		p.Alias = "probe"
	}
	p, err := NormalizeProfile(p)
	if err != nil {
		return err
	}
	ctx, cancel := context.WithTimeout(ctx, 60*time.Second)
	defer cancel()
	client := p.client()
	transport := &probeTransport{base: client.Transport}
	defer client.Transport.(*http.Transport).CloseIdleConnections()
	client.Transport = transport
	q := Request{Messages: []Message{{Role: "user", Content: "Reply only with OK."}}, MaxTokens: 128}
	answer, err := p.adapter(client, nil).Generate(ctx, q, func(string, any) error { return nil })
	if err != nil || strings.TrimSpace(answer.Message.Content) == "" || len(answer.Message.Calls) > 0 {
		return profileError(ctx, transport.status, err)
	}
	return nil
}

// DiscoverModels calls only the configured API prefix. Providers need not
// support this operation: manual model entry remains available.
func DiscoverModels(ctx context.Context, p QuickProfile) ([]string, error) {
	if strings.TrimSpace(p.Alias) == "" {
		p.Alias = "discovery"
	}
	if strings.TrimSpace(p.Model) == "" {
		p.Model = "discovery"
	}
	p, err := NormalizeProfile(p)
	if err != nil {
		return nil, err
	}
	ctx, cancel := context.WithTimeout(ctx, 20*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, "GET", p.prefix()+"/models", nil)
	if err != nil {
		return nil, errors.New("无法解析模型目录地址")
	}
	req.Header.Set("Accept", "application/json")
	if p.APIKey != "" {
		req.Header.Set("Authorization", "Bearer "+p.APIKey)
	}
	client := p.client()
	defer client.CloseIdleConnections()
	resp, err := client.Do(req)
	if err != nil {
		return nil, profileError(ctx, 0, err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		return nil, profileError(ctx, resp.StatusCode, nil)
	}
	const limit = 2 << 20
	data, err := io.ReadAll(io.LimitReader(resp.Body, limit+1))
	var list struct {
		Data []struct {
			ID string `json:"id"`
		} `json:"data"`
	}
	if err != nil || len(data) > limit || json.Unmarshal(data, &list) != nil || list.Data == nil {
		return nil, errors.New("无法解析模型列表，请手动填写模型名")
	}
	seen := map[string]bool{}
	var ids []string
	for _, item := range list.Data {
		id := item.ID
		if !validModelID(id) || seen[id] || p.APIKey != "" && strings.Contains(id, p.APIKey) {
			continue
		}
		seen[id] = true
		ids = append(ids, id)
	}
	if len(ids) == 0 {
		return nil, errors.New("未发现可用模型，请手动填写模型名")
	}
	slices.Sort(ids)
	return ids, nil
}
