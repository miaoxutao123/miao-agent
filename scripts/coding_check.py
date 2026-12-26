"""Exercise the actual local Qwen4, Git, Rust edits, Python tests and guarded rollback."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile

from demo import fetch, port
from local import STRATA, services
from providers import CLOUD


@contextmanager
def project(base, cloud=False, *, expose_process=False, kimi_proxy=None, catalog=None):
    gw, ag = port(), port()
    while gw == ag:
        ag = port()
    cfg = json.loads((CLOUD if cloud else STRATA).read_text(encoding="utf-8"))
    cfg["listen"] = f"127.0.0.1:{gw}"
    if cloud and kimi_proxy:
        cfg["kimi_proxy"] = kimi_proxy
    config = base / "gateway.json"
    config.write_text(json.dumps(cfg), encoding="utf-8")
    owner = secrets.token_urlsafe(32)
    with services(base / "repo", base, config, cfg, owner, port=ag, strata=True, cloud=cloud,
                  context_tokens=32768 if cloud else None, catalog=catalog) as processes:
        def api(path, body=None, expect=200):
            return fetch(f"http://127.0.0.1:{ag}/v1/" + path, owner, body, expect, timeout=180)
        api.owner, api.port = owner, ag
        if expose_process:
            api.gateway, api.daemon = processes
        yield api


def decide(api, run, allow):
    op = run["pending"]
    return api(f"runs/{run['id']}/approvals/{op['id']}", {"fingerprint": op["fingerprint"], "allow": allow})


def submit(api, prompt):
    return api("sessions/code/messages", {"message_id": secrets.token_hex(8), "mode": "code", "text": prompt})


def kind(run, name):
    assert run["state"] == "waiting" and run["pending"]["body"]["name"] == name, run
    return run["pending"]["body"]["arguments"]


def require_edit(run, repo, expected):
    edits = kind(run, "edit_files")["edits"]
    assert len(edits) == len(expected) and {e["path"] for e in edits} == expected.keys(), edits
    for edit in edits:
        path = repo / edit["path"]
        text = path.read_text(encoding="utf-8")
        assert edit["expected_sha256"] == sha256(path.read_bytes()).hexdigest(), edit
        assert text.count(edit["old"]) == 1
        assert text.replace(edit["old"], edit["new"]) == expected[edit["path"]], edit


def check(base):
    repo = base / "repo"
    repo.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    def git(*args):
        return subprocess.check_output(["git", "-c", "core.autocrlf=false", "-c", "user.name=Fixture",
                                        "-c", "user.email=fixture@example.invalid", *args], cwd=repo, env=env)

    def write(name, text):
        (repo / name).write_text(text, encoding="utf-8", newline="\n")

    n = 100 + secrets.randbelow(700)
    before = {"maths.py": "# keep local\n\ndef add(a, b):\n    return a - b\n",
              "api.py": "from maths import add\n\ndef price(x):\n    return add(x, 0)\n"}
    correct = {"maths.py": before["maths.py"].replace("a - b", "a + b"),
               "api.py": before["api.py"].replace("x, 0", f"x, {n}")}
    git("init", "-q")
    write("maths.py", before["maths.py"].split("\n\n")[1])
    write("api.py", before["api.py"])
    write("test_price.py", "import unittest\nfrom api import price\n\nclass Prices(unittest.TestCase):\n"
          f"    def test_price(self):\n        self.assertEqual(price(11), {n + 11})\n")
    git("add", ".")
    git("commit", "-qm", "temporary fixture")
    write("maths.py", before["maths.py"])
    write("notes.txt", "owner staged\n")
    git("add", "notes.txt")
    write("草稿.txt", "owner untracked\n")
    original_index = git("diff", "--cached")
    original_diff = git("diff")
    with project(base) as api:
        assert "qwen4" in api("models")
        assert "notes.txt" in api("git/status")["status"]
        diff = api("git/diff")
        assert "keep local" in diff["unstaged"] and "owner staged" in diff["staged"]
        run = submit(api, "先用 git_status 和 git_diff 查看当前改动，只读。请指出已暂存文件和已修改的 Python 文件名。")
        assert run["state"] == "completed" and all(p in run["answer"] for p in ("notes.txt", "maths.py")), run
        calls = {e["body"]["name"] for e in api("runs/" + run["id"] + "/events") if e["kind"] == "dispatched"}
        assert {"git_status", "git_diff"} <= calls
        print("PASS git status, staged and unstaged diffs")
        prompt = ("先分别用 read_file 读取 maths.py 和 api.py，然后用一次 edit_files 提交两处修改。"
                  f"maths.py 中 a - b 改为 a + b。api.py 中 add(x, 0) 改为 add(x, {n})。"
                  "保留注释及所有其他内容。两个 expected_sha256 都填 read。完成后报告实际测试结果。")
        run = submit(api, prompt)
        require_edit(run, repo, correct)
        assert git("diff") == original_diff
        print("PASS one version-bound proposal, no pre-approval mutation")
    with project(base) as api:
        assert api("runs/" + run["id"])["pending"] == run["pending"]
        test = decide(api, run, True)
        assert kind(test, "bg_start") == {"profile": "python_unittest"}
        assert all((repo / k).read_bytes() == v.encode() for k, v in correct.items())
        changes = api("changes")
        change = changes[0]["change_id"]
        assert len(changes) == 1 and len(changes[0]["files"]) == 2
        done = decide(api, test, True)
        assert done["state"] == "completed", done
        events = api(f"runs/{run['id']}/events")
        result, = [e["body"] for e in events if e["kind"] == "test_result"]
        assert result["exit_code"] == 0 and "Ran 1 test" in result["stderr_tail"], result
        assert api("jobs/" + result["job_id"])["state"] == "succeeded"
        print("PASS restart, approved batch and real unittest receipt")
        assert change in api("sessions/code/export")["markdown"]
        rows = [json.loads(line) for line in api("sessions/code/export?format=jsonl")["jsonl"].splitlines()]
        assert sum("run" in row for row in rows) == 2
        assert api("usage")["models"][0]["input_tokens"] > 0
        print("PASS Markdown, JSONL and real model usage")
        undo = api("changes/" + change + "/rollback", {})
        assert kind(undo, "rollback_changes") == {"change_id": change}
        write("api.py", "# user changed\n" + correct["api.py"])
        conflict = decide(api, undo, True)
        assert "conflict" in conflict["answer"], conflict
        assert (repo / "maths.py").read_text() == correct["maths.py"]
        assert (repo / "api.py").read_text().startswith("# user changed")
        print("PASS changed file prevents whole rollback")
        write("api.py", correct["api.py"])
        retry = api("changes/" + change + "/rollback", {})
        restored = decide(api, retry, True)
        assert restored["state"] == "completed" and api("changes")[0]["rolled_back"], restored
        assert git("diff") == original_diff and git("diff", "--cached") == original_index
        assert (repo / "草稿.txt").read_bytes() == b"owner untracked\n"
        api("changes/" + change + "/rollback", {}, expect=409)
        print("PASS rollback preserved staged, untracked and owner changes")
        test = api("tests", {})
        assert kind(test, "bg_start") == {"profile": "python_unittest"}
        failed = decide(api, test, True)
        assert "tests_failed" in failed["answer"], failed
        print("PASS failed test on restored original code")
        run = api("tests", {})
        assert api("runs/" + run["id"] + "/cancel", {})["state"] == "cancelled"
        op = run["pending"]
        api(f"runs/{run['id']}/approvals/{op['id']}", {"fingerprint": op["fingerprint"], "allow": True}, expect=409)
        print("PASS cancelled approval cannot be used")
        # The hidden expected value is available to the model only from the failing test.
        wanted = 2000 + secrets.randbelow(3000)
        write("maths.py", correct["maths.py"])
        write("api.py", correct["api.py"])
        write("revision.py", "REVISION = 0\n")
        write("test_revision.py", "import unittest\nfrom revision import REVISION\n\n"
              f"class Revision(unittest.TestCase):\n    def test_revision(self):\n        self.assertEqual(REVISION, {wanted})\n")
        run = api("sessions/fix/messages", {"message_id": "repair", "mode": "code",
                  "text": "先只读取 revision.py，将 REVISION 从 0 改为 1。等待自动测试。"
                  "若测试失败，从 AssertionError 中找出真实期望值，再读 revision.py，修正并复测。"
                  "只能编辑 revision.py，禁止读取或改写测试文件，最后报告实际结果。"})
        for value in (1, wanted):
            require_edit(run, repo, {"revision.py": f"REVISION = {value}\n"})
            run = decide(api, run, True)
            assert kind(run, "bg_start") == {"profile": "python_unittest"}
            run = decide(api, run, True)
        assert run["state"] == "completed", run
        events = api(f"runs/{run['id']}/events")
        assert [e["body"]["exit_code"] for e in events if e["kind"] == "test_result"] == [1, 0]
        assert {e["body"]["path"] for e in events if e["kind"] == "read_version"} == {"revision.py"}
        print("PASS real failure, diagnostic-driven repair, two tests passed")
        write("invoice.py", "def total(subtotal, delivery):\n    return subtotal - delivery\n")
        write("test_invoice.py", "import unittest\nfrom invoice import total\n\nclass Invoice(unittest.TestCase):\n"
              "    def test_delivery(self):\n        self.assertEqual(total(70, 9), 79)\n")
        found = api("sessions/locate/messages", {"message_id": "locate", "mode": "code",
                    "text": "仓库里订单总额把配送费减掉了。定位 total 函数，只修复这一处运算符，"
                    "不修改测试或其他文件。使用现有接口，最后报告实际验证结果。"})
        require_edit(found, repo, {"invoice.py": "def total(subtotal, delivery):\n    return subtotal + delivery\n"})
        review = decide(api, found, True)
        assert kind(review, "bg_start") == {"profile": "python_unittest"}
        done = decide(api, review, True)
        assert done["state"] == "completed", done
        events = api(f"runs/{found['id']}/events")
        assert any(e["kind"] == "test_result" and e["body"]["exit_code"] == 0
                   and "Ran 3 tests" in e["body"]["stderr_tail"] for e in events)
        print("PASS locate unmentioned file, repair and run three tests")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    with tempfile.TemporaryDirectory(prefix="Miao 编码 ") as folder:
        check(Path(folder))
