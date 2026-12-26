package main

import (
	"context"
	"errors"
	"fmt"
	"reflect"
	"regexp"
	"strings"

	"miao.local/gateway/internal/service"
)

func sameDestination(a, b service.QuickProfile) bool {
	return a.BaseURL == b.BaseURL && a.Proxy == b.Proxy && a.Protocol == b.Protocol && reflect.DeepEqual(a.Bridge, b.Bridge)
}

var aliasInvalid = regexp.MustCompile("[^A-Za-z0-9_.-]+")

func (v vault) freeAlias(model string) string {
	name := strings.Trim(aliasInvalid.ReplaceAllString(model, "-"), "-_.")
	if name == "" {
		name = "model"
	}
	if len(name) > 59 {
		name = name[:59]
	}
	for n := 1; ; n++ {
		alias := name
		if n > 1 {
			alias = fmt.Sprintf("%s-%d", name, n)
		}
		if v.index(alias) < 0 {
			return alias
		}
	}
}

// Validate the entire selection before storing a new snapshot. Repeating
// a selection reuses the existing model rather than inventing duplicates.
func (v *vault) addModels(ctx context.Context, p service.QuickProfile, ids []string, activate bool) ([]string, error) {
	if len(ids) == 0 {
		return nil, errors.New("请至少选择一个模型")
	}
	if p.Protocol == "auto" {
		resolved, err := service.DetectProfile(ctx, p)
		if err != nil {
			return nil, err
		}
		p = resolved
	}
	seen := map[string]bool{}
	var added []string
	first := ""
	for _, id := range ids {
		id = strings.TrimSpace(id)
		if seen[id] {
			continue
		}
		seen[id] = true
		alias := ""
		for _, q := range v.Profiles {
			if q.Model == id && sameDestination(p, q) && p.APIKey == q.APIKey {
				alias = q.Alias
				break
			}
		}
		if alias == "" {
			q := p
			q.Model = id
			q.Alias = v.freeAlias(id)
			candidate, err := service.NormalizeProfile(q)
			if err != nil {
				return nil, err
			}
			v.Profiles = append(v.Profiles, candidate)
			added = append(added, candidate.Alias)
			alias = candidate.Alias
		}
		if first == "" {
			first = alias
		}
	}
	if activate {
		v.Active = first
	}
	return added, nil
}
