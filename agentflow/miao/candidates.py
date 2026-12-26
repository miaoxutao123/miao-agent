"""Rank observed public evidence for independent repairs of one common baseline."""
import ast
from difflib import SequenceMatcher
from hashlib import sha256
import json
import re


def python_fingerprint(source):
    """A matching tree is a hint only. It never changes permission, grade or byte identity."""
    try:
        tree = ast.parse(source, type_comments=True)
        return sha256(ast.dump(tree, include_attributes=False).encode()).hexdigest()
    except (SyntaxError, ValueError, RecursionError):
        return None


def changed_lines(before, after):
    """A replacement counts once. Never estimate from a truncated preview."""
    if before == after:
        return 0
    left, right = before.splitlines(True), after.splitlines(True)
    i, j, k = 0, len(left), len(right)
    while i < min(j, k) and left[i] == right[i]:
        i += 1
    while i < min(j, k) and left[j - 1] == right[k - 1]:
        j -= 1
        k -= 1
    if i in (j, k):
        return max(j, k) - i
    # A large rewrite of repeated lines makes exact matching quadratic.
    if (j - i) * (k - i) > 4_000_000:
        return None
    edits = SequenceMatcher(None, left[i:j], right[i:k], autojunk=False)
    return sum(max(b - a, d - c) for op, a, b, c, d in edits.get_opcodes() if op != "equal")


def patch_sha256(files):
    """Patch identity includes every relative name and its final content digest."""
    if not isinstance(files, dict) or any(
        not isinstance(path, str) or not path or not isinstance(digest, str)
        or not re.fullmatch("[0-9a-f]{64}", digest) for path, digest in files.items()
    ):
        raise ValueError("expected paths and complete SHA-256 digests")
    if not files:
        return None
    data = json.dumps(files, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256(data.encode("utf-8")).hexdigest()


def reason(row):
    if not row["approved"]:
        return "unapproved"
    if not row["files"]:
        return "no_files"
    if row["test"] == "fail":
        return "test_failed"
    if row["test"] != "pass":
        return "test_missing"
    if row["review"] == "changes_requested":
        return "review_rejected"
    if row["review"] != "pass":
        return "review_missing"
    if row.get("issue"):
        return "incomplete"
    return "verified"


def rank(candidates):
    """Return a recommendation only. Never infer approval or combine evidence across runs."""
    priority = ("verified", "incomplete", "review_missing", "review_rejected", "test_failed",
                "test_missing", "no_files", "unapproved")
    rows, ids = [], set()
    for row in candidates:
        key = row["id"]
        lines = row.get("changed_lines")
        if (not isinstance(key, str) or not key or key in ids or type(row["approved"]) is not bool
                or row["test"] not in ("pass", "fail", "unknown")
                or row["review"] not in ("pass", "changes_requested", "unknown")
                or lines is not None and (type(lines) is not int or lines < 0)):
            raise ValueError("invalid candidate evidence or duplicate id")
        ids.add(key)
        digest = patch_sha256(row["files"])
        why = reason(row)
        order = (priority.index(why), lines if lines is not None else float("inf"), len(row["files"]))
        rows.append((order, key, digest, why))
    ranked, seen, duplicates = [], {}, 0
    selected = None
    for _, key, digest, why in sorted(rows, key=lambda x: x[0]):
        duplicate = seen.get(digest)
        if duplicate:
            duplicates += 1
            if why == "verified":
                why = "duplicate"
        elif digest:
            seen[digest] = key
        eligible = why == "verified"
        if eligible and selected is None:
            selected = key
        ranked.append({"id": key, "rank": len(ranked) + 1, "patch_sha256": digest, "eligible": eligible,
                       "reason": why, "duplicate_of": duplicate})
    return {"selected": selected, "distinct": len(seen), "duplicates": duplicates, "ranked": ranked}


def recommend(rows, *, limit=4, used_calls=0, used_tokens=0, max_calls=None, max_tokens=None):
    """Advise the caller after each completed attempt without reading private labels."""
    remaining_calls = None if max_calls is None or used_calls is None else max(0, max_calls - used_calls)
    remaining_tokens = None if max_tokens is None or used_tokens is None else max(0, max_tokens - used_tokens)
    selected = rank(rows)["selected"]
    if selected:
        reason = "verified"
    elif len(rows) >= limit:
        reason = "limit"
    elif max_calls is not None and used_calls is None or max_tokens is not None and used_tokens is None:
        reason = "unmetered"
    elif remaining_calls == 0:
        reason = "call_budget"
    elif remaining_tokens == 0:
        reason = "token_budget"
    elif rows and rows[-1].get("issue") in ("source_changed", "unknown", "incomplete"):
        reason = "incomplete"
    else:
        reason = "retry"
    return {"action": "append" if reason == "retry" else "stop", "reason": reason, "selected": selected,
            "remaining_calls": remaining_calls, "remaining_tokens": remaining_tokens}
