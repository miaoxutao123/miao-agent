"""Current-step read evidence and lossless alignment of new edit proposals."""
import json

from . import isolation
from .store import Conflict


def windows(store, rid):
    """Keep only the last uninterrupted version of each file in this step."""
    rows = store.db.execute("""SELECT body FROM events WHERE run_id=? AND kind='read_version'
        AND seq > coalesce((SELECT max(seq) FROM events WHERE run_id=?
          AND kind IN ('plan','change','isolated_change','rollback')), 0) ORDER BY seq""", (rid, rid))
    files = {}
    for row in rows:
        item = json.loads(row[0])
        reads = files.setdefault(item["path"], [])
        if reads and reads[-1]["sha256"] != item["sha256"]:
            reads.clear()
        reads.append(item)
    return files


def latest(store, rid):
    row = store.db.execute("""SELECT kind,body FROM events WHERE run_id=?
        AND kind IN ('read_version','plan','tool_result') ORDER BY seq DESC LIMIT 1""", (rid,)).fetchone()
    return json.loads(row["body"]) if row and row["kind"] == "read_version" else {}


def _visible(reads):
    return {i for r in reads if "line" in r for i in range(r["line"], r["end"] + 1)}


def _covered(reads, line, end):
    if end < line:
        return any(r.get("line") == line and r["end"] == end for r in reads)
    return _visible(reads).issuperset(range(line, end + 1))


def record_read(store, rid, args, result):
    path = args["path"]
    current = {"path": path, "sha256": result["sha256"], "line": args.get("offset", 0) + 1,
               "end": result.get("next_offset", 0)}
    reads = windows(store, rid).get(path, [])
    if reads and reads[-1]["sha256"] != current["sha256"]:
        store.event(rid, "coding_recovery", current | {
            "kind": "version_changed", "reason": "文件版本变化，已丢弃该文件旧行范围。"})
    elif _covered(reads, current["line"], current["end"]):
        # Count across alternating paths; a newly covered range clears the streak.
        last = store.last(rid, "read_version")
        current["count"] = last.get("count", 0) + 1
        store.event(rid, "coding_recovery", current | {
            "kind": "read_repeated", "reason": "同一版本的该范围已读取。"})
    store.event(rid, "read_version", current)


def _align(text, old, new):
    """Preserve actual EOL and an unchanged outer margin. Never guess inside code."""
    if not old:
        return
    bare = text.replace("\r\n", "")
    if "\r" in bare or ("\n" in bare and "\r\n" in text):
        return
    eol = "\r\n" if "\r\n" in text else "\n"
    if any("\r\n" in part and "\n" in part.replace("\r\n", "") for part in (old, new)):
        return
    before, after = (part.replace("\r\n", "\n") for part in (old, new))
    if "\r" in before + after:
        return
    normalized = before.replace("\n", eol)
    if normalized in text:
        return normalized, after.replace("\n", eol), "按文件统一换行符对齐片段。"
    if not before.strip() or not after.strip() or "\n" in before + after:
        return
    prefix = before[:len(before) - len(before.lstrip(" \t"))]
    if not prefix or not after.startswith(prefix) or after[len(prefix):].startswith((" ", "\t")):
        return
    body = before[len(prefix):]
    matches = [line for line in text.split(eol) if line.lstrip(" \t") == body]
    if len(matches) == 1:
        line = matches[0]
        return line, line[:-len(body)] + after[len(prefix):], "保留目标原行缩进，替换单行正文。"


def _hints(text, old, reads):
    """Give the model a few visible lines to check, never use these as edit authority."""
    needle = "".join(old.partition("\n")[0].split())
    if not needle:
        return []
    lines = text.split("\n")
    seen = {line - 1 for line in _visible(reads)}
    hints = []
    for i in sorted(seen):
        if needle in "".join(lines[i].split()):
            first = i - 1 if i - 1 in seen else i
            last = i + 1 if i + 1 in seen else i
            snippet = "\n".join(lines[first:last + 1]).removesuffix("\r")
            if len(snippet) <= 320:
                hints.append({"line": first + 1, "text": snippet})
            if len(hints) == 3:
                break
    return hints


def assess(root, edits, files):
    """Pre-queue only. A failed batch is returned intact for a fresh proposal."""
    changes = []
    for edit in edits:
        path, digest = edit["path"], edit["expected_sha256"]
        reads = files.get(path)
        if not reads or reads[-1]["sha256"] != digest:
            continue
        try:
            if isolation.exclude(root, path):
                continue
            data = isolation.content(root, path)
            if not data or isolation.sha(data) != digest:
                continue
            text = data.decode("utf-8")
        except (OSError, Conflict, UnicodeError):
            continue
        old = edit["old"]
        if old and text.find(old) >= 0 and text.find(old) == text.rfind(old):
            continue
        event = {"path": path, "sha256": digest}
        candidate = _align(text, old, edit["new"]) if old not in text else None
        if candidate:
            before, after, reason = candidate
            start = text.find(before)
            line = text.count("\n", 0, start) + 1
            end = line + before.count("\n") - int(before.endswith("\n"))
            if (start >= 0 and start == text.rfind(before) and before != after
                    and _covered(reads, line, end)):
                changes.append((edit, before, after, event | {
                    "kind": "old_repaired", "reason": reason, "line": line, "end": end}))
                continue
        if old and old in text:
            reason = "old 有多处匹配。请在 old 与 new 两侧保留相同的相邻原文，直到唯一。"
        else:
            reason = "old 未命中。请从已读回执逐字截取更短且唯一的原文，保留缩进和标点。"
        return [event | {"kind": "match_required", "reason": reason, "context": _hints(text, old, reads)}]
    for edit, before, after, _ in changes:
        edit.update(old=before, new=after)
    return [item[-1] for item in changes]


def mismatch(store, op):
    row = store.db.execute("""SELECT body FROM events WHERE run_id=? AND kind='coding_recovery'
        AND json_extract(body,'$.kind')='match_required' AND json_extract(body,'$.request_id')=?
        LIMIT 1""", (op["run_id"], op["request_id"])).fetchone()
    if row:
        issue = json.loads(row["body"])
        return {"status": "failed", "error": "ambiguous_edit", "path": issue["path"], "hint": issue["reason"],
                "read_context": issue.get("context", [])}
