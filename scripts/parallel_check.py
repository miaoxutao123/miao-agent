"""Live Strata validation of independent worktrees, fan-in, review and atomic publication."""
import argparse
from pathlib import Path
import secrets
import subprocess
import tempfile
import time

from coding_check import decide, kind, project, require_edit


def fixture(repo):
    repo.mkdir()
    subprocess.run(["git", "init", "--template=", "-q"], cwd=repo, check=True)
    n, s = 120 + secrets.randbelow(200), 530 + secrets.randbelow(200)
    expected = {"north.py": f"NORTH = {n}\n", "south.py": f"SOUTH = {s}\n", "total.py": f"TOTAL = {n+s}\n"}
    tasks = []
    for i, (name, text) in enumerate(expected.items(), 1):
        var = text.split()[0]
        original = var + " = 0"
        (repo / name).write_bytes((original + "\n").encode())
        instruction = (f"将 {original} 替换为 {text.strip()}。" if i != 3 else
                       "先用 read_file 分别读 north.py 和 south.py 中已经交付的整数，把二者相加，"
                       "把 TOTAL = 0 中的 0 替换为计算出的十进制数字，不要写表达式。")
        task = (f"仅修改 {name}。{instruction}先用 read_file 读取 {name}，再调用 edit_files，"
                "expected_sha256 填 read，保留空格和换行，禁止修改测试。系统自动安排验证，通过后简短报告。")
        tasks.append({"id": f"A{i}", "text": task, "depends_on": ["A1", "A2"] if i == 3 else []})
    (repo / "test_limits.py").write_bytes((
        "import unittest\nfrom north import NORTH\nfrom south import SOUTH\nfrom total import TOTAL\n\n"
        "class Limits(unittest.TestCase):\n    def test_snapshot(self):\n"
        f"        self.assertIn((NORTH, SOUTH, TOTAL), [({n}, 0, 0), (0, {s}, 0), ({n}, {s}, {n+s})])\n").encode())
    return {"message_id": "parallel", "title": "区域配额与合计", "tasks": tasks,
            "test_profile": "python_unittest", "max_reworks": 1, "concurrency": 2}, expected


def wait(api, group, predicate):
    end = time.monotonic() + 200
    while True:
        group = api("parallel/" + group["id"])
        if predicate(group):
            return group
        if (group["state"] in ("blocked", "cancelled") or any(t["error"] for t in group["tasks"])
                or time.monotonic() > end):
            raise AssertionError(([(t["id"], t["error"]) for t in group["tasks"] if t["error"]], group["integration"]))
        time.sleep(.15)


def expect_run(api, group, item, name):
    run = api("runs/" + item["run_id"])
    kind(run, name)
    assert run["parallel"] == {"id": group["id"], "task": item.get("id")}, run
    return run


def approve_async(api, run):
    op = run["pending"]
    api(f"runs/{run['id']}/approvals/{op['id']}?async=1",
        {"fingerprint": op["fingerprint"], "allow": True}, expect=202)


def test_approval(run):
    assert kind(run, "bg_start") == {"profile": "python_unittest"}
    assert run["pending"]["body"]["binding"]["args"] == [
        "-I", "-B", "-X", "utf8", "-m", "unittest", "discover", "-s", ".", "-p", "test*.py"]


def reviewed(base, api, body, expected):
    group = api("parallel", body)
    gid = group["id"]
    path = "parallel/" + gid
    assert api("parallel", body)["id"] == gid
    api("parallel", body | {"concurrency": 1}, expect=409)
    api(path + "/integrate", {}, expect=409)
    group = wait(api, group, lambda g: all(t["state"] == "waiting" for t in g["tasks"][:2]))
    a, b, later = group["tasks"]
    assert later["state"] == "queued" and not later["run_id"]
    trees = []
    for task, name in zip((a, b), ("north.py", "south.py")):
        run = expect_run(api, group, task, "edit_files")
        work = Path(run["isolation"]["workspace"]).resolve()
        assert work.is_relative_to(base.resolve() / "isolations" / run["id"])
        trees.append(work)
        require_edit(run, work, {name: expected[name]})
        approve_async(api, run)
    assert trees[0] != trees[1]
    group = wait(api, group, lambda g: all(t["state"] == "waiting" and t["pending"] == "bg_start"
                                                for t in g["tasks"][:2]))
    assert (trees[0] / "south.py").read_bytes() == b"SOUTH = 0\n"
    assert (trees[1] / "north.py").read_bytes() == b"NORTH = 0\n"
    print("PASS two independent branches and parallel, version-bound approvals", flush=True)
    for task in group["tasks"][:2]:
        check = expect_run(api, group, task, "bg_start")
        test_approval(check)
        approve_async(api, check)
    group = wait(api, group, lambda g: g["tasks"][2]["state"] == "waiting")
    for task in group["tasks"][:2]:
        assert task["verdict"] == "pass"
        api("runs/" + task["run_id"] + "/publish", {}, expect=409)
    later = expect_run(api, group, group["tasks"][2], "edit_files")
    work = Path(later["isolation"]["workspace"])
    for name in ("north.py", "south.py"):
        assert (work / name).read_bytes() == expected[name].encode()
    require_edit(later, work, {"total.py": expected["total.py"]})
    check = decide(api, later, True)
    test_approval(check)
    result = decide(api, check, True)
    assert result["review"]["verdict"] == "pass", (result["review"], expected)
    group = wait(api, group, lambda g: g["state"] == "ready_to_merge")
    diff = api(path + "/diff")
    assert not diff["conflicts"] and {f["path"] for f in diff["files"]} == set(expected)
    print("PASS two reviewed inputs, inherited files and third agent computed the correct total", flush=True)
    group = api(path + "/integrate", {})
    group = wait(api, group, lambda g: g["integration"]["state"] == "waiting")
    merge = expect_run(api, group, group["integration"], "edit_files")
    require_edit(merge, Path(merge["isolation"]["workspace"]), expected)
    test = decide(api, merge, True)
    test_approval(test)
    done = decide(api, test, True)
    assert done["review"]["verdict"] == "pass" and done["state"] == "completed", done
    group = api(path)
    assert group["state"] == "reviewed" and group["quality"]["review_passed"] == 3, group
    assert api("quality")["review_passed"] == 4 and api("changes") == []
    print("PASS three-file integration, separate full suite, final review, quality", group["quality"], flush=True)
    return group


def check(base, app, tui, shots):
    repo = base / "repo"
    body, expected = fixture(repo)
    original = {p.name: p.read_bytes() for p in repo.iterdir() if p.is_file()}
    with project(base) as api:
        assert "qwen4" in api("models")
        group = reviewed(base, api, body, expected)
        assert all((repo / name).read_bytes() == text for name, text in original.items())
        if app:
            from parallel_app_check import inspect_app
            inspect_app(api, group, shots)
        if tui:
            from parallel_tui_check import inspect_tui
            inspect_tui(api, group, shots)
        publish = api("runs/" + group["integration"]["run_id"] + "/publish", {})
        require_edit(publish, repo, expected)
    with project(base) as api:
        path = "parallel/" + group["id"]
        assert api(path)["state"] == "reviewed"
        pending = api("runs/" + publish["id"])
        assert pending["pending"] == publish["pending"]
        require_edit(pending, repo, expected)
        api(path + "/discard", {}, expect=409)
        decide(api, pending, True)
        assert all((repo / name).read_bytes() == text.encode() for name, text in expected.items())
        assert api(path)["state"] == "published"
        assert len(api(path + "/diff")["files"]) == 3
        change, = api("changes")
        assert len(change["files"]) == 3
        undo = api("changes/" + change["change_id"] + "/rollback", {})
        assert kind(undo, "rollback_changes") == {"change_id": change["change_id"]}
        decide(api, undo, True)
        assert all((repo / name).read_bytes() == text for name, text in original.items())
        assert api(path + "/discard", {})["state"] == "discarded"
        assert not list((base / "isolations").iterdir())
        print("PASS restart, single owner publication, exact rollback and group cleanup")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", action="store_true")
    parser.add_argument("--tui", action="store_true")
    parser.add_argument("--shots", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="Miao 并行 ") as directory:
        check(Path(directory), args.app, args.tui, args.shots)
