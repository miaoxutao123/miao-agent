package main

import (
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"testing"
)

func TestBulkModelsAndAuthIsolation(t *testing.T) {
	path := filepath.Join(t.TempDir(), "v.dat")
	key := "key-only-for-fixture"
	hits := 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		hits++
		if r.URL.Path != "/v1/models" || r.Header.Get("Authorization") != "Bearer "+key {
			w.WriteHeader(401)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		io.WriteString(w, `{"data":[{"id":"demo/fast"},{"id":"demo:fast"},{"id":"文本 3B"}]}`)
	}))
	defer srv.Close()
	c := map[string]any{"base_url": srv.URL + "/v1", "api_key": key, "protocol": "auto", "tools": true}
	call := func(action string, models ...string) setupReply {
		b, _ := json.Marshal(map[string]any{"action": action, "profile": c, "activate": true, "models": models})
		r := setup(path, strings.NewReader(string(b)))
		data, _ := json.Marshal(r)
		if strings.Contains(string(data), key) {
			t.Fatal("leaked credential")
		}
		return r
	}
	first := call("models")
	if !first.OK || first.Protocol != "openai_chat" || len(first.Models) != 3 {
		t.Fatal(first.Message, first.Models)
	}
	c["protocol"] = first.Protocol
	saved := call("add_models", first.Models...)
	if !saved.OK || len(saved.Added) != 3 || saved.Active != saved.Added[0] || saved.Added[0] == saved.Added[1] {
		t.Fatal(saved)
	}
	again := call("add_models", first.Models...)
	if !again.OK || len(again.Added) != 0 || len(again.Profiles) != 3 {
		t.Fatal(again)
	}
	failed := call("add_models", "other", "")
	if failed.OK {
		t.Fatal("invalid batch accepted")
	}
	v, _ := readVault(path)
	if len(v.Profiles) != 3 || v.Active != saved.Active {
		t.Fatal("partial update")
	}
	delete(c, "api_key")
	c["alias"] = saved.Active
	if r := call("add_models", "more"); !r.OK || len(r.Added) != 1 {
		t.Fatal(r)
	}
	c["protocol"] = "openai_responses"
	old := hits
	if call("models").OK || hits != old {
		t.Fatal("stored key reused across protocol change")
	}
}
