package service

import (
	"errors"
	"maps"
	"net"
	"net/url"
	"regexp"
	"slices"
	"strconv"
	"strings"
)

// QuickProfile is a private connection record, never a public API response.
type QuickProfile struct {
	Alias        string `json:"alias"`
	BaseURL      string `json:"base_url"`
	Model        string `json:"model"`
	Protocol     string `json:"protocol"`
	APIKey       string `json:"api_key,omitempty"`
	Tools        bool   `json:"tools"`
	Vision       bool   `json:"vision"`
	Proxy        string `json:"proxy"`
	WindowTokens int    `json:"window_tokens"`
	MaxInflight  int    `json:"max_inflight"`
}

var (
	profileAlias  = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$`)
	profileModel  = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9_.:+/@-]{0,255}$`)
	profileHost   = regexp.MustCompile(`^[a-z0-9][a-z0-9.-]*$`)
	excludedModel = regexp.MustCompile(`(?i)(^|[/.:_-])(anthropic|claude)($|[/.0-9:_-])`)
	keyCharacters = regexp.MustCompile(`^[!-~]+$`)
)

func validModelID(id string) bool {
	return profileModel.MatchString(id) && !strings.Contains(id, "..") &&
		!strings.Contains(id, "//") && !strings.HasSuffix(id, "/") && !excludedModel.MatchString(id)
}

func profileURL(raw string, proxy bool) (*url.URL, bool) {
	u, err := url.Parse(raw)
	if err != nil || len(raw) > 2048 || u.Hostname() == "" || u.User != nil ||
		strings.ContainsAny(raw, "?#\\%") || strings.HasSuffix(u.Host, ":") {
		return nil, false
	}
	host := strings.TrimSuffix(strings.ToLower(u.Hostname()), ".")
	if host == "localhost" {
		host = "127.0.0.1"
	}
	ip := net.ParseIP(host)
	local := ip.IsLoopback()
	if ip == nil && (!profileHost.MatchString(host) || strings.Contains(host, "..") ||
		host == "anthropic.com" || strings.HasSuffix(host, ".anthropic.com")) {
		return nil, false
	}
	port := u.Port()
	if port != "" {
		n, err := strconv.ParseUint(port, 10, 16)
		if err != nil || n == 0 {
			return nil, false
		}
	}
	u.Host = host
	if port != "" {
		u.Host = net.JoinHostPort(host, port)
	} else if strings.Contains(host, ":") {
		u.Host = "[" + host + "]"
	}
	u.Path = strings.TrimRight(u.Path, "/")
	if proxy {
		if !local || port == "" || u.Path != "" || u.Scheme != "http" && u.Scheme != "socks5" {
			return nil, false
		}
	} else {
		if u.Scheme != "https" && !(local && u.Scheme == "http") || u.EscapedPath() != u.Path ||
			strings.Contains(u.Path, "//") || excludedModel.MatchString(u.Path) {
			return nil, false
		}
		for _, part := range strings.Split(u.Path, "/") {
			if part == "." || part == ".." {
				return nil, false
			}
		}
	}
	return u, local
}

func (p QuickProfile) suffix() string {
	if p.Protocol == "openai_responses" {
		return "/responses"
	}
	return "/chat/completions"
}

func (p QuickProfile) prefix() string {
	return strings.TrimSuffix(p.BaseURL, p.suffix())
}

func NormalizeProfile(p QuickProfile) (QuickProfile, error) {
	p.Alias = strings.TrimSpace(p.Alias)
	p.Model = strings.TrimSpace(p.Model)
	p.APIKey = strings.TrimSpace(p.APIKey)
	p.Protocol = strings.TrimSpace(p.Protocol)
	p.Proxy = strings.TrimSpace(p.Proxy)
	if !profileAlias.MatchString(p.Alias) || p.Alias == googleEmbeddingAlias || p.Alias == geminiAlias {
		return QuickProfile{}, errors.New("请使用 1 至 64 位有效别名，首位为英文字母或数字")
	}
	if !validModelID(p.Model) {
		return QuickProfile{}, errors.New("模型名称无效，暂不支持 Anthropic 模型")
	}
	base, local := profileURL(strings.TrimSpace(p.BaseURL), false)
	if base == nil {
		return QuickProfile{}, errors.New("API Base 无效，远程地址须使用 HTTPS，不能包含账号、查询或片段")
	}
	if p.APIKey == "" && !local {
		return QuickProfile{}, errors.New("远程服务需要 API 密钥")
	}
	if p.APIKey != "" && (len(p.APIKey) > 8192 || !keyCharacters.MatchString(p.APIKey) || strings.HasPrefix(p.APIKey, "sk-ant-")) {
		return QuickProfile{}, errors.New("请检查 API 密钥，勿附带 Bearer 前缀")
	}
	if p.Proxy != "" {
		proxy, ok := profileURL(p.Proxy, true)
		if !ok {
			return QuickProfile{}, errors.New("代理须为本机 HTTP 或 SOCKS5 地址并指定端口")
		}
		p.Proxy = proxy.String()
	}
	if p.Protocol == "" {
		p.Protocol = "openai_chat"
		if strings.HasSuffix(base.Path, "/responses") {
			p.Protocol = "openai_responses"
		}
	}
	if p.Protocol != "openai_chat" && p.Protocol != "openai_responses" {
		return QuickProfile{}, errors.New("请选择 Chat Completions 或 Responses 协议")
	}
	if base.Path == "" {
		base.Path = "/v1"
	} else if strings.HasSuffix(base.Path, "/responses") || strings.HasSuffix(base.Path, "/chat/completions") {
		if !strings.HasSuffix(base.Path, p.suffix()) {
			return QuickProfile{}, errors.New("完整接口路径与所选协议不匹配")
		}
		// A versionless full endpoint must stay distinguishable from a bare host.
		if base.Path != p.suffix() {
			base.Path = strings.TrimSuffix(base.Path, p.suffix())
		}
	}
	p.BaseURL = base.String()
	if p.WindowTokens == 0 {
		p.WindowTokens = 65536
	}
	if p.MaxInflight == 0 {
		p.MaxInflight = 1
	}
	if p.WindowTokens < 1024 || p.WindowTokens > 2097152 {
		return QuickProfile{}, errors.New("上下文窗口须在 1024 至 2097152 之间")
	}
	if p.MaxInflight < 1 || p.MaxInflight > 32 {
		return QuickProfile{}, errors.New("单模型并发须在 1 至 32 之间")
	}
	return p, nil
}

// ApplyProfiles updates only the agent project's generation routes. Prepare
// detached maps so an error never partially changes the live configuration.
func ApplyProfiles(c *Config, profiles []QuickProfile, active string) error {
	if c == nil || c.Clients["agent"].Project == "" || len(profiles) == 0 {
		return errors.New("缺少项目或可用连接")
	}
	project := c.Clients["agent"].Project
	if c.Budgets[project] != 0 {
		return errors.New("项目已设置费用上限，请在原配置中保留模型计价规则")
	}
	models := map[string]Model{}
	maps.Copy(models, c.Models)
	shared := map[string]bool{}
	for name, aliases := range c.Projects {
		if name != project {
			for _, alias := range aliases {
				shared[alias] = true
			}
		}
	}
	var retained []string
	for _, alias := range c.Projects[project] {
		if models[alias].operation() != "generation" {
			retained = append(retained, alias)
		} else if !shared[alias] {
			delete(models, alias)
		}
	}
	active = strings.TrimSpace(active)
	aliases := make([]string, 0, len(profiles))
	for _, raw := range profiles {
		p, err := NormalizeProfile(raw)
		if err != nil {
			return err
		}
		if shared[p.Alias] || models[p.Alias].operation() != "generation" || slices.Contains(aliases, p.Alias) {
			return errors.New("连接别名重复或已被其他服务使用")
		}
		if active == "" {
			active = p.Alias
		}
		aliases = append(aliases, p.Alias)
		m := Model{Protocol: p.Protocol, Tools: p.Tools, Window: p.WindowTokens, MaxInflight: p.MaxInflight,
			TokenCounter: "byte_estimate", Modalities: []string{"text"}, profile: &p}
		if p.Vision {
			m.Modalities = append(m.Modalities, "image")
		}
		models[p.Alias] = m
	}
	if !slices.Contains(aliases, active) {
		return errors.New("找不到选中的默认连接")
	}
	projects, roles := map[string][]string{}, map[string][]string{}
	maps.Copy(projects, c.Projects)
	maps.Copy(roles, c.Roles)
	projects[project] = append(aliases, retained...)
	for _, role := range []string{"main", "code", "review", "fast"} {
		roles[role] = []string{active}
	}
	c.Models, c.Projects, c.Roles = models, projects, roles
	return nil
}
