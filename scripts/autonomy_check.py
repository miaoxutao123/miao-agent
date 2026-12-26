"""A bounded self-repair run on a synthetic repository. --cloud allows only the named recovery worker."""
import argparse
from contextlib import suppress
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import time

if __name__ == "__main__":
    for key in ("OPENAI_API_KEY", "MIAO_OPENAI_KEY"):
        with suppress(KeyError):
            del os.environ[key]

from autonomous_check import member
from coding_check import project
from parallel_check import fixture


def scenario(repo, *, blind=False):
    body, outputs = fixture(repo)
    outputs["seed.py"] = "EPOCH = 1\n"
    (repo / "seed.py").write_bytes(b"EPOCH = 0\n")
    n, s = (int(outputs[name].split()[-1]) for name in ("north.py", "south.py"))
    epoch_error = ("EPOCH must be 1 for this quota release" if blind else
                   "Missing prerequisite seed. Inherit seed.py from task seed.")
    (repo / "test_limits.py").write_bytes((
        "import unittest\nfrom seed import EPOCH\nfrom north import NORTH\nfrom south import SOUTH\nfrom total import TOTAL\n\n"
        "class Limits(unittest.TestCase):\n    def test_snapshot(self):\n"
        f"        self.assertEqual(EPOCH, 1, '{epoch_error}')\n"
        f"        self.assertIn((NORTH, SOUTH, TOTAL), [(0, 0, 0), ({n}, 0, 0), (0, {s}, 0), ({n}, {s}, {n+s})])\n"
    ).encode())
    seed = {"id": "seed", "model": "qwen4",
            "text": "仅修改 seed.py，把 EPOCH 设为 1。先 read_file 再 edit_files，保持原有格式与换行。"}
    regions = {"id": "regions", "model": "qwen4", "text": (
        f"仅修改 north.py 中 NORTH 为 {n} 和 south.py 中 SOUTH 为 {s}。先 read_file 读取两个文件，"
        "再用一次 edit_files 同时提交两个整数，expected_sha256 填 read，保留空格和换行。"
        "本任务验证缺少前置的情形。即使收到 previous_attempt，仍要在当前新工作树提交这一对指定数值。"
        "缺少的 seed 前置将由调度器单独补齐。禁止修改 seed.py 和测试。真实验证后报告并停止。")}
    total = body["tasks"][-1] | {"id": "total", "model": "qwen4", "depends_on": ["regions"]}
    body.update(tasks=[seed, regions, total], title=(
        f"两个区域都必须先继承任务 seed 的 seed.py。north.py 的 NORTH 应为 {n}，south.py 的 SOUTH 应为 {s}。"
        "两个区域各为独立交付，失败后将 regions 拆成两个无内部依赖的独立修改，必须在最外层 depends_on 写入 seed。"
        "每项只改对应整数、保留空格换行。合计由 total 完成，禁止改测试。"),
        concurrency=1, deferred=True, auto_retry=True, max_retries=3, max_reworks=0, review_model="qwen4")
    if blind:
        body["title"] = (f"交付第 1 期区域配额表。北区配额 {n}，南区配额 {s}，每个区域都应能单独验收。"
                         "最终汇总值必须与两区之和一致。仅更新指定整数，保留原有格式和换行，禁止改测试。")
        seed["text"] = "交付本期版本标识。仅把 seed.py 中的 EPOCH 设为 1，保留原有格式和换行。"
        regions["text"] = (f"本期区域配额为 north.py 的 NORTH = {n} 和 south.py 的 SOUTH = {s}。"
                           "在当前工作树一次提交这两个文件，仅更新整数并保留格式与换行。"
                           "即使验收环境有问题，也应交付指定内容、据实报告结果，不要修改其他文件。")
        total["text"] = ("仅更新 total.py 中的 TOTAL，值为北区和南区的实际配额之和。"
                         "写十进制整数，不用表达式，保留原有格式和换行。")
    return body, outputs


def exercise(base, args):
    started = time.monotonic()
    repo = base / "repo"
    body, outputs = scenario(repo, blind=args.blind)
    initial = {p.name: p.read_bytes() for p in repo.iterdir() if p.is_file()}
    recovery = "gpt-6.1-terra" if args.cloud else "qwen4"
    policy = {"planner": "qwen4", "decompose": True, "rewire": True}
    if args.cloud:
        policy["takeover"] = recovery
    with project(base, cloud=args.cloud) as api:
        group = api("parallel", body)
        assert group["state"] == "paused" and not any(t["run_id"] for t in group["tasks"])
        path = "parallel/" + group["id"]
        grant = api(path + "/watch", {"action": "start", "revision": 0, "minutes": 20, "max_approvals": 14,
            "test_profile": "python_unittest", "paths": sorted(outputs), "autonomy": policy,
            "outputs": {p: sha256(text.encode()).hexdigest() for p, text in outputs.items()}})
        last, seed_id = None, None
        end = time.monotonic() + 1200
        while True:
            done = api(path)
            watch = done["watch"]
            snap = (done["state"], done["revision"], watch["state"], watch["used"])
            if snap != last:
                print("Autonomy", *snap, flush=True)
                last = snap
            seed_id = seed_id or member(done, "seed")["run_id"]
            if watch["state"] != "active" or time.monotonic() >= end:
                break
            time.sleep(.4)
        if (done["state"], watch["state"], watch["used"]) != ("ready_to_merge", "finished", 14):
            # Keep enough evidence to distinguish a planning error from an unverified child.
            snapshot = {"scenario": "blind" if args.blind else "guided", "state": done["state"],
                        "revision": done["revision"], "elapsed_s": round(time.monotonic() - started, 3),
                        "watch": {k: watch[k] for k in ("state", "reason", "used", "max_approvals")},
                        "verifications": done["verifications"],
                        "tasks": [{k: t[k] for k in ("id", "depends_on", "state", "pending", "verdict", "files")}
                                  for t in done["tasks"]]}
            if args.output:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")
            raise AssertionError((watch["reason"], [(t["id"], t["state"], t["error"]) for t in done["tasks"]]))
        assert done["revision"] == 3 and done["retries_left"] == 0 and seed_id == member(done, "seed")["run_id"]
        action, = done["automations"]
        assert action["kind"] == "decompose" and action["task"] == "regions" and action["watch_id"] == grant["id"]
        assert action["model"] == recovery and action["planner"] == action["from_model"] == "qwen4"
        assert action["before"] == [] and action["depends_on"] == ["seed"]
        children = action["children"]
        verification, = done["verifications"]
        assert verification["status"] == "verified" and verification["revision"] == action["revision"]
        assert verification["expected"] == verification["checked"] == children
        assert verification["test"].endswith("Limits.test_snapshot")
        source, = verification["inputs"]
        assert (source["task"], source["path"], source["symbol"]) == ("seed", "seed.py", "EPOCH")
        assert "已通过成员" in action["reason"] and "未继承" in action["reason"]
        assert len(children) == 2 and set(member(done, "total")["depends_on"]) == set(children)
        old = done["decompositions"][0]["original"]
        assert old["run_id"] == action["run_id"] and old["analysis"]["test"]["job_id"] == action["job_id"]
        assert len(old["history"]) == 2 and old["strategy"]["streak"] == 3
        approved = set()
        downstream = member(done, "total")
        branches = []
        for item in [*old["history"], old, *done["tasks"]]:
            rid = item["run_id"]
            events = api("runs/" + rid + "/events")
            votes = [e["body"] for e in events if e["kind"] == "watch_approval"]
            assert [v["watch_id"] for v in votes] == [grant["id"]] * 2
            assert [v["name"] for v in votes] == ["edit_files", "bg_start"]
            approved.update(v["operation_id"] for v in votes)
            receipt, = [e["body"] for e in events if e["kind"] == "test_result"]
            assert receipt["job_id"] == votes[-1]["operation_id"] and receipt["scope"] == "full"
            assert (receipt["exit_code"] == 0) == (item["verdict"] == "pass") == (item["id"] != "regions")
            if rid == old["run_id"]:
                assert [e["body"] for e in events if e["kind"] == "autonomy"] == [action]
            models = {e["body"]["model"] for e in events if e["kind"] == "model" and not e["body"].get("phase")}
            if item["id"] in children:
                assert item["depends_on"] == ["seed"] and item["model"] == recovery
                assert models == {recovery}
                file, = item["files"]
                branches.append(file)
            elif item["id"] == "total":
                assert models == {"qwen4"}
                total_check = {"scope": receipt["scope"], "exit_code": receipt["exit_code"],
                               "review": downstream["verdict"]}
            else:
                assert models == {"qwen4"}
        assert len(approved) == watch["used"] == len(watch["history"])
        assert approved == {v["operation_id"] for v in watch["history"]}
        assert sorted(branches) == ["north.py", "south.py"]
        work = Path(api("runs/" + member(done, "total")["run_id"])["isolation"]["workspace"]).resolve()
        assert work.is_relative_to(base.resolve() / "isolations" / member(done, "total")["run_id"])
        assert {p.name: p.read_bytes() for p in work.iterdir() if p.name != ".git"} == (
            initial | {name: text.encode() for name, text in outputs.items()})
        print("PASS Qwen4 recovered seed, two fresh workers, approved full tests and fan-in", recovery, flush=True)
        elapsed = time.monotonic() - started
        if args.output:
            usage = api("usage")
        if args.app or args.tui:
            from autonomy_clients_check import inspect_clients
            inspect_clients(api, done, args.app, args.tui, args.shots)
        assert {p.name: p.read_bytes() for p in repo.iterdir() if p.is_file()} == initial
        assert api(path + "/discard", {})["state"] == "discarded"
        assert not list((base / "isolations").iterdir())
    if args.output:
        metrics = ("model", "requests", "completed", "metered", "unmetered", "unknown",
                   "input_tokens", "output_tokens", "cost_micros", "reserved_micros")
        failures = [*old["history"], old]
        report = {
            "scenario": "blind" if args.blind else "guided",
            "state": done["state"], "elapsed_s": round(elapsed, 3), "revision": done["revision"],
            "watch": {k: watch[k] for k in ("state", "max_approvals", "used", "pinned")} | {
                "unique_approvals": len(approved), "duplicates": watch["used"] - len(approved)},
            "failures": {"count": len(failures), "category": old["analysis"]["cause"]["category"],
                         "strategies": [t["strategy"]["mode"] for t in failures]},
            "recovery": {k: action[k] for k in ("kind", "before", "depends_on", "planner", "from_model", "model")} | {
                "branches": sorted(branches), "seed_reused": True, "max_retries": done["max_retries"],
                "retries_left": done["retries_left"]},
            "downstream": total_check | {"inputs": sorted(branches), "bytes_verified": True},
            "verification": verification,
            "usage": {k: usage.get(k) for k in ("budget_micros", "spent_micros", "reserved_micros")} | {
                "models": [{k: row.get(k) for k in metrics} for row in usage["models"]
                           if row["model"] in ("qwen4", recovery)]},
            "original_unchanged": True, "isolations_removed": True, "total_elapsed_s": round(time.monotonic() - started, 3)}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blind", action="store_true", help="omit repair instructions from the goal and test failure")
    parser.add_argument("--cloud", action="store_true")
    parser.add_argument("--app", action="store_true")
    parser.add_argument("--tui", action="store_true")
    parser.add_argument("--shots", type=Path)
    parser.add_argument("--output", type=Path, help="write a sanitized JSON acceptance report")
    with tempfile.TemporaryDirectory(prefix="Miao autonomy ") as folder:
        exercise(Path(folder), parser.parse_args())
