"""Compare existing worktrees. A recommendation grants no right to publish."""
import asyncio
import json

from .candidates import changed_lines, patch_sha256, python_fingerprint, rank, recommend
from .quality import meter, passed
from .store import Conflict


def evidence(store, rid):
    run = store.run(rid)
    if (store.mode(rid) != "isolated" or run["state"] != "completed" or
            any(store.last(rid, k) for k in ("parallel", "discarded", "published", "manual_action"))):
        raise Conflict("仅能比较已完成、未发布且未清理的独立隔离任务")
    approved, edits, models, receipts = set(), set(), [], []
    check, review = "unknown", "unknown"
    for row in store.db.execute("""SELECT kind,body FROM events WHERE run_id=? AND kind IN
            ('model','approval','isolated_change','test_result','review') ORDER BY seq""", (rid,)):
        kind, item = row[0], json.loads(row[1])
        if kind == "model":
            receipts.append(item)
            if not item.get("phase"):
                models.append(item["model"])
        elif kind == "approval" and item["allowed"]:
            approved.add(item["operation_id"])
        elif kind == "isolated_change":
            edits.add(item["change_id"])
            check, review = "unknown", "unknown"
        elif kind == "test_result" and edits and item.get("scope", "full") == "full":
            if item.get("job_id") in approved:
                check = "pass" if passed(item) else "fail"
            review = "unknown"
        elif kind == "review":
            review = item["verdict"]
    return {"id": rid, "usage": meter(receipts), "model": ", ".join(dict.fromkeys(models)), "approved": bool(edits) and edits <= approved,
            "test": check, "review": review, "files": store.allowed_files(rid)}


def inspect(isolation, rows):
    common = None
    for row in rows:
        rid, versions = row["id"], row["files"]
        isolation.verify(rid, versions)
        _, meta = isolation._manifest(rid)
        tree = meta["head"], meta["files"]
        if common is not None and tree != common:
            raise Conflict("候选任务的原始文件或 Git 基线不同")
        common = tree
        counts, sources = [], []

        def measure(before, after):
            counts.append(changed_lines(before, after))
            sources.append(after)

        diff = isolation.preview(rid, versions, recorded_only=True, measure=measure)
        paths = [f["path"] for f in diff["files"]]
        row["files"] = {p: versions[p] for p in paths}
        if any(not f["eligible"] for f in diff["files"]) or set(paths) != {
                p for p, digest in versions.items() if meta["files"].get(p) != digest}:
            row["issue"] = "source_changed"
        elif None not in counts:
            row["changed_lines"] = sum(counts)
            if paths and all(path.endswith(".py") for path in paths):
                trees = {p: python_fingerprint(text) for p, text in zip(paths, sources, strict=True)}
                if all(trees.values()):
                    row["syntax"] = patch_sha256(trees)


async def compare(engine, ids, budget=None):
    if budget is None:
        budget = {}
    if (not isinstance(budget, dict) or budget.keys() - {"max_calls", "max_tokens", "limit"}
            or any(type(n) is not int or n < 0 for n in budget.values())
            or not 2 <= budget.get("limit", 4) <= 6):
        raise ValueError("invalid comparison budget")
    if (not isinstance(ids, list) or not 2 <= len(ids) <= 6
            or not all(isinstance(r, str) for r in ids) or len(set(ids)) != len(ids)):
        raise ValueError("expected two to six distinct runs")
    store = engine.store
    rows = [evidence(store, rid) for rid in ids]
    if len({(store.run(rid)["original"], store.profile(rid)) for rid in ids}) > 1:
        raise Conflict("请选择任务原文和测试预设相同的候选")
    try:
        await asyncio.to_thread(inspect, engine.spaces.isolated, rows)
    except OSError as exc:
        raise Conflict("无法读取候选工作树") from exc
    if any(store.last(rid, "published") or store.last(rid, "discarded") for rid in ids):
        raise Conflict("候选任务已发布或清理，请刷新")
    result = rank(rows)
    calls = sum(r["usage"]["model_calls"] for r in rows)
    metered = sum(r["usage"]["metered_calls"] for r in rows)
    tokens = sum(r["usage"]["total_tokens"] or 0 for r in rows) if calls == metered else None
    result["totals"] = {"calls": calls, "tokens": tokens}
    result["decision"] = recommend(rows, used_calls=calls, used_tokens=tokens, **budget)
    details = {r["id"]: r for r in rows}
    seen = {}
    for item in result["ranked"]:
        row = details[item["id"]]
        syntax = row.get("syntax")
        item["semantic_of"] = item["duplicate_of"] or seen.get(syntax)
        if syntax:
            seen.setdefault(syntax, item["id"])
        item.update({k: row.get(k) for k in ("model", "changed_lines", "test", "review", "usage")})
    return result
