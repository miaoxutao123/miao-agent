"""Read-only coding telemetry. Only labelled external probes can measure review accuracy."""
from collections import Counter
from itertools import groupby
import json


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def _number(value):
    return type(value) is int and value >= 0


def meter(models):
    """Count returned usage only. Context estimates, quotas and reservations are not charges."""
    counts = Counter()
    for model in models:
        counts["model_calls"] += 1
        usage = model.get("usage") or {}
        if not isinstance(usage, dict):
            usage = {}
        incoming = usage.get("prompt_tokens", usage.get("input_tokens"))
        outgoing = usage.get("completion_tokens", usage.get("output_tokens"))
        total = usage.get("total_tokens")
        if _number(incoming) and incoming > 0 and _number(outgoing):
            counts.update(split_calls=1, input_tokens=incoming, output_tokens=outgoing)
            total = incoming + outgoing
        if _number(total) and total > 0:
            counts.update(metered_calls=1, total_tokens=total)
        cost = model.get("cost_micros", usage.get("cost_micros"))
        if _number(cost):
            counts.update(priced_calls=1, cost_micros=cost)
    return {key: counts[key] for key in ("model_calls", "metered_calls", "split_calls", "priced_calls")} | {
        key: counts.get(key) for key in ("input_tokens", "output_tokens", "total_tokens", "cost_micros")
    } | {"token_coverage": ratio(counts["metered_calls"], counts["model_calls"]),
         "cost_coverage": ratio(counts["priced_calls"], counts["model_calls"])}


def passed(check):
    return check.get("state") == "succeeded" and check.get("exit_code") == 0 and not check.get("error")


def _result(count, rows, models):
    """Follow the order of events so an earlier green test cannot cover a later edit."""
    edits = 0
    review = full = end = None
    reworked = failed = rejected = published = isolated = False
    for row in rows:
        state, kind = row["state"], row["kind"]
        item = json.loads(row["body"])
        if kind in ("code_requested", "isolated_requested"):
            start = row["at"]
            isolated = kind == "isolated_requested"
        elif kind == "state" and item == state:
            end = row["at"]
        elif kind == "model":
            models.append(item)
        elif kind in ("change", "isolated_change"):
            reworked |= edits > 0 and failed
            edits += 1
            full = review = None
        elif kind == "edit_rejected":
            rejected = True
        elif kind == "test_result":
            failed |= not passed(item)
            if item.get("scope", "full") == "full" and edits:
                full = item
        elif kind == "review":
            review = item["verdict"] == "pass"
            failed |= not review
        elif kind == "published":
            published = True
    count["runs"] += 1
    count[state] += 1
    if state not in ("completed", "blocked", "cancelled"):
        return
    if end is not None and end >= start:
        count.update(timed=1, elapsed_s=end - start)
    count.update(finished=1, isolated=int(isolated), published=int(published),
                 reviewed=int(review is not None), review_passed=int(review is True))
    if not edits:
        return
    tested = full is not None
    green = tested and passed(full)
    accepted = green and state == "completed" and (not isolated or review is True)
    count.update(edited=1, tested=int(tested), full_passed=int(green),
                 first_passed=int(accepted and edits == 1 and not failed and not rejected),
                 reworked=int(reworked), rework_passed=int(accepted and reworked))


def _events(store, run_ids):
    ids = None if run_ids is None else json.dumps([run_ids] if isinstance(run_ids, str) else list(run_ids))
    rows = store.db.execute("""
        SELECT r.id, r.state, e.kind, e.at, e.body FROM runs r JOIN events e ON e.run_id=r.id
        WHERE (? IS NULL OR r.id IN (SELECT value FROM json_each(?)))
          AND EXISTS (SELECT 1 FROM events WHERE run_id=r.id AND kind IN ('code_requested','isolated_requested'))
          AND NOT EXISTS (SELECT 1 FROM events WHERE run_id=r.id AND kind='manual_action')
          AND e.kind IN ('code_requested','isolated_requested','state','model','change','isolated_change',
                         'edit_rejected','test_result','review','published')
        ORDER BY r.id, e.seq""", (ids, ids))
    return groupby(rows, key=lambda row: row["id"])


def history(store, limit=30, *, model=None, test_profile=None):
    """Return a bounded series in completion order, without prompts, diffs or log text."""
    if not 1 <= limit <= 100:
        raise ValueError("history limit out of range")
    latest = store.db.execute("""
        SELECT r.id, r.state, r.selector, e.at,
            NOT EXISTS (SELECT 1 FROM events WHERE run_id=r.id
                        AND kind IN ('parallel','discarded','published')) AS independent,
            (SELECT json_extract(body,'$') FROM events WHERE run_id=r.id AND kind='test_profile'
             ORDER BY seq DESC LIMIT 1) AS preset
        FROM events e JOIN runs r ON e.run_id=r.id
        WHERE e.kind='state' AND r.state IN ('completed','blocked','cancelled')
          AND e.seq=(SELECT max(seq) FROM events WHERE run_id=r.id AND kind='state')
          AND EXISTS (SELECT 1 FROM events WHERE run_id=r.id AND kind IN ('code_requested','isolated_requested'))
          AND NOT EXISTS (SELECT 1 FROM events WHERE run_id=r.id AND kind='manual_action')
          AND (:model IS NULL OR EXISTS (SELECT 1 FROM events WHERE run_id=r.id AND kind='model'
                                         AND json_extract(body,'$.model')=:model))
          AND (:profile IS NULL OR preset=:profile)
        ORDER BY e.seq DESC LIMIT :size""",
        {"model": model, "profile": test_profile, "size": limit + 1}).fetchall()
    selected = {r["id"]: r for r in reversed(latest[:limit])}
    points = {}
    for rid, events in _events(store, list(selected)):
        counts, models = Counter(), []
        _result(counts, events, models)
        usage, row = meter(models), selected[rid]
        points[rid] = {
            "run_id": rid, "at": row["at"], "state": row["state"], "selector": row["selector"],
            "test_profile": row["preset"],
            "comparable": bool(row["independent"] and counts["isolated"] and counts["edited"]
                               and row["state"] == "completed"),
            "models": list(dict.fromkeys(m["model"] for m in models if m.get("model"))),
            "workers": list(dict.fromkeys(m["model"] for m in models if m.get("model") and not m.get("phase"))),
            "edited": bool(counts["edited"]), "tested": bool(counts["tested"]),
            "full_passed": bool(counts["full_passed"]) if counts["tested"] else None,
            "review_passed": bool(counts["review_passed"]) if counts["reviewed"] else None,
            "first_passed": bool(counts["first_passed"]) if counts["edited"] else None,
            "reworked": bool(counts["reworked"]), "elapsed_s": counts.get("elapsed_s"),
            "total_tokens": usage["total_tokens"], "cost_micros": usage["cost_micros"],
            "token_coverage": usage["token_coverage"], "cost_coverage": usage["cost_coverage"],
        }
    return {"runs": [points[rid] for rid in selected], "truncated": len(latest) > limit}


def summary(store, run_ids=None):
    """Summarize this project's model-led code and isolated runs, optionally a subset of IDs."""
    counts, models = Counter(), []
    for _, events in _events(store, run_ids):
        _result(counts, events, models)
    keys = ("runs", "finished", "completed", "blocked", "cancelled", "unknown", "isolated", "edited",
            "tested", "full_passed", "reviewed", "review_passed", "first_passed", "reworked",
            "rework_passed", "published", "timed")
    return {key: counts[key] for key in keys} | meter(models) | {
        "test_coverage": ratio(counts["tested"], counts["edited"]),
        "full_pass_rate": ratio(counts["full_passed"], counts["tested"]),
        "review_coverage": ratio(counts["reviewed"], counts["isolated"]),
        "review_pass_rate": ratio(counts["review_passed"], counts["reviewed"]),
        "first_pass_rate": ratio(counts["first_passed"], counts["edited"]),
        "rework_success_rate": ratio(counts["rework_passed"], counts["reworked"]),
        "false_positive_rate": None, "false_negative_rate": None,
        "elapsed_s": counts.get("elapsed_s"), "avg_elapsed_s": ratio(counts["elapsed_s"], counts["timed"]),
    }


def score(samples):
    """One independent truth label per observed candidate, and one task outcome per fixture."""
    fixes = [s for s in samples if s["category"] == "fix"]
    discovery = [s for s in fixes if s.get("discovery")]
    discovered = sum(s["ok"] for s in discovery)
    repairs = [s for s in samples if s["category"] == "seeded"]
    candidates = [row for s in samples for row in s["candidates"]]
    classified = [row for row in candidates if row["verdict"] in ("pass", "changes_requested")]
    tested = [row for row in candidates if any(c["scope"] == "full" for c in row["checks"])]
    full_passed = sum(row["full_passed"] for row in tested)
    confusion = Counter()
    for row in classified:
        defect = not row["oracle_ok"]
        rejected = row["verdict"] == "changes_requested"
        confusion["true_positive" if defect and rejected else "false_negative" if defect
                  else "false_positive" if rejected else "true_negative"] += 1
    expected = sum(s["expected_candidates"] for s in samples)
    green = sum(s["ok"] for s in samples)
    first = sum(s["ok"] and len(s["candidates"]) == 1 for s in fixes)
    repaired = sum(s["ok"] and len(s["candidates"]) == 2 for s in repairs)
    totals = Counter()
    for sample in samples:
        totals.update({k: v for k, v in sample["usage"].items() if type(v) is int})
    calls = totals["model_calls"]
    elapsed = sum(s["elapsed_s"] for s in samples)
    return {k: confusion[k] for k in ("true_positive", "false_positive", "true_negative", "false_negative")} | {
        "samples": len(samples), "passed": green, "pass_rate": ratio(green, len(samples)),
        "approval_mismatches": sum(bool(s.get("approval_mismatch")) for s in samples),
        "discovery_cases": len(discovery), "discovery_passed": discovered,
        "discovery_pass_rate": ratio(discovered, len(discovery)),
        "fixes": len(fixes), "first_passed": first, "first_pass_rate": ratio(first, len(fixes)),
        "reworks": len(repairs), "rework_passed": repaired, "rework_success_rate": ratio(repaired, len(repairs)),
        "expected_candidates": expected, "verified": len(candidates), "reviewed": len(classified),
        "oracle_coverage": ratio(len(candidates), expected), "review_coverage": ratio(len(classified), expected),
        "tested": len(tested), "test_coverage": ratio(len(tested), expected),
        "full_passed": full_passed, "full_pass_rate": ratio(full_passed, len(tested)),
        "full_pass_coverage": ratio(full_passed, expected),
        "false_positive_rate": ratio(confusion["false_positive"], confusion["false_positive"] + confusion["true_negative"]),
        "false_negative_rate": ratio(confusion["false_negative"], confusion["false_negative"] + confusion["true_positive"]),
        "elapsed_s": round(elapsed, 4), "avg_elapsed_s": ratio(elapsed, len(samples)),
        "model_calls": calls, "metered_calls": totals["metered_calls"], "priced_calls": totals["priced_calls"],
        "token_coverage": ratio(totals["metered_calls"], calls), "cost_coverage": ratio(totals["priced_calls"], calls),
        **{key: totals.get(key) for key in ("input_tokens", "output_tokens", "total_tokens", "cost_micros")},
    }


def compare(report, baseline, *, max_drop=0, max_growth=None):
    """Absolute rate drops and optional relative resource growth, only for like-for-like suites."""
    if any(report[key] != baseline[key] for key in ("schema", "suite", "mode")):
        raise ValueError("comparison requires matching schema, fixtures, repetitions and execution mode")
    now, then = report["metrics"], baseline["metrics"]
    higher = ("pass_rate", "first_pass_rate", "discovery_pass_rate", "rework_success_rate", "oracle_coverage", "review_coverage",
              "test_coverage", "full_pass_coverage", "token_coverage", "cost_coverage")
    lower = ("false_positive_rate", "false_negative_rate")
    resources = ("avg_elapsed_s", "total_tokens", "cost_micros")
    deltas, violations = {}, []
    for key in (*higher, *lower, *resources):
        current, prior = now[key], then[key]
        deltas[key] = current - prior if None not in (current, prior) else None
        if prior is None:
            continue
        if key in resources:
            if max_growth is not None and (current is None or current > prior * (1 + max_growth) + 1e-10):
                violations.append(key)
        elif current is None or (prior - current if key in higher else current - prior) > max_drop + 1e-10:
            violations.append(key)
    return {"delta": deltas, "violations": violations, "max_drop": max_drop, "max_growth": max_growth}
