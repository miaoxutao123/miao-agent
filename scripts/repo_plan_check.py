"""Check static coverage and each deferred task graph without executing any project code."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agentflow"))
from miao.orchestration import graph
from miao import recursive_plan
from miao.repo_plan import SLICE_BYTES, plan


def validate(root, report):
    files = {f["path"]: f for f in report["files"]}
    tasks = {t["id"]: t for t in report["tasks"]}
    covered = {key: t["id"] for t in tasks.values() for key in t["files"]}
    assert files and files.keys() == covered.keys()
    assert len(files) == len(report["files"]) == sum(len(t["files"]) for t in tasks.values())
    assert len(files) == report["summary"]["covered"] == report["summary"]["files"]
    assert len(tasks) == len(report["tasks"])
    chunks = {key: [] for key in files}
    for task in tasks.values():
        for part in task["slices"]:
            assert covered[part["path"]] == task["id"]
            chunks[part["path"]].append(part)
    assert sum(map(len, chunks.values())) == report["summary"]["slices"]
    biggest = 0
    for key, f in files.items():
        data = (root / key).read_bytes()
        assert sha256(data).hexdigest() == f["sha256"], key
        offset = 0
        line = 1
        assert chunks[key], key
        for part in chunks[key]:
            assert part["offset"] == offset and part["start_line"] == line, key
            assert 0 <= part["bytes"] <= report["summary"]["slice_limit"] == SLICE_BYTES
            biggest = max(biggest, part["bytes"])
            end = offset + part["bytes"]
            block = data[offset:end]
            assert len(block) == part["bytes"] and (block or not data)
            assert sha256(block).hexdigest() == part["sha256"], key
            assert data[end - 1:end + 1] != b"\r\n"
            text = block.decode("utf8").replace("\r\n", "\n").replace("\r", "\n")
            line += text.count("\n")
            assert part["end_line"] == line - int(text.endswith("\n")), key
            offset = end
        assert offset == len(data), key
    assert biggest == report["summary"]["max_slice_bytes"]
    expected = {key: set() for key in tasks}
    for edge in report["edges"]:
        source, target = covered[edge["from"]], covered[edge["to"]]
        if source != target:
            expected[source].add(target)
        assert edge["line"] is None or edge["line"] > 0
    seen = set()
    for batch in report["batches"]:
        members = set(batch["members"])
        assert 1 <= len(members) == len(batch["members"]) <= 6 and not members & seen
        required = {dep for key in members for dep in expected[key]} - members
        assert required == set(batch["requires"]) and required <= seen
        assert set(batch["external"]) <= members
        if draft := batch["draft"]:
            assert draft["deferred"] and [r["id"] for r in graph(draft)["tasks"]] == batch["members"]
            for item in draft["tasks"]:
                outside = set(batch["external"].get(item["id"], []))
                deps = expected[item["id"]]
                assert outside == deps - members
                assert set(item["depends_on"]) == deps & members
        else:
            assert len(batch["members"]) == len(tasks) == 1
        for key in batch["members"]:
            assert set(tasks[key]["depends_on"]) == expected[key]
        seen.update(batch["members"])
    assert seen == tasks.keys()


def validate_recursive(root, report, tree):
    assert tree["snapshot"] == report["snapshot"]
    tasks = {row["id"]: row for row in tree["tasks"]}
    assert [row["depends_on"] for row in report["tasks"]] == [row["depends_on"] for row in tree["tasks"]]
    completed = {key for key, row in tasks.items() if row["status"] == "completed"}
    nodes = {row["id"]: row for row in tree["leaves"] + tree["splits"]}
    reachable = set()
    for task in tasks.values():
        for source in task["sources"]:
            stack = [g["root"] for g in source["groups"]]
            while stack:
                key = stack.pop()
                node = nodes[key]
                assert key not in reachable and node["task"] == task["id"] and node["path"] == source["path"]
                reachable.add(key)
                stack.extend(node.get("children", []))
    assert reachable == nodes.keys()
    assembled = {f["path"]: bytearray() for f in report["files"]}
    for leaf in tree["leaves"]:
        assert leaf["bytes"] <= tree["policy"]["budget"]
        assert leaf["id"] in tasks[leaf["task"]]["leaves"]
        assert (leaf["status"] != "blocked") == (set(leaf["depends_on"]) <= completed)
        data = assembled[leaf["path"]]
        assert len(data) == leaf["offset"]
        data.extend(recursive_plan.read_leaf(root, leaf).encode("utf-8"))
    for f in report["files"]:
        assert sha256(assembled[f["path"]]).hexdigest() == f["sha256"]
    assert tree["ready"] == [leaf["id"] for leaf in tree["leaves"] if leaf["status"] == "ready"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--recursive", action="store_true", help="verify the recursive evidence tree")
    parser.add_argument("--budget", type=int, help="source bytes per leaf")
    parser.add_argument("--resume", type=Path, help="saved recursive report or checkpoint JSON")
    parser.add_argument("--feedback", type=Path, help="JSON array of verified worker outcomes")
    args = parser.parse_args()
    if not __debug__ or not args.root.is_dir():
        parser.error("pass a project directory without python -O")
    report = plan(args.root)
    validate(args.root, report)
    if args.recursive or args.resume or args.feedback or args.budget is not None:
        options = {}
        if args.budget is not None:
            options["budget"] = args.budget
        if args.resume:
            saved = json.loads(args.resume.read_text(encoding="utf-8-sig"))
            options["checkpoint"] = saved.get("checkpoint", saved)
        if args.feedback:
            options["feedback"] = json.loads(args.feedback.read_text(encoding="utf-8-sig"))
        tree = recursive_plan.plan(args.root, options, report=report)
        validate_recursive(args.root, report, tree)
        report = tree
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False))


if __name__ == "__main__":
    main()
