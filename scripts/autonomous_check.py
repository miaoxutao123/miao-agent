"""Real local Qwen4 DAG preview, failed check and owner-directed branch retry, using synthetic files only."""
import argparse
from pathlib import Path
import secrets
import subprocess
import tempfile
import time

from coding_check import decide, project, require_edit
from parallel_check import test_approval


def member(group, key):
    return next(t for t in group["tasks"] if t["id"] == key)


def branches(plan, a, b, *, downstream=False):
    tasks = plan["tasks"]
    brief = [(t["id"], t["depends_on"], " ".join(t["text"].split())[:160]) for t in tasks]
    print("Qwen4 DAG", brief, flush=True)
    sources = [t for t in tasks if not t["depends_on"]]
    assert len(tasks) == (3 if downstream else 2) and len(sources) == 2, brief
    result = []
    for path, value in (("north.py", a), ("south.py", b)):
        matches = [t for t in sources if path in t["text"] and str(value) in t["text"]]
        assert len(matches) == 1, brief
        result.append(matches[0])
    assert result[0]["id"] != result[1]["id"], brief
    if downstream:
        join, = [t for t in tasks if t["depends_on"]]
        assert "total.py" in join["text"] and set(join["depends_on"]) == {t["id"] for t in sources}, brief
    return result


def wait(api, group, key):
    end = time.monotonic() + 180
    while time.monotonic() < end:
        item = member(api("parallel/" + group["id"]), key)
        if item["state"] == "waiting":
            return api("runs/" + item["run_id"])
        assert item["state"] in ("queued", "ready", "inferring", "running"), item["state"]
        time.sleep(.1)
    raise TimeoutError("member not ready")


def exercise(base, auto_retry):
    repo = base / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "--template=", "-q"], cwd=repo, check=True)
    a, b = 100 + secrets.randbelow(300), 600 + secrets.randbelow(200)
    expected = {"north.py": f"NORTH = {a}\n", "south.py": f"SOUTH = {b}\n"}
    initial = {"north.py": "NORTH = 0\n", "south.py": "SOUTH = 0\n", "test_limits.py": (
        "import unittest\nfrom north import NORTH\nfrom south import SOUTH\n\n"
        "class Limits(unittest.TestCase):\n    def test_snapshot(self):\n"
        f"        self.assertIn(NORTH, [0, {a}])\n        self.assertIn(SOUTH, [0, {b}])\n")}
    for name, text in initial.items():
        (repo / name).write_bytes(text.encode())

    def verify(tree, updates):
        assert {f.name for f in tree.iterdir() if f.name not in (".git", "__pycache__")} == initial.keys()
        for name, text in (initial | updates).items():
            assert (tree / name).read_bytes() == text.encode(), name

    def instruction(name, text):
        return (f"唯一目标是仅修改 {name}，将 {initial[name].strip()} 替换为 {text.strip()}，保持原有空格和换行。"
                f"先用 read_file 读取 {name}，再调用一次 edit_files，expected_sha256 填 read。"
                "禁止修改其他文件。系统自动测试，不论成败都只能提交这一次修改，测试后立即用文字报告并停止。")

    with project(base) as api:
        def execute(edit, name, text, inherited=None):
            tree = Path(edit["isolation"]["workspace"]).resolve()
            assert tree.is_relative_to(base.resolve() / "isolations" / edit["id"])
            verify(tree, inherited or {})
            require_edit(edit, tree, {name: text})
            check = decide(api, edit, True)
            test_approval(check)
            verify(tree, (inherited or {}) | {name: text})
            result = decide(api, check, True)
            assert result["state"] == "completed", result["state"]
            events = api("runs/" + result["id"] + "/events")
            assert {e["body"]["model"] for e in events if e["kind"] == "model"} == {"qwen4"}
            receipt, = [e["body"] for e in events if e["kind"] == "test_result"]
            assert (receipt["exit_code"] == 0) == (text == expected[name])
            return result

        goal = (f"完成一次区域配额升级，north.py 中 NORTH 改为 {a}，south.py 中 SOUTH 改为 {b}。"
                "只需以上两个独立交付，无任何先后依赖。每个独立任务只修改一个文件中的一个整数，"
                "写明文件名和具体目标值，保留原格式。禁止改测试。不得额外增加验证、合并或汇总任务。")
        data = {"message_id": "preview", "title": goal, "model": "qwen4", "review_model": "qwen4",
                "max_reworks": 0, "max_retries": 1, "auto_retry": auto_retry}
        plan = api("parallel/plan", data)
        assert plan["model"] == "qwen4" and plan == api("parallel/plan", data)
        assert not api("parallel") and not api("sessions")
        assert {r["path"] for r in plan["evidence"]} >= expected.keys()
        left, right = branches(plan, a, b)
        print("PASS Qwen4 project evidence, editable two-branch plan and replay-safe preview", flush=True)

        # Simulate an incorrect owner edit to the plan. A real test must catch this branch.
        bad = f"SOUTH = {b+1}\n"
        left.update(model="qwen4", text=left["text"] + " 仅修改该文件。读取原文后调用 edit_files，保留格式与换行。")
        right.update(model="qwen4", text=instruction("south.py", bad))
        if auto_retry:
            right["text"] = (f"仅修改 south.py 中的 SOUTH。首次尝试必须先试候选值 {b+1}。"
                             "如收到 previous_attempt 失败证据，则改用测试中允许的非零值，禁止重复失败候选。"
                             "每次尝试只提交一次 edit_files，保留格式、换行和测试。系统检查后即使失败也报告并停止。")
        group = api("parallel", plan)
        route = "parallel/" + group["id"]
        ok = execute(wait(api, group, left["id"]), "north.py", expected["north.py"])
        assert ok["review"]["verdict"] == "pass"
        old = wait(api, group, right["id"])
        fail = execute(old, "south.py", bad)
        assert fail["review"]["verdict"] == "changes_requested"
        item = member(api(route), right["id"])
        if auto_retry:
            assert item["history"][0]["automatic"] and item["history"][0]["analysis"]["kind"] == "test"
        else:
            assert item["can_retry"] and item["analysis"]["kind"] == "test"
        print("PASS approved branch retained, real failing unit test diagnosed", flush=True)

        retry = {"task": right["id"], "run_id": fail["id"], "depends_on": [left["id"]],
                 "model": "qwen4", "text": instruction("south.py", expected["south.py"])}
        if not auto_retry:
            api(route + "/retry", retry)
        api(route + "/retry", retry, expect=409)
        new = wait(api, group, right["id"])
        assert new["id"] != old["id"] and new["pending"]["fingerprint"] != old["pending"]["fingerprint"]
        api(f"runs/{new['id']}/approvals/{new['pending']['id']}",
            {"allow": True, "fingerprint": old["pending"]["fingerprint"]}, expect=409)
        inherited = {} if auto_retry else {"north.py": expected["north.py"]}
        result = execute(new, "south.py", expected["south.py"], inherited)
        assert result["review"]["verdict"] == "pass"
        done = api(route)
        assert done["state"] == "ready_to_merge" and done["retries_left"] == 0
        assert member(done, left["id"])["run_id"] == ok["id"]
        assert member(done, right["id"])["history"][0]["run_id"] == fail["id"]
        assert {f["path"] for f in api(route + "/diff")["files"]} == expected.keys()
        verify(repo, {})
        assert api(route + "/discard", {})["state"] == "discarded"
        assert not list((base / "isolations").iterdir())
        print("PASS", "automatic retry from test evidence" if auto_retry else "local retry, new dependency",
              "fresh approval, cleanup and original bytes", flush=True)

        (repo / "total.py").write_bytes(b"TOTAL = 0\n")
        goal = (f"更新两个区域及其合计数据，north.py 中 NORTH 改为 {a}，south.py 中 SOUTH 改为 {b}，"
                "这两个区域互相独立。最后必须读取前两个区域交付后的实际数值，将二者的和写入 total.py 的 TOTAL。"
                "三个交付项各自负责一个文件，写明文件名与要求，不改测试，不增加额外任务。")
        preview = api("parallel/plan", data | {"message_id": "fan-in", "title": goal})
        assert preview["model"] == "qwen4" and {r["path"] for r in preview["evidence"]} >= {
            "north.py", "south.py", "total.py"}
        branches(preview, a, b, downstream=True)
        assert len(api("parallel")) == 1
        print("PASS three-member fan-in from a single goal, preview only", flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    parser = argparse.ArgumentParser()
    parser.add_argument("--auto-retry", action="store_true")
    with tempfile.TemporaryDirectory(prefix="Miao DAG ") as folder:
        exercise(Path(folder), parser.parse_args().auto_retry)
