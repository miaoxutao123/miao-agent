package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
	"time"

	"miao.local/gateway/internal/service"
)

// Only the gateway reads the vault. The native clients talk to a one-shot
// child via stdin, never via a model tool, URL parameter or command argument.
type vault struct {
	Active   string                 `json:"active"`
	Profiles []service.QuickProfile `json:"profiles"`
}

type setupRequest struct {
	Action   string          `json:"action"`
	Alias    string          `json:"alias"`
	Activate bool            `json:"activate"`
	Models   []string        `json:"models"`
	Profile  json.RawMessage `json:"profile"`
}

type setupReply struct {
	OK       bool             `json:"ok"`
	Message  string           `json:"message"`
	Active   string           `json:"active"`
	Profiles []map[string]any `json:"profiles"`
	Protocol string           `json:"protocol,omitempty"`
	BaseURL  string           `json:"base_url,omitempty"`
	Added    []string         `json:"added,omitempty"`
	Models   []string         `json:"models,omitempty"`
}

func profileFile(path string) (string, error) {
	if path != "" && path != "default" {
		return filepath.Abs(path)
	}
	dir := os.Getenv("LOCALAPPDATA")
	if dir == "" {
		var err error
		if dir, err = os.UserConfigDir(); err != nil {
			return "", errors.New("找不到用户配置目录")
		}
	}
	return filepath.Join(dir, "MiaoAgent", "gateway", "profiles.dat"), nil
}

func readVault(path string) (vault, error) {
	var v vault
	data, err := os.ReadFile(path)
	if errors.Is(err, os.ErrNotExist) {
		return v, nil
	}
	if err != nil {
		return v, errors.New("无法读取模型配置，请检查文件权限")
	}
	decoded, err := unprotect(data)
	if err != nil || json.Unmarshal(decoded, &v) != nil || (v.Active != "" && v.index(v.Active) < 0) {
		return vault{}, errors.New("无法解锁模型配置，请确认当前系统用户和配置文件")
	}
	return v, nil
}

func (v vault) store(path string) error {
	body, err := json.Marshal(v)
	if err != nil {
		return err
	}
	body, err = protect(body)
	if err != nil {
		return err
	}
	parent := filepath.Dir(path)
	if err = os.MkdirAll(parent, 0700); err != nil {
		return err
	}
	f, err := os.CreateTemp(parent, ".profiles-*")
	if err != nil {
		return err
	}
	defer os.Remove(f.Name())
	_, err = f.Write(body)
	if closeErr := f.Close(); err == nil {
		err = closeErr
	}
	if err != nil {
		return err
	}
	return os.Rename(f.Name(), path)
}

func (v vault) index(alias string) int {
	for i, p := range v.Profiles {
		if p.Alias == alias {
			return i
		}
	}
	return -1
}

func (v vault) reply(ok bool, message string) setupReply {
	out := setupReply{OK: ok, Message: message, Active: v.Active, Profiles: []map[string]any{}}
	for _, p := range v.Profiles {
		out.Profiles = append(out.Profiles, map[string]any{
			"alias": p.Alias, "base_url": p.BaseURL, "model": p.Model, "protocol": p.Protocol,
			"tools": p.Tools, "vision": p.Vision, "proxy": p.Proxy, "window_tokens": p.WindowTokens,
			"max_inflight": p.MaxInflight, "has_key": p.APIKey != "", "bridge": p.Bridge,
		})
	}
	return out
}

func (v vault) resolve(req setupRequest) (service.QuickProfile, error) {
	var p service.QuickProfile
	if len(req.Profile) == 0 {
		if i := v.index(req.Alias); i >= 0 && req.Action != "save" {
			return v.Profiles[i], nil
		}
		return p, errors.New("请选择模型连接")
	}
	var fields map[string]json.RawMessage
	if json.Unmarshal(req.Profile, &p) != nil || json.Unmarshal(req.Profile, &fields) != nil || fields == nil {
		return p, errors.New("模型配置格式有误")
	}
	p.Alias = strings.TrimSpace(p.Alias)
	i := v.index(p.Alias)
	_, provided := fields["api_key"]
	// A masked field can only reuse a key for the saved destination.
	reuse := !provided && i >= 0 && v.Profiles[i].APIKey != ""
	if reuse {
		p.APIKey = v.Profiles[i].APIKey
	}
	if req.Action != "save" && p.Alias == "" {
		p.Alias = "probe"
	}
	if req.Action == "add_models" && len(req.Models) > 0 {
		p.Model = req.Models[0]
	}
	if req.Action == "models" && strings.TrimSpace(p.Model) == "" {
		p.Model = "discover"
	}
	n, err := service.NormalizeProfile(p)
	if err != nil {
		return n, err
	}
	if reuse && !sameDestination(n, v.Profiles[i]) {
		return n, errors.New("地址、代理或协议已改变，请重新输入密钥，或明确清除密钥")
	}
	return n, nil
}

func setup(path string, input io.Reader) setupReply {
	v, err := readVault(path)
	if err != nil {
		return vault{}.reply(false, err.Error())
	}
	var req setupRequest
	dec := json.NewDecoder(io.LimitReader(input, 1<<20))
	dec.DisallowUnknownFields()
	if dec.Decode(&req) != nil {
		return v.reply(false, "配置请求无效")
	}
	message := ""
	var added []string
	switch req.Action {
	case "list":
		return v.reply(true, "")
	case "test", "models", "save", "add_models":
		p, err := v.resolve(req)
		if err != nil {
			return v.reply(false, err.Error())
		}
		ctx, cancel := context.WithTimeout(context.Background(), 35*time.Second)
		defer cancel()
		if req.Action == "add_models" {
			added, err = v.addModels(ctx, p, req.Models, req.Activate)
			if err != nil {
				return vault{}.reply(false, err.Error())
			}
			message = fmt.Sprintf("已添加 %d 个模型，已跳过重复项", len(added))
			break
		}
		if req.Action == "models" {
			resolved, items, err := service.DiscoverProfile(ctx, p)
			if err != nil {
				return v.reply(false, err.Error())
			}
			out := v.reply(true, "已获取模型列表")
			out.Models = items
			out.Protocol = resolved.Protocol
			out.BaseURL = resolved.BaseURL
			return out
		}
		if p.Protocol == "auto" {
			p, err = service.DetectProfile(ctx, p)
			if err != nil {
				return v.reply(false, err.Error())
			}
		}
		if req.Action == "test" {
			if err := service.ProbeProfile(ctx, p); err != nil {
				return v.reply(false, err.Error())
			}
			return v.reply(true, "连接成功，已收到模型回复")
		}
		if i := v.index(p.Alias); i >= 0 {
			v.Profiles[i] = p
		} else {
			v.Profiles = append(v.Profiles, p)
		}
		if req.Activate {
			v.Active = p.Alias
		}
		message = "模型连接已保存"
	case "activate", "delete":
		i := v.index(req.Alias)
		if i < 0 {
			return v.reply(false, "找不到此模型连接")
		}
		if req.Action == "activate" {
			v.Active = req.Alias
			message = "已设为默认模型"
		} else {
			v.Profiles = append(v.Profiles[:i], v.Profiles[i+1:]...)
			if v.Active == req.Alias {
				v.Active = ""
			}
			message = "模型连接已移除"
		}
	case "disable":
		v.Active = ""
		message = "已取消默认连接"
	default:
		return v.reply(false, "不支持的配置操作")
	}
	if err := v.store(path); err != nil {
		return vault{}.reply(false, "无法保存模型配置，请检查用户目录权限")
	}
	out := v.reply(true, message+"，重启后生效")
	out.Added = added
	return out
}
