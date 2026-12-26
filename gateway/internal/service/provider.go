package service

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"strconv"
	"strings"
	"time"
)

var errIncomplete = errors.New("incomplete generation")
var errRejected = errors.New("upstream did not accept request")

type Mock struct{}

func (Mock) Generate(_ context.Context, q Request, emit Emit) (Answer, error) {
	last := q.Messages[len(q.Messages)-1]
	a := Answer{Message: Message{Role: "assistant"}}
	if last.Role == "user" && last.Content == "demo" && len(q.Tools) > 0 {
		a.Message.Calls = []Call{
			{"read_1", "read_file", map[string]any{"path": "说明.txt"}},
			{"write_1", "write_file", map[string]any{"path": "结果.txt", "content": "AgentFlow 工具调用已完成。\n"}},
		}
	} else {
		msg := "离线模型已连接。发送 demo 可演示读取与写入审批。"
		if last.Role == "tool" {
			var reply struct {
				Status string `json:"status"`
			}
			_ = json.Unmarshal([]byte(last.Content), &reply)
			msg = "工具结果：" + reply.Status + "。请查看操作记录。"
		}
		if err := emit("text_delta", msg); err != nil {
			return a, err
		}
		a.Message.Content = msg
	}
	return a, nil
}

// Chat maps the supported subset of Chat Completions to the native contract.
// The caller owns retries. EOF, length limits and partial tool JSON never imply success.
type Chat struct {
	googleEmbedding   bool
	client            *http.Client
	url, token, model string
	temperature       *float64
	includeUsage      bool
	completionLimit   bool
	throttle          func(time.Time)
}
type function struct {
	Name      string `json:"name"`
	Arguments string `json:"arguments"`
}
type wireCall struct {
	Index    int      `json:"index"`
	ID       string   `json:"id"`
	Function function `json:"function"`
}
type chunk struct {
	Choices []struct {
		Index  int    `json:"index"`
		Finish string `json:"finish_reason"`
		Delta  struct {
			Content string     `json:"content"`
			Calls   []wireCall `json:"tool_calls"`
		} `json:"delta"`
	} `json:"choices"`
	Usage json.RawMessage `json:"usage"`
	Error json.RawMessage `json:"error"`
}

func (p Chat) body(q Request) []byte {
	msgs := []map[string]any{}
	for _, v := range q.Messages {
		item := map[string]any{"role": v.Role, "content": v.Content}
		if v.Parts != nil {
			item["content"] = v.Parts
		}
		if v.CallID != "" {
			item["tool_call_id"] = v.CallID
		}
		if len(v.Calls) > 0 {
			var calls []any
			for _, c := range v.Calls {
				args, _ := json.Marshal(c.Arguments)
				calls = append(calls, map[string]any{"type": "function", "id": c.ID, "function": function{c.Name, string(args)}})
			}
			item["tool_calls"] = calls
		}
		msgs = append(msgs, item)
	}
	req := map[string]any{"model": p.model, "stream": true, "messages": msgs, "max_tokens": q.MaxTokens}
	if p.completionLimit {
		delete(req, "max_tokens")
		req["max_completion_tokens"] = q.MaxTokens
	}
	if p.temperature != nil {
		req["temperature"] = *p.temperature
	}
	if p.includeUsage {
		req["stream_options"] = map[string]bool{"include_usage": true}
	}
	if len(q.Tools) > 0 {
		var defs []any
		for _, t := range q.Tools {
			defs = append(defs, map[string]any{"type": "function", "function": t})
		}
		req["tools"] = defs
	}
	b, _ := json.Marshal(req)
	return b
}

func (p Chat) Generate(ctx context.Context, q Request, emit Emit) (Answer, error) {
	return p.post(ctx, p.body(q), emit, parseStream)
}

func (p Chat) post(ctx context.Context, body []byte, emit Emit, parse func(io.Reader, Emit) (Answer, error)) (Answer, error) {
	return p.postWithAccept(ctx, body, emit, parse, "text/event-stream")
}

func (p Chat) postWithAccept(ctx context.Context, body []byte, emit Emit, parse func(io.Reader, Emit) (Answer, error), accept string) (Answer, error) {
	req, err := http.NewRequestWithContext(ctx, "POST", p.url, bytes.NewReader(body))
	if err != nil {
		return Answer{}, err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Accept", accept)
	if p.googleEmbedding {
		req.Header.Set("x-goog-api-key", p.token)
	} else if p.token != "" {
		req.Header.Set("Authorization", "Bearer "+p.token)
	}
	resp, err := p.client.Do(req)
	if err != nil {
		var op *net.OpError
		if errors.As(err, &op) && op.Op == "dial" {
			if p.throttle != nil && ctx.Err() == nil {
				p.throttle(time.Now().Add(30 * time.Second))
			}
			// The wrapped error may contain the upstream endpoint. Log only a fixed label.
			var dns *net.DNSError
			switch {
			case errors.As(op, &dns):
				log.Print("upstream_rejected dns")
			case op.Timeout():
				log.Print("upstream_rejected dial_timeout")
			default:
				log.Print("upstream_rejected connect")
			}
			return Answer{}, errRejected
		}
		var wire net.Error
		switch {
		case errors.Is(err, context.Canceled):
			log.Print("upstream_unknown canceled")
		case errors.As(err, &wire) && wire.Timeout():
			log.Print("upstream_unknown timeout")
		case errors.Is(err, io.EOF), errors.Is(err, io.ErrUnexpectedEOF):
			log.Print("upstream_unknown eof")
		default:
			log.Print("upstream_unknown transport")
		}
		return Answer{}, err
	}
	defer resp.Body.Close()
	switch resp.StatusCode {
	case http.StatusOK:
		return parse(resp.Body, emit)
	case 400, 401, 403, 404, 413, 422, 429:
		if resp.StatusCode == 429 && p.throttle != nil {
			value := resp.Header.Get("Retry-After")
			if seconds, err := strconv.ParseUint(value, 10, 32); err == nil {
				p.throttle(time.Now().Add(time.Duration(seconds) * time.Second))
			} else if until, err := http.ParseTime(value); err == nil {
				p.throttle(until)
			}
		}
		log.Printf("upstream_rejected http_%d", resp.StatusCode)
		return Answer{}, errRejected
	default:
		log.Printf("upstream_unknown http_%d", resp.StatusCode)
		return Answer{}, fmt.Errorf("upstream status %d", resp.StatusCode)
	}
}
func parseStream(r io.Reader, emit Emit) (Answer, error) {
	var ans Answer
	var text strings.Builder
	calls := map[int]*wireCall{}
	scanner := bufio.NewScanner(io.LimitReader(r, 4<<20))
	scanner.Buffer(make([]byte, 4096), 1<<20)
	finish := ""
	done := false
	for scanner.Scan() {
		line := scanner.Text()
		if !strings.HasPrefix(line, "data:") {
			continue
		}
		data := strings.TrimSpace(strings.TrimPrefix(line, "data:"))
		if data == "[DONE]" {
			done = true
			break
		}
		var part chunk
		if json.Unmarshal([]byte(data), &part) != nil || (part.Error != nil && string(part.Error) != "null") {
			return ans, errIncomplete
		}
		if part.Usage != nil && string(part.Usage) != "null" {
			ans.Usage = part.Usage
		}
		for _, v := range part.Choices {
			if v.Index != 0 || finish != "" {
				return ans, errIncomplete
			}
			if v.Delta.Content != "" {
				text.WriteString(v.Delta.Content)
				if err := emit("text_delta", v.Delta.Content); err != nil {
					return ans, err
				}
			}
			for _, c := range v.Delta.Calls {
				if c.Index < 0 || c.Index >= 16 {
					return ans, errIncomplete
				}
				t := calls[c.Index]
				if t == nil {
					t = &wireCall{}
					calls[c.Index] = t
				}
				if c.ID != "" {
					if t.ID != "" && t.ID != c.ID {
						return ans, errIncomplete
					}
					t.ID = c.ID
				}
				t.Function.Name += c.Function.Name
				if len(t.Function.Arguments)+len(c.Function.Arguments) > 65536 {
					return ans, errIncomplete
				}
				t.Function.Arguments += c.Function.Arguments
				if err := emit("tool_delta", c); err != nil {
					return ans, err
				}
			}
			finish = v.Finish
		}
	}
	if !done || scanner.Err() != nil || (finish != "stop" && finish != "tool_calls") || (finish == "tool_calls") != (len(calls) > 0) {
		return ans, errIncomplete
	}
	ans.Message = Message{Role: "assistant", Content: text.String()}
	ids := map[string]bool{}
	for i := 0; i < len(calls); i++ {
		t := calls[i]
		var args map[string]any
		if t == nil || t.ID == "" || ids[t.ID] || t.Function.Name == "" || json.Unmarshal([]byte(t.Function.Arguments), &args) != nil || args == nil {
			return ans, errIncomplete
		}
		ids[t.ID] = true
		ans.Message.Calls = append(ans.Message.Calls, Call{t.ID, t.Function.Name, args})
	}
	return ans, nil
}
