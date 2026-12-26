"""Read-only Qwen4 navigation via real gopls and rust-analyzer in temporary projects."""
import json
import os
from pathlib import Path
import tempfile

from coding_check import project


def verify(events, args, server, definition, result_type):
    def rows(kind):
        return [e["body"] for e in events if e["kind"] == kind]

    models = [m["model"] for m in rows("model")]
    assert len(models) >= 2 and set(models) == {"qwen4"}, models
    assert not rows("approval")
    dispatched = rows("dispatched")
    assert {op["name"] for op in dispatched} <= {
        "lsp_inspect", "read_file", "glob", "grep", "project_context", "symbol_lookup"}
    completed = {row["operation_id"] for row in rows("tool_result") if row["status"] == "ok"}
    assert any(op["name"] == "lsp_inspect" and op["operation_id"] in completed for op in dispatched)
    messages = rows("message")
    ids = {call["id"] for m in messages if m["role"] == "assistant" for call in m.get("tool_calls", [])
           if call["name"] == "lsp_inspect" and call["arguments"] == args}
    for m in messages:
        if m["role"] != "tool" or m["tool_call_id"] not in ids:
            continue
        outcome = json.loads(m["content"])
        if outcome["status"] != "ok":
            continue
        info = outcome["result"]
        assert info["server"] == server and info["available"], info
        assert info["diagnostics_ready"] and not any(r["severity"] == "error" for r in info["diagnostics"]), info
        assert any((r["path"], r["line"]) == definition for r in info["definitions"]), info
        assert result_type in info["hover"], info
        return
    raise AssertionError(f"no successful Qwen4 lsp_inspect receipt for {args}")


def check(server, files, caller, symbol, definition, result_type):
    with tempfile.TemporaryDirectory(prefix="Miao LSP ") as tmp:
        base = Path(tmp)
        root = base / "repo"
        for path, source in files.items():
            file = root / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(source.encode())
        lines = files[caller].splitlines()
        args = {"path": caller, "line": len(lines), "column": lines[-1].index(symbol) + 1}
        prompt = (f"只读定位。必须调用一次 lsp_inspect，参数为 {json.dumps(args)}。"
                  "依据 definitions 和 hover，只回答函数定义所在的完整相对文件路径和返回类型。"
                  "不得修改文件或启动测试。")
        with project(base) as api:
            run = api("sessions/native/messages", {"message_id": "inspect", "mode": "code",
                      "role_or_model": "model:qwen4", "text": prompt})
            assert run["state"] == "completed" and not run["pending"], run["state"]
            verify(api("runs/" + run["id"] + "/events"), args, server, definition, result_type)
            answer = run["answer"].replace("\\", "/")
            assert definition[0] in answer and result_type in answer, answer
        actual = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}
        assert actual == {k: v.encode() for k, v in files.items()}
        print(f"PASS Qwen4 + {server} lsp_inspect {caller} -> {definition[0]} ({result_type}), read-only", flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    for key in ("MIAO_GOPLS", "MIAO_RUST_ANALYZER"):
        exe = Path(os.getenv(key, ""))
        if not exe.is_absolute() or not exe.is_file():
            raise SystemExit(f"set {key} to the language server executable")
    check("gopls", {"go.mod": "module example.org/shop\n\ngo 1.22\n",
                    "maths/price.go": "package maths\nfunc Price() int64 { return 17 }\n",
                    "main.go": 'package main\nimport "example.org/shop/maths"\nfunc main() { _ = maths.Price() }\n'},
          "main.go", "Price", ("maths/price.go", 2), "int64")
    check("rust-analyzer", {"src/maths.rs": "pub fn price() -> u32 { 31 }\n",
                            "src/main.rs": "mod maths;\nfn main() { let _ = maths::price(); }\n"},
          "src/main.rs", "price", ("src/maths.rs", 1), "u32")
