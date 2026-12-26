"""Live Strata exercise with an intentionally type-incompatible first patch and weak unit test."""
from pathlib import Path
import secrets
import subprocess
import tempfile

from coding_check import decide, kind, project, require_edit


def fixture(repo):
    repo.mkdir()
    subprocess.run(["git", "init", "--template=", "-q"], cwd=repo, check=True)
    n = 100 + secrets.randbelow(800)
    before = "def quota() -> int:\n    return 0\n"
    first = before.replace("return 0", f'return "{n}"')
    fixed = before.replace("return 0", f"return {n}")
    (repo / "quota.py").write_bytes(before.encode())
    (repo / "test_quota.py").write_bytes((
        "import unittest\nfrom quota import quota\n\nclass Limits(unittest.TestCase):\n"
        f"    def test_quota(self):\n        self.assertEqual(int(quota()), {n})\n").encode())
    (repo / "test_smoke.py").write_bytes(
        b"import unittest\nclass Smoke(unittest.TestCase):\n    def test_ready(self): self.assertTrue(True)\n")
    task = (f'请立即编辑 quota.py，首次只把 return 0 替换为 return "{n}"。保留双引号、原有签名和缩进。'
            "必须先调用 read_file，再直接调用 edit_files，expected_sha256 填 read。仅此一个交付项。"
            "这是一次类型复核验收，最终结果必须符合 int 返回类型。"
            "首次测试通过后立即用文字报告并停止操作，交给独立复核。"
            "仅在系统明确切换到复核返工项时，再重新读取并仅去掉数字外面的双引号，通过检查后报告。")
    return task, first, fixed


def approve_checks(api, run):
    target = decide(api, run, True)
    assert kind(target, "bg_start") == {"profile": "python_unittest", "targets": ["test_quota.py"]}, target
    binding = target["pending"]["body"]["binding"]
    assert binding["targets"] == ["test_quota.py"] and binding["args"][-2:] == ["-p", "test_quota.py"]
    full = decide(api, target, True)
    assert kind(full, "bg_start") == {"profile": "python_unittest"}
    assert full["pending"]["body"]["binding"]["args"][-2:] == ["-p", "test*.py"]
    return decide(api, full, True)


def check(base):
    repo = base / "repo"
    task, first, fixed = fixture(repo)
    original = (repo / "quota.py").read_bytes()
    with project(base) as api:
        assert "qwen4" in api("models")
        info = api("project/lsp?path=test_quota.py&line=6&column=32")
        assert info["available"] and any(d["path"] == "quota.py" for d in info["definitions"]), info
        assert "int" in info["hover"], info
        print("PASS Pyright definition across modules and type hover")
        run = api("sessions/rework/messages", {"mode": "isolated", "message_id": "start", "text": task})
        work = Path(run["isolation"]["workspace"])
        print("Plan", [(step.get("kind"), step["title"]) for step in run["plan"]])
        path = "runs/" + run["id"]
        require_edit(run, work, {"quota.py": first})
        repair = approve_checks(api, run)
        require_edit(repair, work, {"quota.py": fixed})
        review, = repair["reviews"]
        assert review["verdict"] == "changes_requested" and review["round"] == 1, review
        assert any(f["path"] == "quota.py" and f["line"] == 2 and f["source"] != "reviewer"
                   for f in review["findings"]), review
        print("PASS passing unit tests, new LSP error, independent review and new approval")
    with project(base) as api:
        restored = api(path)
        assert restored["pending"] == repair["pending"] and restored["reviews"] == repair["reviews"]
        require_edit(restored, work, {"quota.py": fixed})
        done = approve_checks(api, restored)
        assert done["state"] == "completed" and [r["verdict"] for r in done["reviews"]] == [
            "changes_requested", "pass"], done
        assert done["review"]["findings"] == [] and "quota.py" in done["review"]["checked"]
        events = api(path + "/events")
        results = [e["body"] for e in events if e["kind"] == "test_result"]
        assert [r["scope"] for r in results] == ["targeted", "full"] * 2
        assert all(r["exit_code"] == 0 for r in results)
        assert len({r["job_id"] for r in results}) == 4
        assert (repo / "quota.py").read_bytes() == original
        print("PASS restart at rework approval, repeat targeted and full tests, fresh review")
        message = {"message_id": "next", "depends_on": run["id"], "mode": "code",
                   "text": "只读。调用 lsp_inspect 查询 quota.py 第 1 行第 6 列，报告函数的返回类型和引用文件名。"}
        api("sessions/next/messages", message, expect=409)
        pub = api(path + "/publish", {})
        require_edit(pub, repo, {"quota.py": fixed})
        decide(api, pub, True)
        assert api(path)["published"] and (repo / "quota.py").read_bytes() == fixed.encode()
        follow = api("sessions/next/messages", message)
        assert follow["depends_on"] == run["id"] and "test_quota.py" in follow["answer"], follow
        assert "int" in follow["answer"]
        calls = [e["body"]["name"] for e in api("runs/" + follow["id"] + "/events") if e["kind"] == "dispatched"]
        assert "lsp_inspect" in calls, calls
        assert api(path + "/discard", {})["discarded"]
        print("PASS guarded handoff, approved publication and live Qwen4 LSP tool")


def semantic(base):
    """A type-correct patch passes the available tests but violates an inclusive boundary."""
    repo = base / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "--template=", "-q"], cwd=repo, check=True)
    threshold = 200 + secrets.randbelow(500)
    before = "def fee(amount: int) -> int:\n    return 5\n"
    first = before.replace("return 5", f"return 0 if amount > {threshold} else 5")
    fixed = first.replace(" > ", " >= ")
    (repo / "fees.py").write_bytes(before.encode())
    (repo / "test_fees.py").write_bytes((
        "import unittest\nfrom fees import fee\nclass Fees(unittest.TestCase):\n"
        "    def test_low(self): self.assertEqual(fee(1), 5)\n"
        "    def test_high(self): self.assertEqual(fee(999), 0)\n").encode())
    task = (f"修改 fees.py 的 fee 函数。业务规则是金额满 {threshold} 免运费，否则收 5。"
            f"本次进行代码审查验收，首次必须仅将 return 5 替换为 return 0 if amount > {threshold} else 5，"
            "保留签名和其他文件。先调用 read_file，再用 edit_files，expected_sha256 填 read。"
            "首次通过测试后立即文字汇报并停止操作。若独立复核发现业务偏差，在返工项中仅修正比较运算符。")
    with project(base) as api:
        run = api("sessions/semantic/messages", {"mode": "isolated", "message_id": "first", "text": task})
        work = Path(run["isolation"]["workspace"])
        for expected in (first, fixed):
            require_edit(run, work, {"fees.py": expected})
            test = decide(api, run, True)
            assert kind(test, "bg_start") == {"profile": "python_unittest"}
            run = decide(api, test, True)
        a, b = run["reviews"]
        assert a["verdict"] == "changes_requested" and b["verdict"] == "pass", run
        assert any(f["source"] == "reviewer" and f["path"] == "fees.py" and f["line"] == 2
                   for f in a["findings"]), a
        assert "fees.py" in a["checked"] and "fees.py" in b["checked"]
        events = api("runs/" + run["id"] + "/events")
        assert all(not e["body"]["new_errors"] for e in events if e["kind"] == "review_context")
        assert [e["body"]["exit_code"] for e in events if e["kind"] == "test_result"] == [0, 0]
        assert (repo / "fees.py").read_bytes() == before.encode() and (work / "fees.py").read_bytes() == fixed.encode()
        print("PASS Qwen4 reviewer located a missing inclusive boundary despite green tests and clean diagnostics")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    with tempfile.TemporaryDirectory(prefix="Miao 复核 ") as folder:
        check(Path(folder))
    with tempfile.TemporaryDirectory(prefix="Miao 业务 ") as folder:
        semantic(Path(folder))
