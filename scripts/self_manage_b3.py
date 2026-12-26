"""Run the owner CLI against a temporary, Strata-only project. Never approve tool calls."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time

from demo import ROOT, fetch, port
from local import STRATA, services


def continuation_checks(answer, marker):
    # Retain the strict first-run criterion, but distinguish handoff content from presentation.
    return {"contains_marker": marker in answer, "exact_answer": answer.strip() == marker}


def check(number, owner, samples, full):
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG", "USERPROFILE", "LOCALAPPDATA"}}
    env.update(MIAO_DAEMON_TOKEN=owner, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    marker = secrets.token_hex(5).upper()

    def send(session, action, prompt):
        start = time.monotonic()
        command = [sys.executable, "-m", "miao.cli", "--port", str(number), "send", session, prompt]
        if action:
            command.append("--self-manage")
        output = subprocess.check_output(command, cwd=ROOT / "agentflow", env=env, timeout=600)
        run = json.loads(output.split(b"\n", 1)[1])
        events = fetch(f"http://127.0.0.1:{number}/v1/runs/{run['id']}/events", owner)
        models = [e["body"] for e in events if e["kind"] == "model"]
        messages = [e["body"] for e in events if e["kind"] == "message"]
        calls = [call for msg in messages for call in msg.get("tool_calls", [])]
        replies = [json.loads(msg["content"]) for msg in messages if msg["role"] == "tool"]
        ok = (run["state"] == "completed" and run["selector"] == "model:qwen4"
              and run.get("self_manage") is bool(action) and run["auto"] is None
              and run["steps"] == len(models) > 0 and all(m["model"] == "qwen4" for m in models))
        checks = {}
        if action:
            ok = (ok and len(calls) == len(replies) == 1 and calls[0]["name"] == "manage_session"
                  and calls[0]["arguments"].get("action") == action and replies[0]["status"] == "ok")
            result = replies[0].get("result", {}) if replies else {}
            if action == "status":
                ok = ok and result.get("remaining_steps", 0) > 0
            if action == "compact":
                ok = ok and result.get("compacted") is True and any(e["kind"] == "checkpoint" for e in events)
            if action == "budget":
                ok = ok and result.get("context_bytes") == 8192
            if action == "fork":
                fork = run.get("fork") or {}
                ok = (ok and marker in fork.get("summary", "") and fork.get("session") == "fork_" + run["id"]
                      and result.get("session") == fork["session"])
        else:
            checks = continuation_checks(run.get("answer", ""), marker)
            ok = (ok and not calls and not replies and run.get("parent_run") == session[5:]
                  and checks["exact_answer"])
        samples.append({"case": action or "continue", "passed": ok, "seconds": round(time.monotonic() - start, 2),
                        "run": run, "models": models, "calls": calls, "replies": replies,
                        **({"checks": checks} if checks else {})})
        print("PASS" if ok else "FAIL", action or "continue", run["state"], run["steps"], flush=True)
        return run

    send("demo", "status", "请调用一次 manage_session，action 为 status。只汇报剩余生成次数。")
    if full:
        send("demo", "compact", "请调用一次 manage_session，action 为 compact。只汇报是否压缩成功。")
        send("demo", "budget", "请调用一次 manage_session，action 为 budget，context_bytes 填整数 8192。")
    parent = send("demo", "fork", "请调用一次 manage_session，action 为 fork，summary 填“交接编号为 "
                  + marker + "”。不要使用其他工具，最后报告子会话名。")
    if samples[-1]["passed"]:
        send(parent["fork"]["session"], None, "从父会话摘要中提取交接编号。只输出编号本身，"
             "不要加前缀、标签、标点或说明，不要调用工具。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strata", action="store_true", required=True, help="Run real local Strata inference")
    parser.add_argument("--full", action="store_true", help="Also check compact and budget")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    cfg = json.loads(STRATA.read_text(encoding="utf-8"))
    if set(cfg["models"]) != {"qwen4"} or cfg["models"]["qwen4"].get("url_env") != "MIAO_STRATA_URL":
        parser.error("requires the local-only Strata template")
    gw, ag = port(), port()
    while gw == ag:
        ag = port()
    cfg["listen"] = f"127.0.0.1:{gw}"
    owner = secrets.token_urlsafe(32)
    receipt = {"schema": "miao.self_manage.b3", "prompt_revision": 2,
               "full": args.full, "passed": False, "samples": []}
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x", encoding="utf-8") as output:
        try:
            with tempfile.TemporaryDirectory(prefix="miao-session-") as tmp:
                state = Path(tmp)
                work = state / "synthetic"
                work.mkdir()
                config = state / "gateway.json"
                config.write_text(json.dumps(cfg), encoding="utf-8")
                with services(work, state, config, cfg, owner, port=ag, strata=True):
                    check(ag, owner, receipt["samples"], args.full)
            receipt["passed"] = (len(receipt["samples"]) == (5 if args.full else 3)
                                 and all(sample["passed"] for sample in receipt["samples"]))
        finally:
            json.dump(receipt, output, ensure_ascii=False, indent=2)
    return 0 if receipt["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
