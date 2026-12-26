"""Crash real daemon workers after Rust receipts, before SQLite commit. Offline unless --strata."""
import argparse
from contextlib import contextmanager, suppress
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
from unittest.mock import patch

if __name__ == "__main__":
    for key in ("OPENAI_API_KEY", "MIAO_OPENAI_KEY"):
        with suppress(KeyError):
            del os.environ[key]

import local
from coding_check import decide, require_edit
from demo import ROOT, fetch, launch, port
from parallel_check import test_approval

CRASH = {"edit_files": 71, "bg_start": 72}


def worker(stage, trace, live):
    sys.path.insert(0, str(ROOT / "agentflow"))
    from miao import milestones, server
    from miao.clients import Gateway, Runner
    from miao.engine import Engine

    async def scripted(self, request, selector, messages, tools=None, **options):
        msg = {"role": "assistant", "content": ""}
        if tools == []:
            msg["content"] = "EDIT Fix value" if messages[0]["content"] == milestones.PLANNER else "Checked\nPASS"
        elif stage == "edit_files":
            name, args = "read_file", {"path": "item.py"}
            if any(m["role"] == "tool" for m in messages):
                name, args = "edit_files", {"edits": [{"path": "item.py", "expected_sha256": "read",
                                                       "old": "VALUE = 0", "new": "VALUE = 42"}]}
            msg["tool_calls"] = [{"id": name, "name": name, "arguments": args}]
        else:
            msg["content"] = "Done"
        return msg, "scripted", None

    execute, record = Runner.execute, Engine.record_outcome

    async def counted(self, oid, call, approved):
        if call["name"] in CRASH:
            assert approved
            with Path(trace).open("a", encoding="ascii") as log:
                print(call["name"], oid, file=log)
        return await execute(self, oid, call, approved)

    def interrupted(self, op, call, outcome, *args, **kwargs):
        record(self, op, call, outcome, *args, **kwargs)
        if call["name"] == stage and op["state"] == "approved":
            assert outcome["status"] == "ok" and self.store.db.in_transaction
            if stage == "bg_start":
                assert outcome["result"]["state"] == "succeeded" and outcome["result"]["exit_code"] == 0
            os._exit(CRASH[stage])

    Runner.execute, Engine.record_outcome = counted, interrupted
    if live == "0":
        Gateway.generate = scripted
    server.main()


@contextmanager
def daemon(base, live, stage):
    def start(argv, env, address):
        if argv[1:3] == ["-m", "miao.server"]:
            argv = [argv[0], Path(__file__).resolve(), "--worker", stage, base / "calls", str(int(live)), *argv[3:]]
        return launch(argv, env, address)

    gw, ag = port(), port()
    while gw == ag:
        ag = port()
    cfg = json.loads((local.STRATA if live else ROOT / "gateway/config.example.json").read_text(encoding="utf-8"))
    if not live:
        cfg["models"] = {"fixture": {"protocol": "mock", "tools": True}}
    cfg["listen"] = f"127.0.0.1:{gw}"
    config = base / "gateway.json"
    config.write_text(json.dumps(cfg), encoding="utf-8")
    token = secrets.token_urlsafe(32)

    def api(path, body=None, expect=200):
        return fetch(f"http://127.0.0.1:{ag}/v1/" + path, token, body, expect, timeout=180)

    with patch.object(local, "launch", start), local.services(
            base / "repo", base, config, cfg, token, port=ag, strata=live,
            context_tokens=None if live else 0) as (_, process):
        yield api, process


def check(base, live):
    repo = base / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "--template=", "-q"], cwd=repo, check=True)
    before = {"item.py": b"VALUE = 0\n", "test_item.py": (
        b"import unittest\nfrom item import VALUE\n\nclass Item(unittest.TestCase):\n"
        b"    def test_value(self):\n        self.assertEqual(VALUE, 42)\n")}
    after = before | {"item.py": b"VALUE = 42\n"}
    for name, content in before.items():
        (repo / name).write_bytes(content)

    def verify(root, expected):
        assert {p.name: p.read_bytes() for p in root.iterdir() if p.name != ".git"} == expected

    def approve(run, name):
        with suppress(ConnectionError):
            decide(api, run, True)
        assert process.wait(timeout=10) == CRASH[name]
        verify(work, after)
        print(f"PASS {name} finished in Rust, daemon exited before commit", flush=True)
        return run["pending"]["id"]

    def resume(missing):
        cp, = api("checkpoints")["items"]
        assert cp == api(path + "/checkpoints")["current"] and cp["action"] == "restore"
        assert not any(e["kind"] == missing for e in api(path + "/events"))
        body = {"verify_receipt": True, "checkpoint_seq": cp["seq"]}
        api(path + "/resume", body | {"checkpoint_seq": cp["seq"] - 1}, expect=409)
        result = api(path + "/resume", body)
        api(path + "/resume", body, expect=409)
        return result

    with daemon(base, live, "edit_files") as (api, process):
        run = api("sessions/crash/messages", {"mode": "isolated", "message_id": "once", "max_reworks": 0,
                  "text": "只改 item.py，把 VALUE = 0 改为 VALUE = 42，保留原空格和换行。先 read_file，"
                          "再用 edit_files，expected_sha256 填 read。自动测试后用文字汇报，禁止其他修改。"})
        path = "runs/" + run["id"]
        work = Path(run["isolation"]["workspace"]).resolve()
        assert work.is_relative_to(base.resolve() / "isolations" / run["id"])
        verify(work, before)
        require_edit(run, work, {"item.py": after["item.py"].decode()})
        edit = approve(run, "edit_files")

    with daemon(base, live, "bg_start") as (api, process):
        test = resume("isolated_change")
        test_approval(test)
        assert Path(test["pending"]["body"]["binding"]["command"]).resolve() == Path(sys.executable).resolve()
        verify(work, after)
        job = approve(test, "bg_start")

    with daemon(base, live, "finish") as (api, process):
        done = resume("test_result")
        assert done["state"] == "completed" and done["review"]["verdict"] == "pass"
        events = api(path + "/events")
        assert {e["body"]["model"] for e in events if e["kind"] == "model"} == {"qwen4" if live else "scripted"}
        assert [e["body"]["operation_id"] for e in events if e["kind"] == "restored"] == [edit, job]
        assert [e["body"]["change_id"] for e in events if e["kind"] == "isolated_change"] == [edit]
        result, = [e["body"] for e in events if e["kind"] == "test_result"]
        assert result["job_id"] == job and result["exit_code"] == 0 and result["scope"] == "full"
        assert (base / "calls").read_text().splitlines() == ["edit_files " + edit, "bg_start " + job]
        assert not api("checkpoints")["items"]
        verify(work, after)
        verify(repo, before)
        assert api(path + "/discard", {})["discarded"]
        print("PASS two verified restores, exactly one edit and one test, review passed, original unchanged")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    if sys.argv[1:2] == ["--worker"]:
        args = sys.argv[2:5]
        del sys.argv[1:5]
        worker(*args)
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--strata", action="store_true")
        with tempfile.TemporaryDirectory(prefix="Miao crash ") as directory:
            check(Path(directory), parser.parse_args().strata)
