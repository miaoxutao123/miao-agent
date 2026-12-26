package main

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
)

func TestSavedProfiles(t *testing.T) {
	root := t.TempDir()
	file := filepath.Join(root, "网关", "profiles.dat")
	const key = "secret-test-385970"
	run := func(body string, ok bool) setupReply {
		t.Helper()
		r := setup(file, strings.NewReader(body))
		b, _ := json.Marshal(r)
		if bytes.Contains(b, []byte(key)) || bytes.Contains(b, []byte("api_key")) {
			t.Fatal("key echoed")
		}
		if r.OK != ok {
			t.Fatalf("unexpected status %v: %s", r.OK, r.Message)
		}
		return r
	}
	if len(run(`{"action":"list"}`, true).Profiles) != 0 {
		t.Fatal("nonempty")
	}
	_ = run(`{"action":"save","profile":{"alias":"a","base_url":"https://example.org/v1","model":"a"}}`, false)
	if _, err := os.Stat(file); !os.IsNotExist(err) {
		t.Fatal("invalid form produced a file")
	}
	r := run(`{"action":"save","profile":{"alias":"demo.1","base_url":"https://example.org/v1/chat/completions","model":"one","api_key":"`+key+`"},"activate":true}`, true)
	if r.Active != "demo.1" || r.Profiles[0]["has_key"] != true {
		t.Fatal("missing active")
	}
	raw, _ := os.ReadFile(file)
	if runtime.GOOS == "windows" {
		if bytes.Contains(raw, []byte(key)) || json.Valid(raw) {
			t.Fatal("plaintext")
		}
	} else if info, _ := os.Stat(file); info.Mode().Perm()&0077 != 0 {
		t.Fatal("readable by others")
	}
	_ = run(`{"action":"save","profile":{"alias":"demo.1","base_url":"https://example.org/v1","model":"updated"}}`, true)
	for _, action := range []string{"test", "save", "models"} {
		_ = run(`{"action":"`+action+`","profile":{"alias":"demo.1","base_url":"https://other.invalid/v1","model":"changed"}}`, false)
		_ = run(`{"action":"`+action+`","profile":{"alias":"demo.1","base_url":"https://example.org/v1","model":"changed","proxy":"http://127.0.0.1:10808"}}`, false)
	}
	v, err := readVault(file)
	if err != nil || len(v.Profiles) != 1 || v.Profiles[0].APIKey != key || v.Profiles[0].Model != "updated" {
		t.Fatal("bad update")
	}
	_ = run(`{"action":"save","profile":{"alias":"local","base_url":"http://127.0.0.1:8888/v1","model":"test"}}`, true)
	if run(`{"action":"activate","alias":"local"}`, true).Active != "local" {
		t.Fatal("activate")
	}
	if run(`{"action":"disable"}`, true).Active != "" {
		t.Fatal("disable")
	}
	_ = run(`{"action":"activate","alias":"demo.1"}`, true)
	_ = run(`{"action":"save","profile":{"alias":"demo.1","base_url":"https://example.org/v1","model":"updated","api_key":""}}`, false)
	r = run(`{"action":"delete","alias":"demo.1"}`, true)
	if len(r.Profiles) != 1 || r.Active != "" {
		t.Fatal("delete default must not select another provider")
	}
	_ = run(`{"action":"activate","alias":"gone"}`, false)
	_ = run(`{"action":"random"}`, false)
}
func TestCorruptVaultIsNotOverwritten(t *testing.T) {
	file := filepath.Join(t.TempDir(), "data")
	if err := os.WriteFile(file, []byte("corrupt"), 0600); err != nil {
		t.Fatal(err)
	}
	if setup(file, strings.NewReader(`{"action":"disable"}`)).OK {
		t.Fatal("corrupt settings accepted")
	}
	if b, _ := os.ReadFile(file); string(b) != "corrupt" {
		t.Fatal("settings lost")
	}
}
