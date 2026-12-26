"""Run local Qwen4 against a temporary DAG. Approve only byte-checked fixture edits and tests."""
import argparse
from pathlib import Path
import tempfile

from autonomous_check import member, wait
from coding_check import decide, project, require_edit
from parallel_check import fixture, test_approval


def exercise(base, args):
    repo = base / "repo"
    body, expected = fixture(repo)
    initial = {p.name: p.read_bytes() for p in repo.iterdir() if p.is_file()}
    north, south, total = body["tasks"]
    north.update(id="north", model="qwen4")
    total.update(id="total", depends_on=["north"], model="qwen4")
    body.update(tasks=[north, total], max_reworks=0, max_retries=1,
                title="更新两个区域的配额，每个区域独立交付测试中允许的非零数值，最后将两者相加写入合计。禁止修改测试。")
    right = int(expected["south.py"].split()[-1])
    bad = f"SOUTH = {right+1}\n"
    south.update(id="south", model="qwen4", text=(
        f"只修改 south.py。必须将 SOUTH = 0 改为 {bad.strip()}，保持空格和换行。"
        "先 read_file 再调用 edit_files 一次，expected_sha256 填 read。禁止修改其他文件。"
        "验证由系统执行，无论成败都不再编辑，简短报告后停止。"))

    def verify(root, updates):
        assert {p.name for p in root.iterdir() if p.name not in (".git", "__pycache__")} == initial.keys()
        for name, content in initial.items():
            assert (root / name).read_bytes() == (updates[name].encode() if name in updates else content), name

    with project(base) as api:
        group = api("parallel", body)
        route = "parallel/" + group["id"]

        def execute(edit, name, text, inherited=None):
            root = Path(edit["isolation"]["workspace"]).resolve()
            assert root.is_relative_to(base.resolve() / "isolations" / edit["id"])
            verify(root, inherited or {})
            require_edit(edit, root, {name: text})
            check = decide(api, edit, True)
            test_approval(check)
            verify(root, (inherited or {}) | {name: text})
            result = decide(api, check, True)
            events = api("runs/" + result["id"] + "/events")
            assert {e["body"]["model"] for e in events if e["kind"] == "model"} == {"qwen4"}
            test, = [e["body"] for e in events if e["kind"] == "test_result"]
            assert (test["exit_code"] == 0) == (text == expected[name])
            assert result["state"] == "completed"
            assert result["review"]["verdict"] == ("pass" if text == expected[name] else "changes_requested")
            return result

        first = wait(api, group, "north")
        request = {"message_id": "add-south", "revision": 0, "add": [south],
                   "dependencies": {"total": ["north", "south"]}}
        api(route + "/revise", request | {"dependencies": {"north": ["south"]}}, expect=409)
        amended = api(route + "/revise", request)
        assert amended["revision"] == api(route + "/revise", request)["revision"] == 1
        assert member(amended, "total")["depends_on"] == ["north", "south"]
        assert api("runs/" + first["id"])["pending"] == first["pending"]
        print("PASS live DAG extension, downstream rewire, active approval preserved", flush=True)
        execute(first, "north.py", expected["north.py"])
        old = wait(api, group, "south")
        execute(old, "south.py", bad)
        blocked = api(route)
        assert member(blocked, "total")["run_id"] is None and member(blocked, "south")["can_retry"]
        request = {"message_id": "suggest", "task": "south", "run_id": old["id"], "model": "qwen4"}
        repair = api(route + "/repair", request)
        assert repair == api(route + "/repair", request) and repair["planner_model"] == "qwen4"
        assert repair["analysis"]["kind"] == "test" and repair["analysis"]["test"]["exit_code"] != 0
        assert str(right) in repair["analysis"]["summary"]
        print("Qwen4 evidence-based repair", repair["reason"][:256], repair["text"][:256], flush=True)
        assert "south.py" in repair["text"] and str(right) in repair["text"]
        assert api(route)["retries_left"] == 1 and api(route)["revision"] == 1
        confirm = {k: repair[k] for k in ("repair_id", "task", "run_id")}
        confirm.update(depends_on=[], text=repair["text"] + " 仅修改 south.py。先读取，再用 edit_files，保留空格和换行。")
        assert api(route + "/retry", confirm)["revision"] == api(route + "/retry", confirm)["revision"] == 2
        new = wait(api, group, "south")
        assert new["id"] != old["id"] and new["pending"]["fingerprint"] != old["pending"]["fingerprint"]
        api(f"runs/{new['id']}/approvals/{new['pending']['id']}",
            {"fingerprint": old["pending"]["fingerprint"], "allow": True}, expect=409)
        execute(new, "south.py", expected["south.py"])
        print("PASS failed check, model repair preview, one retry and fresh approval", flush=True)
        inherited = {name: expected[name] for name in ("north.py", "south.py")}
        execute(wait(api, group, "total"), "total.py", expected["total.py"], inherited)
        done = api(route)
        assert done["state"] == "ready_to_merge" and done["retries_left"] == 0
        assert member(done, "north")["run_id"] == first["id"]
        assert member(done, "south")["history"][0]["repair_id"] == repair["repair_id"]
        assert {f["path"] for f in api(route + "/diff")["files"]} == expected.keys()
        if args.app or args.tui:
            from dynamic_clients_check import inspect_clients
            inspect_clients(api, done, args.app, args.tui, args.shots)
        verify(repo, {})
        assert api(route + "/discard", {})["state"] == "discarded"
        assert not list((base / "isolations").iterdir())
        print("PASS retained branch, inherited fan-in, repair audit and cleanup", flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    parser = argparse.ArgumentParser()
    parser.add_argument("--app", action="store_true")
    parser.add_argument("--tui", action="store_true")
    parser.add_argument("--shots", type=Path)
    with tempfile.TemporaryDirectory(prefix="Miao dynamic ") as folder:
        exercise(Path(folder), parser.parse_args())
