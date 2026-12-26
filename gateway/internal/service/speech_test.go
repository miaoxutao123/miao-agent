package service

import (
	"strings"
	"testing"
)

func TestLocalSpeechInput(t *testing.T) {
	q := speechRequest{ID: "voice_1", Language: "zh-CN", Text: "今天的天气很好"}
	if !q.valid(true) || q.valid(false) {
		t.Fatal("wrong text operation")
	}
	q.Text = strings.Repeat("茶", 321)
	if q.valid(true) {
		t.Fatal("text limit")
	}
	q.Text = ""
	q.Wave = "data:audio/wav;base64,AA"
	if q.valid(false) {
		t.Fatal("accepted invalid wave")
	}
}
