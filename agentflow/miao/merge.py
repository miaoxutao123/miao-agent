"""Compose only version-checked, reviewed worktree edits over the group's common baseline."""
from collections import defaultdict
from difflib import SequenceMatcher

from .clients import encode
from .isolation import diff_text, sha
from .store import Conflict


def _conflict(path, data, choices, selected, common=True):
    """Only expose editable, complete texts when every alternative fits a one-file edit."""
    base = data.decode() if data is not None else ""
    digest = sha(data) or "new"
    variants = [{"agent": agent, "diff": diff_text(path, data, text.encode())} for agent, text in choices.items()]
    detail = {"variants": variants}
    sample = {"path": path, "old": base, "expected_sha256": digest}
    if all(len(encode({"edits": [sample | {"new": text}]}).encode()) <= 65536 for text in choices.values()):
        detail.update(base_text=base, base_sha256=digest)
        detail["blocks"] = blocks(base, choices, common)
        for option in variants:
            text = choices[option["agent"]]
            option.update(text=text, sha256=sha(text.encode()))
    if selected is None:
        return detail, None
    if isinstance(selected, str) and selected in choices:
        return detail, choices[selected]
    if not isinstance(selected, dict) or "base_text" not in detail:
        raise Conflict(f"choose a member for {path}")
    if (selected.keys() != {"text", "base_sha256", "variants_sha256"} or selected["base_sha256"] != digest
            or selected["variants_sha256"] != {v["agent"]: v["sha256"] for v in variants}):
        raise Conflict(f"refresh conflict versions for {path}")
    text = selected["text"]
    if not isinstance(text, str) or "\0" in text:
        raise Conflict(f"expected merged UTF-8 text for {path}")
    return detail, text


def _hunks(base, candidate):
    lines = candidate.splitlines(keepends=True)
    if len(lines) == len(base):
        # Stable positions matter when repeated lines admit several alignments.
        return [(i, i + 1, line) for i, line in enumerate(lines) if line != base[i]]
    edits = []
    for op, i, j, a, b in SequenceMatcher(None, base, lines).get_opcodes():
        if op == "equal":
            continue
        # Repeated lines can hide which copy was inserted or deleted.
        if op in ("delete", "insert"):
            chunk = base[i:j] if op == "delete" else lines[a:b]
            if (i and base[i - 1] == chunk[-1]) or (j < len(base) and base[j] == chunk[0]):
                return None
        edits.append((i, j, "".join(lines[a:b])))
    return edits


def blocks(original, versions, common=True):
    """Split at shared line boundaries so every column reconstructs its exact file."""
    full = [{"base": original, "variants": versions, "conflict": True, "merged": None}]
    if not original or not common:
        return full
    base = original.splitlines(keepends=True)
    changes = []
    for agent, text in versions.items():
        edits = _hunks(base, text)
        if edits is None:
            return full
        changes.extend((i, j, agent, value) for i, j, value in edits)
    result = []
    cursor = 0
    changes.sort()
    offset = 0
    while offset < len(changes):
        start, end = changes[offset][:2]
        if cursor < start:
            same = "".join(base[cursor:start])
            result.append(dict(base=same, variants=dict.fromkeys(versions, same), conflict=False, merged=same))
        # Intersecting ranges form one choice. Include insertions at the same start.
        positions = dict.fromkeys(versions, start)
        pieces = defaultdict(list)
        while offset < len(changes):
            i, j, agent, text = changes[offset]
            if i >= end and i != start:
                break
            pieces[agent].extend(base[positions[agent]:i])
            pieces[agent].append(text)
            positions[agent] = j
            end = max(end, j)
            offset += 1
        values = {key: "".join(pieces[key] + base[pos:end]) for key, pos in positions.items()}
        before = "".join(base[start:end])
        different = set(values.values()) - {before}
        merged = next(iter(different), before) if len(different) <= 1 else None
        result.append(dict(base=before, variants=values, conflict=merged is None, merged=merged))
        cursor = end
        if len(result) > 256:
            return full
    if cursor < len(base):
        same = "".join(base[cursor:])
        result.append(dict(base=same, variants=dict.fromkeys(versions, same), conflict=False, merged=same))
    if not any(b["conflict"] for b in result):
        return full
    return result


def combine(original, versions):
    """Merge disjoint base-line intervals. Keep ambiguous ordering for the owner."""
    distinct = list(dict.fromkeys(versions))
    if len(distinct) == 1:
        return distinct[0]
    if original is None:
        return None
    base = original.splitlines(keepends=True)
    hunks = set()
    for candidate in distinct:
        edits = _hunks(base, candidate)
        if edits is None:
            return None
        hunks.update(edits)
    result, cursor, last = [], 0, -1
    for start, end, text in sorted(hunks):
        if start < cursor or start == last or (result and result[-1] and not result[-1].endswith(("\n", "\r"))):
            return None
        result.extend(base[cursor:start])
        result.append(text)
        cursor, last = end, start
    result.extend(base[cursor:])
    return "".join(result)


def compose(isolation, gid, sources, resolutions=None):
    """A descendant's file already contains its inherited predecessor version."""
    variants = defaultdict(dict)
    for member, rid, ancestors, allowed in sources:
        for edit in isolation.edits(rid, allowed):
            path = edit["path"]
            for previous in ancestors:
                variants[path].pop(previous, None)
            variants[path][member] = edit

    files, edits, conflicts = [], [], []
    for path, rows in sorted(variants.items()):
        data = isolation.baseline(gid, path)
        before = data.decode() if data is not None else None
        choices = {member: edit["new"] for member, edit in rows.items()}
        # Siblings may share a changed ancestor. A revert to the group baseline is
        # still an edit. If their bases differ we need an explicit owner choice.
        bases = {edit["old"] if edit["expected_sha256"] != "new" else None for edit in rows.values()}
        final = combine(next(iter(bases)) if len(bases) == 1 else None, choices.values())
        conflict = final is None
        detail = {"variants": []}
        if conflict:
            conflicts.append(path)
            choice = resolutions.get(path) if resolutions is not None else None
            detail, final = _conflict(path, data, choices, choice, bases == {before})
            if resolutions is not None:
                if final is None:
                    raise Conflict(f"resolve conflict for {path}")
                detail["resolution"] = choice
        files.append({"path": path, "agents": list(choices), "conflict": conflict,
                      "diff": diff_text(path, data, final.encode()) if final is not None else "",
                      **detail})
        if final is not None and final != before:
            edits.append({"path": path, "old": before or "", "new": final, "expected_sha256": sha(data) or "new"})
    if resolutions is not None and set(resolutions) != set(conflicts):
        raise Conflict("resolutions must match the current conflicts")
    return {"files": files, "conflicts": conflicts}, edits


def action(isolation, gid, sources, resolutions):
    preview, edits = compose(isolation, gid, sources, resolutions)
    if not edits:
        raise Conflict("no reviewed changes to integrate")
    # This tree is also where the approved tests will run. Check it both when
    # proposing and immediately before writing, including unchanged test files.
    target = isolation.preview(gid, {})
    if target["files"] or target["skipped"] != isolation.info(gid)["skipped"]:
        raise Conflict("integration workspace diverged from the group baseline")
    args = {"edits": edits}
    if len(edits) > 16 or len(encode(args).encode()) > 65536:
        raise Conflict("integration exceeds one edit_files batch")
    bindings = {}
    for path, choice in resolutions.items():
        if isinstance(choice, str):
            bindings[path] = choice
        else:
            record = choice.copy()
            record["merged_sha256"] = sha(record.pop("text").encode())
            bindings[path] = record
    operation = {"name": "edit_files", "arguments": args, "binding": {
        "parallel_group": gid, "resolutions": bindings,
        "agents": {item["path"]: item["agents"] for item in preview["files"]}}}
    return operation, preview
