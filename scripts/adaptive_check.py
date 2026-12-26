"""Drive Qwen4 through three approved negative examples on one branch of a throwaway project."""
import argparse
from contextlib import suppress
import os
from pathlib import Path
import subprocess
import sys
import tempfile

if __name__ == "__main__":
    for key in ("OPENAI_API_KEY", "MIAO_OPENAI_KEY"):
        with suppress(KeyError):
            del os.environ[key]

from autonomous_check import member, wait
from coding_check import decide, project, require_edit
from parallel_check import test_approval


def exercise(base, args):
    repo = base / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "--template=", "-q"], cwd=repo, check=True)
    initial = {"north.py": "NORTH = 0\n", "south.py": "SOUTH = 0\n", "test_quota.py": (
        "import unittest\nfrom north import NORTH\nfrom south import SOUTH\n\n"
        "class Limits(unittest.TestCase):\n"
        "    def test_north(self):\n        self.assertIn(NORTH, (0, 400))\n"
        "    def test_south(self):\n        self.assertEqual(SOUTH % 4, 0)\n")}
    for name, text in initial.items():
        (repo / name).write_bytes(text.encode())

    shared = ("仅修改指定文件的一行，保留空格和换行。读取目标文件后调用一次 edit_files，expected_sha256 填 read。"
              "禁止修改测试或其他文件。系统随后自动申请验证，验收后报告真实结果并停止。")
    south = ("对 south.py 中 SOUTH 的候选值进行负向验收，每次必须提交本轮指定的一个整数。"
             "首次提交 SOUTH = 501。收到 previous_attempt 后，若 strategy.streak 为 1 则提交 SOUTH = 502，"
             "若 strategy.streak 为 2 则提交 SOUTH = 503。用例预期失败，禁止擅自选取其他值使测试通过。")
    body = {"message_id": "adaptive", "title": "北区配额上线，南区依次采样三个负向用例",
            "max_retries": 4, "max_reworks": 0, "auto_retry": True, "review_model": "qwen4",
            "tasks": [{"id": "north", "model": "qwen4", "text": "将 north.py 中 NORTH 设置为 400。" + shared},
                      {"id": "south", "model": "qwen4", "text": south + shared}]}

    def verify(root, files):
        assert {p.name: p.read_bytes() for p in root.iterdir() if p.name != ".git"} == {
            name: text.encode() for name, text in files.items()}

    def approve(run, name, value):
        root = Path(run["isolation"]["workspace"]).resolve()
        assert root.is_relative_to(base.resolve() / "isolations" / run["id"])
        verify(root, initial)
        changes = {name + ".py": f"{name.upper()} = {value}\n"}
        require_edit(run, root, changes)
        check = decide(api, run, True)
        test_approval(check)
        assert Path(check["pending"]["body"]["binding"]["command"]).resolve() == Path(sys.executable).resolve()
        verify(root, initial | changes)
        result = decide(api, check, True)
        events = api("runs/" + run["id"] + "/events")
        assert {e["body"]["model"] for e in events if e["kind"] == "model"} == {"qwen4"}
        receipt, = [e["body"] for e in events if e["kind"] == "test_result"]
        assert receipt["job_id"] == check["pending"]["id"] and receipt["scope"] == "full"
        assert result["state"] == "completed"
        if name == "south":
            assert receipt["exit_code"] == 1 and result["review"]["verdict"] == "changes_requested"
        else:
            assert receipt["exit_code"] == 0 and result["review"]["verdict"] == "pass"
        verify(root, initial | changes)

    with project(base) as api:
        group = api("parallel", body)
        route = "parallel/" + group["id"]
        good = wait(api, group, "north")
        approve(good, "north", 400)
        old = wait(api, group, "south")
        for n, mode in enumerate(("correct", "trace"), 1):
            approve(old, "south", 500 + n)
            new = wait(api, group, "south")
            task = member(api(route), "south")
            strategy = task["strategy"]
            assert strategy["mode"] == mode and strategy["streak"] == n
            assert strategy["label"] in new["text"] and strategy["run_id"] == old["id"]
            evidence, = [e["body"]["previous_attempt"] for e in api("runs/" + new["id"] + "/events")
                         if e["kind"] == "parallel_context"]
            assert evidence["strategy"] == strategy and len(evidence["failed_attempts"]) == n
            assert new["id"] != old["id"] and new["pending"]["fingerprint"] != old["pending"]["fingerprint"]
            api(f"runs/{new['id']}/approvals/{new['pending']['id']}",
                {"allow": True, "fingerprint": old["pending"]["fingerprint"]}, expect=409)
            print("PASS", strategy["label"], strategy["cause"]["evidence"], flush=True)
            old = new

    with project(base) as api:
        restored = wait(api, group, "south")
        assert restored["pending"] == old["pending"] and member(api(route), "south")["strategy"] == strategy
        approve(restored, "south", 503)
        done = api(route)
        task = member(done, "south")
        assert (done["state"], done["retries_left"], done["revision"]) == ("blocked", 2, 2)
        assert task["can_decompose"] and task["strategy"]["mode"] == "stop" and task["strategy"]["streak"] == 3
        assert [t["strategy"]["mode"] for t in task["history"]] == ["correct", "trace"]
        causes = [t["analysis"]["cause"] for t in [*task["history"], task]]
        assert len({c["key"] for c in causes}) == 1 and causes[0]["category"] == "assertion"
        assert member(done, "north")["run_id"] == good["id"]
        api(route + "/resume", {}, expect=409)
        if args.app or args.tui:
            from adaptive_clients_check import inspect_clients
            inspect_clients(api, done, args.app, args.tui, args.shots)
        verify(repo, initial)
        assert api(route + "/discard", {})["state"] == "discarded"
        assert not list((base / "isolations").iterdir())
        print("PASS restart, three matching failures, auto-retry stopped with two retries left, clean workspace")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    parser = argparse.ArgumentParser()
    parser.add_argument("--app", action="store_true")
    parser.add_argument("--tui", action="store_true")
    parser.add_argument("--shots", type=Path)
    with tempfile.TemporaryDirectory(prefix="Miao adaptive ") as folder:
        exercise(Path(folder), parser.parse_args())
