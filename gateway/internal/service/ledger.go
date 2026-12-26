package service

import (
	"database/sql"
	"encoding/json"
	_ "modernc.org/sqlite"
)

// A single process owns the ledger file. Never infer completion from a missing stream.
func openLedger(path string) (*sql.DB, error) {
	db, err := sql.Open("sqlite", path)
	if err != nil {
		return nil, err
	}
	db.SetMaxOpenConns(1)
	_, err = db.Exec(`PRAGMA journal_mode=WAL;
 PRAGMA synchronous=FULL;
 CREATE TABLE IF NOT EXISTS requests(
  client TEXT NOT NULL, project TEXT NOT NULL, id TEXT NOT NULL,
  fingerprint TEXT NOT NULL, model TEXT NOT NULL, state TEXT NOT NULL, usage TEXT,
  created_at INTEGER NOT NULL DEFAULT (unixepoch()), reserved_micros INTEGER, cost_micros INTEGER,
  PRIMARY KEY(client,project,id));
 CREATE INDEX IF NOT EXISTS requests_project ON requests(project,model);
 UPDATE requests SET state='unknown' WHERE state='running';`)
	// Older ledgers keep their original receipts. No retroactive prices.
	for _, column := range []string{"reserved_micros", "cost_micros"} {
		if err != nil {
			break
		}
		var n int
		err = db.QueryRow("SELECT count(*) FROM pragma_table_info('requests') WHERE name=?", column).Scan(&n)
		if err == nil && n == 0 {
			_, err = db.Exec("ALTER TABLE requests ADD COLUMN " + column + " INTEGER")
		}
	}
	if err != nil {
		db.Close()
		return nil, err
	}
	return db, nil
}

type key struct{ client, project, id string }

// Bound the catalog query independently of the lifetime billing ledger.
type reliability struct {
	Completed int `json:"completed"`
	Failed    int `json:"failed"`
	Unknown   int `json:"unknown"`
}

func (s *Server) recent(project, model string) (reliability, error) {
	var v reliability
	err := s.db.QueryRow(`SELECT count(*) FILTER (WHERE state='completed'),
		count(*) FILTER (WHERE state='rejected'),
		count(*) FILTER (WHERE state NOT IN ('completed','rejected'))
		FROM (SELECT state FROM requests WHERE project=? AND model=? AND state!='running'
		ORDER BY rowid DESC LIMIT 100)`, project, model).Scan(&v.Completed, &v.Failed, &v.Unknown)
	return v, err
}

func (s *Server) register(k key, fp, model string, reserve *int64) (bool, error) {
	res, err := s.db.Exec(`INSERT INTO requests(client,project,id,fingerprint,model,state,reserved_micros)
	    VALUES(?,?,?,?,?,'running',?) ON CONFLICT DO NOTHING`, k.client, k.project, k.id, fp, model, reserve)
	if err != nil {
		return false, err
	}
	n, err := res.RowsAffected()
	return n == 1, err
}
func (s *Server) finish(k key, model, state string, usage json.RawMessage) error {
	if len(usage) == 0 {
		usage = json.RawMessage("null")
	}
	var cost *int64
	if state == "completed" {
		cost = s.cfg.Models[model].ImagePrice
	}
	if price := s.cfg.Models[model].Price; price != nil && state == "completed" {
		if in, out, ok := tokens(usage); ok {
			cost = price.charge(in, out)
		}
	}
	// Keep an uncertain or unmetered charge reserved across restarts.
	s.mu.Lock()
	defer s.mu.Unlock()
	_, err := s.db.Exec(`UPDATE requests SET state=?,usage=?,cost_micros=?,
	    reserved_micros=CASE WHEN ? THEN NULL ELSE reserved_micros END
	    WHERE client=? AND project=? AND id=?`, state, string(usage), cost, cost != nil || state == "rejected", k.client, k.project, k.id)
	return err
}
func (s *Server) lookup(k key) (map[string]any, string, error) {
	var state, model, fp, u string
	err := s.db.QueryRow("SELECT state,model,fingerprint,COALESCE(usage,'null') FROM requests WHERE client=? AND project=? AND id=?", k.client, k.project, k.id).Scan(&state, &model, &fp, &u)
	return map[string]any{"request_id": k.id, "state": state, "model": model, "usage": json.RawMessage(u), "result_available": false}, fp, err
}
