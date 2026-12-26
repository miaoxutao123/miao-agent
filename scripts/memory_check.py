"""Recall real declarations offline, optionally verifying three live Qwen4 sessions."""
import argparse
import asyncio
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import tempfile
from time import perf_counter

from discovery_cases import BEFORE, HUMANIZE
from engineering_cases import ROOT

sys.path.insert(0, str(ROOT / "agentflow"))
from miao.clients import encode
from miao.isolation import SKIP_DIRS, link
from miao.project_memory import _read
from miao.store import Store

# Sample first lines, not a full language parser. Keep the answer out of the key and query.
PATTERNS = {
    ".c": r"(?:\w+[ \t*]+)+([A-Za-z_]\w*)\s*\(",
    ".go": r"func\s+(?:\([^)]*\)\s+)?([A-Za-z_]\w*)\s*\(",
    ".py": r"\s*(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\(",
    ".rs": r"\s*(?:pub\s+)?(?:async\s+)?fn\s+([A-Za-z_]\w*)\s*[(<]",
    ".js": r"\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_]\w*)\s*\(",
    ".ts": r"\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_]\w*)\s*\(",
}


def declarations(repo):
    names = {}
    for folder, dirs, files in repo.walk():
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS
                         and not link(folder / d) and not (folder / d / ".git").exists())
        for name in sorted(files):
            file = folder / name
            pattern = PATTERNS.get(file.suffix)
            if not pattern:
                continue
            path = file.relative_to(repo).as_posix()
            try:
                data = _read(repo, path)
                text = data.decode("utf-8-sig")
            except (OSError, ValueError):
                continue
            digest = sha256(data).hexdigest()
            for index, line in enumerate(text.splitlines(), 1):
                match = re.match(pattern, line)
                if match and len(match[1]) >= 3 and len(line.encode()) <= 2048:
                    names.setdefault(match[1], []).append((path, index, digest))
    return names


def sample(rows, limit):
    if len(rows) <= limit:
        return rows
    return [rows[i * (len(rows)-1) // (limit - 1)] for i in range(limit)]


def live_check(base, repo, samples):
    """Restart both services. A random citation key never appears in the question or source."""
    import secrets
    from urllib.parse import quote
    from coding_check import project

    name, (filename, line, digest) = samples[len(samples) // 2]
    copy = base / "repo" / filename
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_bytes(_read(repo, filename))
    key = "TAG-" + secrets.token_hex(5)
    question = (f"请仅从本轮项目记忆引用中，找出 {name} 的声明对应的 key 字段，"
                "只抄写该字段原文。若本轮没有项目记忆引用，仅回答 EMPTY。不要调用工具。")
    assert key not in question and key.encode() not in copy.read_bytes()

    def ask(api, session, valid):
        run = api(f"sessions/{session}/messages", {"message_id": "recall", "text": question,
                                                 "role_or_model": "model:qwen4"})
        events = api("runs/" + run["id"] + "/events")
        assert run["state"] == "completed" and not run["pending"], session
        assert {e["body"]["model"] for e in events if e["kind"] == "model"} == {"qwen4"}
        assert not any(e["kind"] in {"approval", "dispatched"} for e in events)
        receipts = [e["body"]["sources"] for e in events if e["kind"] == "memory_recall"]
        assert receipts == ([[{"key": key, "sha256": digest}]] if valid else []), session
        answer = run["answer"]
        expected = key if valid else "EMPTY"
        assert expected in answer and (key in answer) == valid, (session, expected, answer[:100])

    with project(base) as api:
        card = api("memory", {"key": key, "path": filename, "start": line, "sha256": digest})
        ask(api, "first", True)
    with project(base) as api:
        assert api("memory")["items"] == [card]
        ask(api, "restarted", True)
        copy.write_bytes(copy.read_bytes() + b"\n")
        expired = api("memory?q=" + quote(name))
        assert not expired["items"] and expired["stale"][0]["reason"] == "source_changed"
        ask(api, "expired", False)
        assert api("memory/forget", {"key": key}) == {"deleted": 1} and not api("memory")["items"]
    return {"model": "qwen4", "sessions": 3, "restarts": 1, "source": filename,
            "line": line, "sha256": digest, "random_key_before_restart": True,
            "random_key_after_restart": True, "stale_answer_empty": True, "dispatched": 0, "cleared": True}


async def run(args, base):
    repo = args.repo
    if repo:
        repo = repo.resolve(strict=True)
        identity = repo.name
    else:
        repo = base / "source"
        for path, text in BEFORE.read(HUMANIZE).items():
            dest = repo / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(text.encode("utf-8"))
        identity = HUMANIZE + "@" + BEFORE.commit

    names = declarations(repo)
    eligible = [(name, rows[0]) for name, rows in names.items() if len(rows) == 1]
    notes = sample(eligible, args.limit)
    if not notes:
        raise ValueError("no unique matching declarations")
    manifest = sha256(encode(notes).encode()).hexdigest()
    start = perf_counter()
    path = base / "flow.db"
    owner = Store(path, repo, "recall")
    try:
        for i, (_, (filename, line, digest)) in enumerate(notes):
            await owner.memory.save({"key": "note-" + str(i), "path": filename, "start": line, "sha256": digest})
    finally:
        owner.db.close()

    written = perf_counter()
    reopened = Store(path, repo, "recall")
    durations, sizes, positions = [], [], []
    try:
        memory = reopened.memory
        for name, goal in sample(notes, args.probes):
            t = perf_counter()
            recalled = await memory.recall("请定位 " + name + " 的声明")
            durations.append((perf_counter() - t) * 1000)
            sizes.append(len(encode(recalled).encode()))
            positions.append(next((i for i, row in enumerate(recalled, 1)
                                   if (row["path"], row["start"], row["sha256"]) == goal), None))

        name, (filename, line, digest) = notes[0]
        copy = base / "isolated"
        changed = copy / filename
        changed.parent.mkdir(parents=True, exist_ok=True)
        changed.write_bytes(_read(repo, filename) + b"\n")
        stale = await memory.recall(name, root=copy)
        assert not any(row["path"] == filename for row in stale)
        assert sha256(_read(repo, filename)).hexdigest() == digest
        assert memory.forget({"all": True})["deleted"] == len(notes)
        assert not await memory.recall(name)
        assert not reopened.db.execute("SELECT 1 FROM operations").fetchone()
        assert max(sizes) <= 4096
        report = {"source": identity, "manifest_sha256": manifest, "mode": "strata" if args.strata else "offline",
                "reopened": True,
                "files": len({info[0] for _, info in notes}), "notes": len(notes),
                "unique_declarations": len(eligible), "ambiguous_names_excluded": len(names)-len(eligible),
                "probes": len(positions), "top1": positions.count(1), "top4": len(positions)-positions.count(None),
                "changed_source_filtered": True, "cleared": True, "max_bytes": max(sizes),
                "write_s": round(written-start, 3), "mean_recall_ms": round(sum(durations)/len(durations), 2),
                "max_recall_ms": round(max(durations), 2)}
    finally:
        reopened.db.close()
    if args.strata:
        report["live"] = live_check(base / "local", repo, notes)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strata", action="store_true", help="also ask local Qwen4 in three sessions")
    parser.add_argument("--repo", type=Path, help="optional local open-source checkout, read-only")
    parser.add_argument("--limit", type=int, default=1000)
    parser.add_argument("--probes", type=int, default=64)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not __debug__ or min(args.limit, args.probes) < 2:
        parser.error("use normal Python and at least 2 notes and probes")
    with tempfile.TemporaryDirectory(prefix="Miao memory ") as temp:
        result = asyncio.run(run(args, Path(temp).resolve()))
    print(encode(result))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if result["top4"] != result["probes"]:
        raise SystemExit(1)
