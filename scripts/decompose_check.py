"""Local Qwen4 decomposition, cross-restart approvals and downstream fan-in on a disposable project."""
import argparse
from contextlib import suppress
import os
from pathlib import Path
import tempfile

if __name__ == "__main__":
    for key in ("OPENAI_API_KEY", "MIAO_OPENAI_KEY"):
        with suppress(KeyError):
            del os.environ[key]

from autonomous_check import member, wait
from coding_check import decide, project, require_edit
from parallel_check import fixture, test_approval


def exercise(base, args):
    repo = base / "repo"
    body, expected = fixture(repo)
    north, south = ("north.py", "south.py")
    n, s = (int(expected[name].split()[-1]) for name in (north, south))
    seed = {"seed.py": "EPOCH = 1\n"}
    wrong = {north: f"NORTH = {n+1}\n", south: f"SOUTH = {s+1}\n"}
    (repo / "seed.py").write_bytes(b"EPOCH = 0\n")
    (repo / "test_limits.py").write_bytes((
        "import unittest\nfrom seed import EPOCH\nfrom north import NORTH\nfrom south import SOUTH\nfrom total import TOTAL\n\n"
        "class Limits(unittest.TestCase):\n    def test_snapshot(self):\n"
        "        self.assertEqual(EPOCH, 1)\n"
        f"        self.assertIn((NORTH, SOUTH, TOTAL), [(0, 0, 0), ({n}, 0, 0), (0, {s}, 0), ({n}, {s}, {n+s})])\n"
    ).encode())
    original = {p.name: p.read_bytes() for p in repo.iterdir() if p.is_file()}
    initial = {"id": "seed", "text": "只修改 seed.py，将 EPOCH 设为 1。先读文件再调用 edit_files，保留空格和换行。"}
    failed = {"id": "regions", "depends_on": ["seed"], "model": "qwen4", "text": (
        f"只修改 north.py 与 south.py。将 NORTH 设为 {n+1}、SOUTH 设为 {s+1}。仅改这两个整数。"
        "先分别 read_file 读取这两个文件，再调用一次 edit_files，必须在同一批里同时提交这两个文件。"
        "expected_sha256 均填 read，保持原格式和换行。不改测试。无论自动验证成功或失败都立即报告并停止。")}
    total = body["tasks"][-1] | {"id": "total", "depends_on": ["regions"]}
    body.update(tasks=[initial, failed, total], concurrency=1 if args.serial else 2, max_retries=1, max_reworks=0,
                title=(f"在 EPOCH 已就绪后完成两个互相独立的区域交付，north.py 中 NORTH 的正确终值为 {n}，"
                       f"south.py 中 SOUTH 的正确终值为 {s}。这两项必须能并行独立验收。合计由下游 total 完成。禁止修改测试。"))

    def verify(root, updates):
        assert {p.name for p in root.iterdir() if p.name not in (".git", "__pycache__")} == original.keys()
        for name, before in original.items():
            path = root / name
            assert path.resolve() == path and path.stat().st_nlink == 1
            assert path.read_bytes() == (updates[name].encode() if name in updates else before), name

    def execute(api, edit, inherited, updates, success=True):
        work = Path(edit["isolation"]["workspace"]).resolve()
        assert work.is_relative_to(base.resolve() / "isolations" / edit["id"])
        verify(work, inherited)
        require_edit(edit, work, updates)
        check = decide(api, edit, True)
        test_approval(check)
        verify(work, inherited | updates)
        result = decide(api, check, True)
        assert result["state"] == "completed", result["state"]
        assert result["review"]["verdict"] == ("pass" if success else "changes_requested")
        events = api("runs/" + result["id"] + "/events")
        assert {e["body"]["model"] for e in events if e["kind"] == "model"} == {"qwen4"}
        receipt, = [e["body"] for e in events if e["kind"] == "test_result"]
        assert (receipt["exit_code"] == 0) == success
        verify(work, inherited | updates)

    with project(base) as api:
        group = api("parallel", body)
        route = "parallel/" + group["id"]
        passed = wait(api, group, "seed")
        execute(api, passed, {}, seed)
        old = wait(api, group, "regions")
        execute(api, old, seed, wrong, success=False)
        rejected = api(route)
        assert member(rejected, "regions")["can_decompose"] and not member(rejected, "total")["run_id"]
        print("PASS retained parent and approved failing multi-file edit", flush=True)
        request = {"task": "regions", "run_id": old["id"], "message_id": "split", "model": "qwen4"}
        plan = api(route + "/decompose", request)
        assert plan == api(route + "/decompose", request) and plan["planner_model"] == "qwen4"
        assert plan["analysis"]["kind"] == "test" and plan["analysis"]["test"]["exit_code"] != 0
        assert {e["path"]: e["failed"] for e in plan["previous_edits"]} == wrong
        assert api(route)["revision"] == 0 and api(route)["retries_left"] == 1
        tasks = plan["tasks"]
        print("Qwen4 proposed", [(t["id"], t["depends_on"], t["text"][:160]) for t in tasks], flush=True)
        assert len(tasks) == 2 and all(not t["depends_on"] for t in tasks)
        names = {}
        for name, target in ((north, n), (south, s)):
            matches = [t for t in tasks if name in t["text"] and str(target) in t["text"]]
            assert len(matches) == 1, name
            task = matches[0]
            names[task["id"]] = name
            task["text"] += f" 仅修改 {name}。从新副本重新 read_file，再用 edit_files，只改该整数并保留格式与换行。"
        assert len(names) == 2
        confirm = {k: plan[k] for k in ("task", "run_id", "decomposition_id", "tasks")}
        assert api(route + "/retry", confirm)["revision"] == 1
        active = tasks[:body["concurrency"]]
        approvals = {t["id"]: wait(api, group, t["id"]) for t in active}
        assert all(r["pending"]["fingerprint"] != old["pending"]["fingerprint"] for r in approvals.values())
        print("PASS editable split into two independent branches with fresh approvals", flush=True)

    with project(base) as api:
        resumed = api(route + "/retry", confirm)
        assert resumed["revision"] == 1 and resumed["retries_left"] == 0
        assert member(resumed, "seed")["run_id"] == passed["id"]
        assert member(resumed, "total")["depends_on"] == [t["id"] for t in tasks]
        assert member(resumed, "total")["state"] == "queued"
        for task in tasks:
            key = task["id"]
            assert member(resumed, key)["depends_on"] == ["seed"]
            edit = wait(api, group, key)
            if prior := approvals.get(key):
                assert (edit["id"], edit["pending"]) == (prior["id"], prior["pending"])
            api(f"runs/{edit['id']}/approvals/{edit['pending']['id']}",
                {"allow": True, "fingerprint": old["pending"]["fingerprint"]}, expect=409)
            assert not member(api(route), "total")["run_id"]
            name = names[key]
            execute(api, edit, seed, {name: expected[name]})
        print("PASS restart, unchanged approvals and rejection of obsolete parent fingerprints", flush=True)
        execute(api, wait(api, group, "total"), seed | {p: expected[p] for p in (north, south)},
                {"total.py": expected["total.py"]})
        done = api(route)
        assert done["state"] == "ready_to_merge" and done["quality"]["runs"] == 5
        assert done["decompositions"][0]["original"]["run_id"] == old["id"]
        assert {f["path"] for f in api(route + "/diff")["files"]} == (seed | expected).keys()
        if args.app or args.tui:
            from decomposition_clients_check import inspect_clients
            inspect_clients(api, done, args.app, args.tui, args.shots)
        verify(repo, {})
        assert api(route + "/discard", {})["state"] == "discarded"
        assert not list((base / "isolations").iterdir())
        print("PASS downstream fan-in, original bytes, attempt history and cleanup", flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", action="store_true")
    parser.add_argument("--app", action="store_true")
    parser.add_argument("--tui", action="store_true")
    parser.add_argument("--shots", type=Path)
    with tempfile.TemporaryDirectory(prefix="Miao split ") as directory:
        exercise(Path(directory), parser.parse_args())
