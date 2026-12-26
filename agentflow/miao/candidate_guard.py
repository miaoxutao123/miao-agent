"""Compare two reviewed byte trees without loading their code or touching the workspace."""
from hashlib import sha256
import json


def _snapshot(tree):
    if not isinstance(tree, dict) or any(
        type(name) is not str or not name or type(data) is not bytes for name, data in tree.items()
    ):
        raise ValueError("expected a mapping from file names to bytes")
    return {name: tree[name] for name in sorted(tree)}


def _digest(files):
    # Match the reviewed greenfield bundle format, including indentation and Unicode.
    return sha256(json.dumps(files, ensure_ascii=False, sort_keys=True, indent=2).encode()).hexdigest()


def _evaluate(check, tree, expected):
    """A failed check invocation consumes budget. Never emit its private output."""
    probe = tree.copy()
    try:
        rows = check(probe)
    except Exception:
        return {}, "check_failed"
    if probe != tree:
        return {}, "tree_changed"
    if not isinstance(rows, (list, tuple)) or not rows:
        return {}, "invalid_checks"
    outcomes = {}
    for row in rows:
        if not isinstance(row, dict):
            return {}, "invalid_checks"
        name = row.get("name")
        if (type(name) is not str or not name.strip() or name in outcomes
                or type(row.get("passed")) is not bool):
            return {}, "invalid_checks"
        outcomes[name] = row["passed"]
    if expected is not None and outcomes.keys() != expected:
        return {}, "different_checks"
    return outcomes, None


def select(base: dict[str, bytes], candidate: dict[str, bytes], check, budget=6):
    """Keep strictly improving, fully checked trees. Baseline and candidate count toward budget.

    The caller reviews both sources and supplies the trusted, synchronous full-tree verifier.
    Each edge restores one whole file to its baseline version, including additions/deletions.
    A rejected attempt may suggest further rollbacks, but it never replaces retained evidence.
    """
    if type(budget) is not int or budget < 2 or not callable(check):
        raise ValueError("expected a verifier and budget of at least two checks")
    before, after = _snapshot(base), _snapshot(candidate)
    names = sorted(before.keys() | after.keys())
    changed = [n for n in names if before.get(n) != after.get(n)]
    hashes = [{name: sha256(data).hexdigest() for name, data in tree.items()} for tree in (before, after)]
    original, proposed = map(_digest, hashes)
    attempts, seen, visited = [], {}, set()
    expected, protected = None, set()
    best, winner = None, None

    def assess(kind, restored, parent=None, path=None):
        nonlocal expected, protected, best, winner
        visited.add(restored)
        # Only the two reviewed values for a given path are possible. An absent path
        # stays absent when restoring a newly added file, even if its content is empty.
        tree, manifest = {}, {}
        for name in names:
            side = 0 if name in restored else 1
            source = after if side else before
            if name in source:
                tree[name] = source[name]
                manifest[name] = hashes[side][name]
        digest = _digest(manifest)
        if digest in seen:
            return
        outcomes, error = _evaluate(check, tree, expected)
        if expected is None:
            if error:
                raise ValueError("baseline verifier failed: " + error)
            expected = set(outcomes)
        passed = {name for name, ok in outcomes.items() if ok}
        losses, gains = protected - passed, passed - protected
        retain = not error and not losses and (winner is None or bool(gains))
        row = dict(kind=kind, sha256=digest, files=manifest, rolled_back=sorted(restored),
                   parent=parent, path=path, compared_to=winner["sha256"] if winner else None,
                   checks=[dict(name=n, passed=ok) for n, ok in sorted(outcomes.items())],
                   passed=len(passed), total=len(expected), regressions=sorted(losses),
                   gains=sorted(gains), retained=retain, error=error)
        attempts.append(row)
        seen[digest] = row
        if retain:
            protected, best, winner = passed, tree, row

    assess("base", frozenset(changed))
    assess("candidate", frozenset())

    def priority(row):
        # Prefer restoring from a tree close to preserving all currently protected
        # tests. Stable ordering breaks ties by the original verification sequence.
        passed = {c["name"] for c in row["checks"] if c["passed"]}
        return row["error"] is not None, len(protected - passed), -len(passed), len(row["rolled_back"])

    def next_trial():
        for row in sorted(attempts[1:], key=priority):
            restored = frozenset(row["rolled_back"])
            for path in changed:
                if path not in restored and (child := restored | {path}) not in visited:
                    return child, row["sha256"], path
        return None

    while len(attempts) < budget and len(protected) < len(expected):
        trial = next_trial()
        if trial is None:
            break
        assess("rollback", *trial)
    reason = ("all_passed" if len(protected) == len(expected) else
              "budget" if len(attempts) == budget and next_trial() else "exhausted")
    report = dict(base=original, candidate=proposed, selected=winner["sha256"],
                  changed=changed, rollbacks=winner["rolled_back"].copy(),
                  budget=budget, used=len(attempts), attempts=attempts,
                  passed=winner["passed"], total=winner["total"], stop=reason)
    return best, report
