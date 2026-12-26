package service

import (
	"encoding/json"
	"math"
	"slices"
	"strings"
)

// Integer prices and token counts are bounded to int32. Their two products
// and the round-up fit in int64. Round once per request, not per token.
func (p Price) charge(input, output int64) *int64 {
	micros := (input*int64(p.Input) + output*int64(p.Output) + 999999) / 1000000
	return &micros
}

func tokens(raw []byte) (int64, int64, bool) {
	var u struct {
		Prompt     *int32 `json:"prompt_tokens"`
		Completion *int32 `json:"completion_tokens"`
		Input      *int32 `json:"input_tokens"`
		Output     *int32 `json:"output_tokens"`
	}
	if json.Unmarshal(raw, &u) != nil {
		return 0, 0, false
	}
	if u.Prompt == nil && u.Completion == nil {
		u.Prompt, u.Completion = u.Input, u.Output
	}
	if u.Prompt == nil || u.Completion == nil || *u.Prompt < 1 || *u.Completion < 0 {
		return 0, 0, false
	}
	return int64(*u.Prompt), int64(*u.Completion), true
}

// Called under the same mutex as registration and settlement. A missing
// historical quote does not imply a free request when a cap is enabled.
func (s *Server) reserve(q Request, model string, m measurement) (*int64, string, error) {
	limit := s.cfg.Budgets[q.Project]
	price := s.cfg.Models[model].Price
	var hold *int64
	q.Selector = "model:" + model
	// Retrieval carries its own validated, immutable estimate. Never reuse a
	// generation preflight, or charge output tokens for scores and vectors.
	if q.operation == "image_generation" {
		hold = s.cfg.Models[model].ImagePrice
	} else if q.operation == "embedding" || q.operation == "rerank" {
		if window := s.cfg.Models[model].Window; window > 0 && q.retrievalBytes > window {
			return nil, "input_too_large", nil
		}
		if price != nil && q.retrievalBytes > 0 && q.retrievalBytes <= math.MaxInt32 {
			hold = price.charge(int64(q.retrievalBytes), 0)
		}
	} else {
		measured := (price != nil || q.mediaInput) && m.input > 0 && m.input <= math.MaxInt32 && m.fingerprint == digest(q)
		if price != nil && measured {
			hold = price.charge(int64(m.input), int64(q.MaxTokens))
		}
		if q.mediaInput && (measured || limit == 0) {
			config := s.cfg.Models[model]
			window := config.Window
			if m.model == model && m.window > 0 && (window == 0 || m.window < window) {
				window = m.window
			}
			if window > 0 {
				// A direct submit has no trusted text count. Enforce known
				// dimensions and output allowance without calling the provider.
				input := max(1, q.imageEstimate)
				if measured {
					input = m.input
				} else if config.TokenCounter == "byte_estimate" {
					input = s.byteEstimate(q, model)
				}
				if input < 1 || input > window-q.MaxTokens {
					return nil, "input_too_large", nil
				}
			}
		}
	}
	if limit == 0 {
		return hold, "", nil
	}
	if hold == nil {
		return nil, "context_required", nil
	}
	var used, unresolved int64
	err := s.db.QueryRow(`SELECT COALESCE(SUM(COALESCE(cost_micros,reserved_micros)),0),
          count(*)-count(COALESCE(cost_micros,reserved_micros))
          FROM requests WHERE project=? AND state!='rejected'`, q.Project).Scan(&used, &unresolved)
	if err != nil {
		return nil, "", err
	}
	if unresolved > 0 {
		return nil, "budget_unresolved", nil
	}
	if *hold > limit-used {
		return nil, "budget_exceeded", nil
	}
	return hold, "", nil
}

type usageReport struct {
	Project  string        `json:"project"`
	Budget   *int64        `json:"budget_micros"`
	Spent    int64         `json:"spent_micros"`
	Reserved int64         `json:"reserved_micros"`
	Models   []*modelUsage `json:"models"`
}

type modelUsage struct {
	Model     string `json:"model"`
	Requests  int    `json:"requests"`
	Completed int    `json:"completed"`
	Metered   int    `json:"metered"`
	Unmetered int    `json:"unmetered"`
	Unknown   int    `json:"unknown"`
	Input     int64  `json:"input_tokens"`
	Output    int64  `json:"output_tokens"`
	Cost      *int64 `json:"cost_micros"`
	Reserved  int64  `json:"reserved_micros"`
}

func (s *Server) usage(project string) (usageReport, error) {
	report := usageReport{Project: project}
	if limit, ok := s.cfg.Budgets[project]; ok {
		report.Budget = &limit
	}
	models := map[string]*modelUsage{}
	add := func(alias string) *modelUsage {
		if models[alias] == nil {
			models[alias] = &modelUsage{Model: alias}
			report.Models = append(report.Models, models[alias])
		}
		return models[alias]
	}
	for _, alias := range s.cfg.Projects[project] {
		add(alias)
	}
	rows, err := s.db.Query(`SELECT model,state,usage,cost_micros,COALESCE(reserved_micros,0)
            FROM requests WHERE project=?`, project)
	if err != nil {
		return report, err
	}
	defer rows.Close()
	for rows.Next() {
		var alias, state string
		var raw []byte
		var cost *int64
		var hold int64
		if err := rows.Scan(&alias, &state, &raw, &cost, &hold); err != nil {
			return report, err
		}
		m := add(alias)
		m.Requests++
		m.Reserved += hold
		report.Reserved += hold
		switch state {
		case "rejected", "running":
			continue
		case "completed":
			m.Completed++
		default:
			m.Unknown++
		}
		if in, out, ok := tokens(raw); ok && state == "completed" {
			m.Metered++
			m.Input += in
			m.Output += out
		} else {
			m.Unmetered++
		}
		if cost != nil {
			if m.Cost == nil {
				m.Cost = new(int64)
			}
			*m.Cost += *cost
			report.Spent += *cost
		}
	}
	slices.SortFunc(report.Models, func(a, b *modelUsage) int { return strings.Compare(a.Model, b.Model) })
	return report, rows.Err()
}
