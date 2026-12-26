package service

import (
	"context"
	"database/sql"
	"slices"
	"time"
)

// Wait only before the ledger accepts a request. Generation is never retried.
type ticket struct {
	k             key
	request       Request
	fp            string
	rank          time.Time
	ctx           context.Context
	cancel        context.CancelFunc
	ready         chan struct{}
	model, reason string
	err           error
}

func (s *Server) queued(project, alias string) int {
	n := 0
	for _, t := range s.queue {
		if t.k.project == project {
			if name, _ := s.route(t.k, t.request); name == alias {
				n++
			}
		}
	}
	return n
}

// Called with mu held. A saturated model must not stall requests for idle models.
// Priority advances the FIFO time by a bounded amount, preventing starvation.
func (s *Server) dispatchLocked() {
	for len(s.cancel) < s.cfg.MaxInflight {
		best := -1
		for i, t := range s.queue {
			name, _ := s.route(t.k, t.request)
			if t.ctx.Err() == nil && s.inflight[name] < s.cfg.limit(name) && (best < 0 || t.rank.Before(s.queue[best].rank)) {
				best = i
			}
		}
		if best < 0 {
			return
		}
		next := s.queue[best]
		s.queue = slices.Delete(s.queue, best, best+1)
		next.model, next.reason, next.err = s.admitLocked(next.k, next.request, next.fp, next.cancel)
		close(next.ready)
	}
}

func (s *Server) acquire(ctx context.Context, k key, q Request, fp string, cancel context.CancelFunc, priority string) (string, string, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	for _, t := range s.queue {
		if t.k == k {
			return "", "busy", nil
		}
	}
	model, reason, err := s.admitLocked(k, q, fp, cancel)
	if reason != "busy" || len(s.queue) >= s.cfg.MaxQueue || s.cancel[k] != nil {
		return model, reason, err
	}
	// A finished request needs no generation slot. Let infer return its
	// existing state or fingerprint conflict without occupying the queue.
	if _, _, err := s.lookup(k); err != sql.ErrNoRows {
		return "", "", err
	}
	rank := time.Now()
	switch priority {
	case "review":
		rank = rank.Add(-4 * time.Second)
	case "interactive":
		rank = rank.Add(-2 * time.Second)
	}
	t := &ticket{k: k, request: q, fp: fp, ctx: ctx, cancel: cancel, rank: rank, ready: make(chan struct{})}
	s.queue = append(s.queue, t)
	s.mu.Unlock()
	select {
	case <-t.ready:
	case <-ctx.Done():
	}
	s.mu.Lock()
	// A simultaneous grant wins: the caller must release its slot even on cancellation.
	if i := slices.Index(s.queue, t); i >= 0 {
		s.queue = slices.Delete(s.queue, i, i+1)
		return "", "queue_cancelled", nil
	}
	return t.model, t.reason, t.err
}

func (s *Server) release(k key, model string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	delete(s.cancel, k)
	s.inflight[model]--
	s.dispatchLocked()
}
