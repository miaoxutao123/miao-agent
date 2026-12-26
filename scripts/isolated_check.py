"""Real Strata, Git, private Runner, persistent pause and owner-controlled publication."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import time

from coding_check import decide, kind, project, require_edit


def fixture(repo):
    repo.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")

    def git(*args):
        return subprocess.check_output(["git", "-c", "core.autocrlf=false", "-c", "user.name=Fixture",
                                        "-c", "user.email=fixture@example.invalid", *args], cwd=repo, env=env)

    git("init", "-q")
    n = secrets.randbelow(400) + 200
    content = "def combine(base, extra):\n    return base - extra\n"
    (repo / "billing.py").write_bytes(content.encode())
    (repo / "api.py").write_bytes(b"from billing import combine\n\ndef invoice(price, delivery):\n    return combine(price, delivery)\n")
    (repo / "test_order.py").write_bytes((
        "from pathlib import Path\nimport unittest, os, tempfile\nfrom api import invoice\n\n"
        "class OrderTests(unittest.TestCase):\n    def test_total(self):\n"
        "        self.assertNotIn('MIAO_DAEMON_TOKEN', os.environ)\n"
        "        self.assertNotIn('MIAO_STRATA_KEY', os.environ)\n"
        "        Path('generated.log').write_text(tempfile.gettempdir())\n"
        f"        self.assertEqual(invoice({n}, 13), {n + 13})\n").encode())
    git("add", ".")
    git("commit", "-qm", "fixture")
    before = "# local edit\n" + content
    (repo / "billing.py").write_bytes(before.encode())
    (repo / "notes.txt").write_bytes(b"staged")
    git("add", "notes.txt")
    (repo / "草稿.txt").write_bytes(b"untracked")
    (repo / ".env").write_bytes(b"NOT_A_SECRET=omitted")
    return git, before, before.replace("base - extra", "base + extra")


TASK = ("先调用 symbol_lookup 查询 invoice，沿其调用关系定位实际实现，再用 read_file 读取目标文件。"
        "修复订单把运费减掉的错误，只改实现里一个减号为加号，保留其他所有内容。"
        "使用 edit_files，expected_sha256 填 read，不要修改接口、测试或其他文件。检查后简短总结。")


def check(base):
    repo = base / "repo"
    git, before, after = fixture(repo)
    staged, unstaged = git("diff", "--cached"), git("diff")
    with project(base) as api:
        assert "qwen4" in api("models")
        hits = api("project/symbols?q=invoice")
        assert any(f["name"] == "combine" and f["path"] == "billing.py" for f in hits["callees"]), hits
        assert any(f["name"] == "combine" for f in api("project/context?q=invoice")["items"])
        print("PASS source index and cross-module context")
        run = api("sessions/work/messages?async=1", {"mode": "isolated", "text": TASK,
                  "message_id": "private", "test_profile": "pytest"}, expect=202)
        path = "runs/" + run["id"]
        api(path + "/pause", {})
        deadline = time.monotonic() + 45
        while (paused := api(path))["state"] in ("ready", "inferring") and time.monotonic() < deadline:
            time.sleep(.08)
        assert paused["state"] == "paused", paused
        work = Path(paused["isolation"]["workspace"])
        assert (work / "草稿.txt").is_file() and not (work / ".env").exists()
        assert (work / "billing.py").read_bytes() == before.encode()
        api(path + "/discard", {}, expect=409)
        print("PASS private snapshot, hidden file exclusion and pause")
    with project(base) as api:
        assert api(path)["state"] == "paused"
        edit = api(path + "/resume", {})
        require_edit(edit, work, {"billing.py": after})
        events = api(path + "/events")
        assert any(e["kind"] == "project_context" and e["body"]["items"] for e in events)
        assert any(e["kind"] == "dispatched" and e["body"]["name"] == "symbol_lookup" for e in events), edit
        assert edit["plan"][0]["state"] == "active" and edit["plan"][-1]["id"] == "review"
        test = decide(api, edit, True)
        assert kind(test, "bg_start") == {"profile": "pytest"}
        assert (work / "billing.py").read_bytes() == after.encode()
        assert (repo / "billing.py").read_bytes() == before.encode() and not api("changes")
        print("PASS restart, Qwen4 plan, symbol lookup, approved private edit")
        assert "base +" in api("project/symbols?q=combine&run_id=" + run["id"])["definitions"][0]["snippet"]
        assert "base -" in api("project/symbols?q=combine")["definitions"][0]["snippet"]
        done = decide(api, test, True)
        assert done["state"] == "completed" and done["review"]["verdict"] == "pass", done
        assert all(s["state"] == "completed" for s in done["plan"])
        job = api("jobs/" + test["pending"]["id"])
        assert job["exit_code"] == 0 and "1 passed" in job["stdout_tail"], job
        assert api("jobs/" + test["pending"]["id"] + "/logs")["text"]
        assert Path((work / "generated.log").read_text()).is_relative_to(work.parent / "build")
        assert not (repo / "generated.log").exists()
        preview = api(path + "/isolation")
        assert [f["path"] for f in preview["files"] if f["eligible"]] == ["billing.py"], preview
        assert "generated.log" in [f["path"] for f in preview["files"] if f["reason"] == "unrecorded"]
        print("PASS isolated pytest, private logs, independent Qwen4 review, excluded test artifact")
        pub = api(path + "/publish", {})
        require_edit(pub, repo, {"billing.py": after})
        api(path + "/discard", {}, expect=409)
        api(path + "/publish", {}, expect=409)
        (repo / "billing.py").write_bytes(b"# owner changed\n")
        assert "conflict" in decide(api, pub, True)["answer"]
        assert (repo / "billing.py").read_bytes() == b"# owner changed\n" and not api("changes")
        (repo / "billing.py").write_bytes(before.encode())
        pub = api(path + "/publish", {})
        require_edit(pub, repo, {"billing.py": after})
        assert decide(api, pub, True)["state"] == "completed"
        assert api(path)["published"] and (repo / "billing.py").read_bytes() == after.encode()
        api(path + "/publish", {}, expect=409)
        change, = api("changes")
        undo = api("changes/" + change["change_id"] + "/rollback", {})
        assert kind(undo, "rollback_changes") == {"change_id": change["change_id"]}
        decide(api, undo, True)
        assert git("diff", "--cached") == staged and git("diff") == unstaged
        assert (repo / "草稿.txt").read_bytes() == b"untracked"
        assert api(path + "/discard", {})["discarded"] and not work.parent.exists()
        assert api(path)["discarded"]
        print("PASS conflict, approved publication, rollback and explicit discard")


def stage_fixture(base):
    repo = base / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "--template=", "-q"], cwd=repo, check=True)
    values = [("north.py", "NORTH", 100 + secrets.randbelow(700)),
              ("south.py", "SOUTH", 1000 + secrets.randbelow(700))]
    for path, var, _ in values:
        (repo / path).write_bytes(f"{var} = 0\n".encode())
    (_, _, n), (_, _, s) = values
    (repo / "test_stage.py").write_bytes((
        "import unittest\nfrom north import NORTH\nfrom south import SOUTH\n\n"
        "class Stages(unittest.TestCase):\n    def test_valid_stage(self):\n"
        f"        self.assertIn((NORTH, SOUTH), [({n}, 0), ({n}, {s})])\n").encode())
    task = ("严格按以下两个独立交付项依次实施，每项仅编辑一个文件，每项单独验收。"
            "请将计划明确分为两项。每项先 read_file，再用 edit_files，expected_sha256 填 read。"
            "每项通过自动测试后用文字汇报本项结果并停止，等待系统切换下一项。禁止修改其他文件。\n"
            f"第一项，仅修改 north.py，将 NORTH = 0 改为 NORTH = {n}。\n"
            f"第二项，仅修改 south.py，将 SOUTH = 0 改为 SOUTH = {s}。")
    return repo, values, task


def stages(base):
    repo, values, task = stage_fixture(base)
    with project(base) as api:
        run = api("sessions/phases/messages", {"mode": "isolated", "message_id": "stages", "text": task})
        path = "runs/" + run["id"]
        assert len(run["plan"]) == 3, run
        work = Path(run["isolation"]["workspace"])
        for i, (file, var, value) in enumerate(values):
            assert run["plan"][i]["state"] == "active", run
            require_edit(run, work, {file: f"{var} = {value}\n"})
            test = decide(api, run, True)
            assert kind(test, "bg_start") == {"profile": "python_unittest"}
            run = decide(api, test, True)
            step = run["plan"][i]
            assert step["state"] == "completed" and step["job_id"] == test["pending"]["id"], run
            assert (repo / file).read_bytes() == f"{var} = 0\n".encode()
        assert run["state"] == "completed" and run["review"]["verdict"] == "pass", run
        results = [e["body"] for e in api(path + "/events") if e["kind"] == "test_result"]
        assert [item["exit_code"] for item in results] == [0, 0]
        evidence, = [e["body"] for e in api(path + "/events") if e["kind"] == "review_context"]
        assert any("assertIn" in t["snippet"] for t in evidence["tests"]), evidence
        assert len(api(path + "/isolation")["files"]) == 2
        assert api(path + "/discard", {})["discarded"]
        print("PASS Qwen4 sequential milestones, two scoped approvals and independent test receipts")


def typescript(base):
    repo = base / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "--template=", "-q"], cwd=repo, check=True)
    number = 100 + secrets.randbelow(800)
    before = 'export function taxRate(): number {\n    return "' + str(number) + '";\n}\n'
    after = before.replace('"', '')
    (repo / "tax.ts").write_bytes(before.encode())
    (repo / "invoice.ts").write_bytes(b'import { taxRate } from "./tax";\n'
                                      b'export function invoice(amount: number) { return amount + taxRate(); }\n')
    config = {"compilerOptions": {"strict": True}, "files": ["tax.ts", "invoice.ts"]}
    (repo / "tsconfig.json").write_text(json.dumps(config), encoding="utf-8")
    with project(base) as api:
        hits = api("project/symbols?q=taxRate")
        assert hits["impact"][0]["name"] == "invoice", hits
        tsc, = [item for item in api("test-profiles") if item["name"] == "tsc"]
        assert tsc["available"], "set MIAO_TSC_JS to the absolute TypeScript bin/tsc path"
        check = api("tests", {"profile": "tsc"})
        assert kind(check, "bg_start") == {"profile": "tsc"}
        binding = check["pending"]["body"]["binding"]
        assert binding == {key: tsc[key] for key in ("command", "args", "timeout_ms")}
        assert binding["args"][1:] == ["--noEmit", "--pretty", "false"]
        decide(api, check, True)
        assert "TS2322" in api("jobs/" + check["pending"]["id"])["stdout_tail"]
        task = ("用 symbol_lookup 查 invoice，沿调用链定位其依赖函数的 TS2322 错误。只需删除返回数值外面的双引号，"
                "数字、类型标注和其他代码均须保留。先 read_file，使用 edit_files，expected_sha256 填 read。"
                "审批后报告 tsc 的实际结果。")
        run = api("sessions/ts/messages", {"mode": "isolated", "message_id": "ts", "test_profile": "tsc", "text": task})
        work = Path(run["isolation"]["workspace"])
        require_edit(run, work, {"tax.ts": after})
        test = decide(api, run, True)
        assert kind(test, "bg_start") == {"profile": "tsc"} and test["pending"]["body"]["binding"] == binding
        assert (work / "tax.ts").read_bytes() == after.encode()
        done = decide(api, test, True)
        assert api("jobs/" + test["pending"]["id"])["exit_code"] == 0
        assert (repo / "tax.ts").read_bytes() == before.encode() and not list(work.glob("*.js"))
        assert done["state"] == "completed" and done["review"]["verdict"] == "pass", done
        assert api("runs/" + done["id"] + "/discard", {})["discarded"]
        print("PASS Qwen4 isolated TypeScript TS2322 repair, tsc --noEmit and review")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--typescript", action="store_true", help="also run the real Node and TypeScript scenario")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="Miao 隔离 ") as folder:
        check(Path(folder))
    with tempfile.TemporaryDirectory(prefix="Miao 分步 ") as folder:
        stages(Path(folder))
    if args.typescript:
        with tempfile.TemporaryDirectory(prefix="Miao TypeScript ") as folder:
            typescript(Path(folder))
