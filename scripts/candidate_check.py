"""Independent repair attempts over pinned repositories. Public ranking precedes private grading."""
import argparse
import asyncio
from collections import Counter
from contextlib import suppress
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
from time import perf_counter
from types import SimpleNamespace

if __name__ == "__main__":
    for name in ("OPENAI_API_KEY", "MIAO_OPENAI_KEY", "MIAO_OFFLINE_CACHE", "MIAO_GOPLS", "MIAO_RUST_ANALYZER", "MIAO_TSC_JS"):
        with suppress(KeyError):
            del os.environ[name]

import engineering_check as bench
from candidate_budget import Budget
from candidate_semantics import differential, extra_images, templates
from discovery_cases import CASES, fixture, sources
from discovery_check import diagnose
from miao.candidates import changed_lines, patch_sha256, rank, recommend
from quality_check import quality


STRATEGIES = (
    ("baseline", ""),
    ("caller", "从失败输入沿调用链向内追踪，比较同一组件的不同调用场景。优先在发生错误的使用点做最小修改，避免改变共享定义。"),
    ("boundary", "先从现有测试推断必须保留的行为，心算正常和异常边界，寻找项目中已有的合适 API。用最小改动消除根因。"),
    ("counterexample", "把症状转化为一个最小反例，对比两条可能的修复路径。选择无需引入额外状态且影响范围较小的一种。"),
)


class Contest:
    """Only exact postimages accepted by engineering_check.select may reach this registry."""
    def __init__(self, case, budget=None):
        self.budget = budget
        self.extra = extra_images(case) if budget else {}
        self.before = case.seed()
        self.images = {}
        self.seen = {}
        self.proposals = {}

    def note(self, sample, body):
        """Compare proposals in memory, including refused ones. Never retain their bytes or paths."""
        if body.get("name") != "edit_files":
            return
        edits = body["arguments"]["edits"]
        files = {}
        for edit in edits:
            path, old = edit["path"], edit["old"]
            source = self.before.get(path)
            if path in files or source is None or not old or source.find(old) == -1 or source.find(old) != source.rfind(old):
                # No unambiguous postimage. Only an identical requested batch counts.
                digest = sha256(json.dumps(edits, sort_keys=True).encode()).hexdigest()
                basis = "request"
                break
            after = source.replace(old, edit["new"], 1)
            files[path] = sha256(after.encode()).hexdigest()
        else:
            basis, digest = "content", patch_sha256(files)
        key = (basis, digest)
        sample["proposal"] = {"basis": basis, "duplicate_of": self.proposals.get(key)}
        self.proposals.setdefault(key, self.strategy)

    def replay(self, case):
        # Exercise a second reviewed spelling and an exact duplicate without a model.
        if self.budget and self.strategy == "baseline":
            path, old, choices = templates(case)
            return SimpleNamespace(patches=[{path: (old, choices[0])}], finding=None)
        index = 0 if self.strategy == "caller" else -1
        edits = {p: (f.broken, f.repairs[index]) for p, f in case.faults.items()}
        return SimpleNamespace(patches=[edits], finding=None)

    def reserve(self, sample, candidate):
        files = {p: sha256(value.encode()).hexdigest() for p, value in candidate.items() if self.before[p] != value}
        digest = patch_sha256(files)
        counts = [changed_lines(self.before[p], candidate[p]) for p in files]
        sample["patch"] = {"files": files, "changed_lines": None if None in counts else sum(counts)}
        if digest in self.seen:
            sample["duplicate_of"] = self.seen[digest]
            return False
        self.seen[digest] = self.strategy
        self.images[self.strategy] = candidate
        return True


def evidence(sample):
    """Project the public receipts only. Do not pass hidden probes or reference labels to rank()."""
    executed = sample["candidates"]
    row = executed[0] if executed else {}
    checks = row.get("checks", [])
    test = "unknown"
    if len(checks) == 1 and checks[0]["scope"] == "full":
        test = "pass" if row["full_passed"] else "fail"
    review = row.get("verdict") or "unknown"
    if review not in ("pass", "changes_requested"):
        review = "unknown"
    return {"id": sample["id"], **sample.get("patch", {"files": {}}),
            "approved": bool(executed), "test": test, "review": review,
            "issue": sample.get("error") or (None if sample["ok"] else sample["phase"])}


def resources(attempts):
    totals = Counter()
    for item in attempts:
        totals.update({k: v for k, v in item["usage"].items() if type(v) is int})
    return {k: totals[k] for k in ("model_calls", "metered_calls", "priced_calls")} | {
        k: totals.get(k) for k in ("input_tokens", "output_tokens", "total_tokens", "cost_micros")
    } | {"elapsed_s": round(sum(s["elapsed_s"] for s in attempts), 4)}


def next_plan(remaining, last):
    """Pick a different diagnostic angle. Never transmit previous attempts or test labels."""
    if last.get("proposal", {}).get("duplicate_of") or last["phase"] in ("duplicate", "review"):
        preferred = "counterexample"
    elif last.get("error") in ("unapproved_variant", "public_tests_failed"):
        preferred = "boundary" if "boundary" in remaining else "counterexample"
    else:
        preferred = "caller"
    return preferred if preferred in remaining else next(iter(remaining))


def decision(attempts, budget, limit):
    result = recommend([evidence(s) for s in attempts], limit=limit, used_calls=budget.calls,
                       used_tokens=budget.tokens, max_calls=budget.max_calls, max_tokens=budget.max_tokens)
    if not result["selected"] and budget.blocked:
        result.update(action="stop", reason=budget.blocked)
    elif result["action"] == "append":
        last = attempts[-1]
        if last.get("state") == "unknown" or last.get("error") not in {
                None, "wrong_file_set", "unapproved_variant", "ambiguous_match", "stale_version",
                "review_rejected", "public_tests_failed", "no_proposal"}:
            result.update(action="stop", reason="incomplete")
        elif len(attempts) >= 2 and all(s.get("error") == "unapproved_variant" for s in attempts):
            # A refused proposal still has to be followed by at least one review on success.
            shortest = min(s["usage"]["model_calls"] for s in attempts)
            if result["remaining_calls"] <= shortest:
                result.update(action="stop", reason="short_runway", estimated_calls=shortest + 1)
    return result


async def grade_semantics(result, case, runner, contest):
    """An additional independent gate for the frozen choice. No second chance on a private failure."""
    vectors, oracle = differential(case)
    report = {"vectors_per_patch": vectors, "checks": {}}
    result["equivalence"] = report
    for name, tree in [("reference", case.originals), ("seed", case.seed()), *contest.images.items()]:
        trial = await bench.probe(runner, oracle, tree, "semantic-" + name)
        report["checks"][name] = trial
        confirmed_failure = trial["state"] == "failed" and bool(trial["triggered"])
        if name == "reference":
            bench.require(trial["passed"], "semantic_reference_failed")
        elif name == "seed":
            bench.require(confirmed_failure, "semantic_control_missed")
        else:
            bench.require(trial["passed"] or confirmed_failure, "inconclusive_semantics")
            outcome = result["truth"][name]
            outcome["regression_passed"] = outcome["passed"]
            outcome["passed"] &= trial["passed"]


async def compete(key, case, plans, live, explain, *, budget=None):
    start = perf_counter()
    attempts, contest = [], Contest(case, budget)
    result = {"id": key, "title": case.title, "sources": sources(case), "attempts": attempts, "phase": "prepare",
              "single_passed": False, "selected_passed": False, "truth": {}}
    with tempfile.TemporaryDirectory(prefix="oracle-") as tmp:
        root = Path(tmp).resolve()
        work = root / "work"
        work.mkdir()
        runner = bench.Runner(bench.BINARY, work, root / "jobs")
        try:
            bench.require(bench.test_profiles.PROFILES[case.profile]["available"], "profile_unavailable")
            bench.test_profiles.configure(runner)
            await bench.verify_fixture(result, case, runner)
            result["phase"] = "generate"
            remaining = dict(plans)
            name = next(iter(remaining))
            while remaining:
                strategy = remaining.pop(name)
                contest.strategy = name
                prompt = replace(case, prompt=case.prompt + strategy)
                print(key, name, flush=True)
                sample = await bench.one(name, prompt, live, explain, contest=contest)
                if budget and budget.blocked in ("call_budget", "token_budget"):
                    sample["error"] = budget.blocked
                diagnose(sample, case, "blind", 1)
                attempts.append(sample)
                if budget:
                    step = decision(attempts, budget, len(plans))
                    sample["decision"] = step
                    if step["action"] == "stop":
                        result["stop"] = step["reason"]
                        break
                    step["next"] = name = next_plan(remaining, sample)
                elif remaining:
                    name = next(iter(remaining))
            public = [evidence(s) for s in attempts]
            result["ranking"] = rank(public)
            result["single"] = rank(public[:1])["selected"]
            result["phase"] = "oracle"
            # The winner is frozen. Run hidden assertions only on reviewed local byte images.
            for name, candidate in contest.images.items():
                trial = await bench.probe(runner, case, candidate, "truth-" + name)
                bench.require(trial["passed"] or trial["state"] == "failed" and trial["triggered"],
                              "inconclusive_probe")
                result["truth"][name] = trial
            if budget:
                result["phase"] = "differential"
                await grade_semantics(result, case, runner, contest)
            for choice, name in (("single", result["single"]), ("selected", result["ranking"]["selected"])):
                result[choice + "_passed"] = result["truth"].get(name, {}).get("passed", False)
            result["phase"] = "complete"
        except bench.Mismatch as error:
            result["error"] = str(error)
        except Exception as error:
            result["error"] = type(error).__name__
        finally:
            await runner.close()
    if budget:
        result["budget"] = {"max_calls": budget.max_calls, "max_tokens": budget.max_tokens,
                            "used_calls": budget.calls, "used_tokens": budget.tokens if live else None,
                            "refused_reservation": budget.refused_reservation,
                            "skipped": len(plans) - len(attempts)}
    result["resources"] = resources(attempts)
    result["baseline_resources"] = resources(attempts[:1])
    result["elapsed_s"] = round(perf_counter() - start, 4)
    return result


def metrics(cases):
    completed = [c for c in cases if c["phase"] == "complete"]
    single = sum(c["single_passed"] for c in completed)
    chosen = sum(c["selected_passed"] for c in completed)
    available = sum(any(t["passed"] for t in c["truth"].values()) for c in completed)
    attempts = [s for c in cases for s in c["attempts"]]
    observed = [s for s in attempts if "proposal" in s or "patch" in s]
    repeated = [s for s in observed if s.get("proposal", s).get("duplicate_of")]
    checks = [v for c in completed for name, v in c.get("equivalence", {}).get("checks", {}).items()
              if name not in ("seed", "reference")]
    return {"cases": len(cases), "evaluated": len(completed), "attempts": len(attempts),
            "skipped": sum(c.get("budget", {}).get("skipped", 0) for c in cases),
            "stop_reasons": dict(Counter(c["stop"] for c in cases if c.get("stop"))),
            "semantic_checked": len(checks), "semantic_passed": sum(v["passed"] for v in checks),
            "single_passed": single, "selected_passed": chosen, "available_passed": available,
            "single_rate": quality.ratio(single, len(completed)), "selected_rate": quality.ratio(chosen, len(completed)),
            "rescued": sum(c["selected_passed"] and not c["single_passed"] for c in completed),
            "regressed": sum(c["single_passed"] and not c["selected_passed"] for c in completed),
            "missed": available - chosen,
            "proposals_observed": len(observed), "distinct_proposals": len(observed) - len(repeated),
            "repeated_proposals": len(repeated),
            "repeated_refused": sum("patch" not in s for s in repeated),
            "unmeasured_proposals": sum("proposal" not in s and "patch" not in s
                                        and "proposed_targets" in s for s in attempts),
            "distinct": sum(c.get("ranking", {}).get("distinct", 0) for c in cases),
            "duplicates": sum(c.get("ranking", {}).get("duplicates", 0) for c in cases),
            "fixture_errors": dict(Counter(c["error"] for c in cases if c.get("error"))),
            "failures": dict(Counter(s["error"] for s in attempts if s.get("error"))),
            "baseline_resources": resources([c["attempts"][0] for c in cases if c["attempts"]]),
            "resources": resources(attempts), "elapsed_s": round(sum(c["elapsed_s"] for c in cases), 4)}


def identity(items, plans, live, policy=None):
    prompts = [(f"{key}/{name}", replace(case, prompt=case.prompt + hint))
               for key, case in items for name, hint in plans]
    meta = bench.identity(prompts, live) | {"kind": "candidates.v1"}
    if policy:
        # Bind every reviewed image and differential program to the suite without exposing them.
        revisions = [(templates(case), differential(case)) for _, case in items]
        private = [(images, vectors, oracle.private_test, oracle.regression) for images, (vectors, oracle) in revisions]
        fingerprint = json.dumps([meta["suite"], policy, private], sort_keys=True).encode()
        meta.update(kind="candidates.v2", policy=policy, suite=sha256(fingerprint).hexdigest())
    return meta


async def run(items, plans, args, prior, policy=None):
    report = identity(items, plans, args.strata, policy) | {"rounds": [], "expected": len(items),
                                                  "strategies": [name for name, _ in plans]}
    calls, tokens = 0, 0
    unresolved = False
    for key, case in items:
        budget = None
        if policy:
            quota = policy["max_calls"]
            ceiling = policy["max_tokens"]
            if policy["total_calls"]:
                quota = min(quota, policy["total_calls"] - calls)
            if policy["total_tokens"]:
                ceiling = min(ceiling, policy["total_tokens"] - tokens)
            budget = Budget(max_calls=quota, max_tokens=ceiling)
        if budget and (quota <= 0 or ceiling is not None and ceiling <= 0 or unresolved):
            result = {"id": key, "title": case.title, "sources": sources(case), "attempts": [],
                      "phase": "skipped", "stop": "unmetered" if unresolved else "suite_budget",
                      "budget": {"skipped": len(plans)}, "elapsed_s": 0, "truth": {}}
        else:
            result = await compete(key, case, plans, args.strata, args.explain, budget=budget)
            if budget:
                calls += budget.calls
                tokens += budget.tokens
                unresolved = bool(policy["total_tokens"] and budget.blocked == "unmetered")
        report["rounds"].append(result)
        report.update(finished=len(report["rounds"]) == len(items), metrics=metrics(report["rounds"]),
                      created_at=datetime.now(timezone.utc).isoformat())
        if prior and report["finished"]:
            if report["metrics"]["evaluated"] != len(items):
                report["comparison"] = {"delta": {}, "violations": ["incomplete"]}
            else:
                delta = {k: report["metrics"][k] - prior["metrics"][k] for k in ("single_rate", "selected_rate")}
                report["comparison"] = {"delta": delta, "violations": [k for k, v in delta.items() if v < 0]}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if args.html:
            from candidate_report import render
            args.html.parent.mkdir(parents=True, exist_ok=True)
            args.html.write_text(render(report), encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", action="append", choices=CASES)
    parser.add_argument("--count", type=int, default=3, choices=range(2, len(STRATEGIES) + 1))
    parser.add_argument("--adaptive", action="store_true", help="stop at the first public pass and grade against upstream")
    parser.add_argument("--max-calls", type=int, help="inference calls per case, including review (default 28)")
    parser.add_argument("--max-tokens", type=int, help="metered tokens per live case (default 165000)")
    parser.add_argument("--total-calls", type=int, help="cap inference calls across all cases and repeats")
    parser.add_argument("--total-tokens", type=int, help="cap metered tokens across the live suite")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--strata", action="store_true")
    parser.add_argument("--explain", action="store_true")
    parser.add_argument("--compare", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--html", type=Path)
    args = parser.parse_args()
    limits = (args.max_calls, args.max_tokens, args.total_calls, args.total_tokens)
    if any(v is not None and (v <= 0 or not args.adaptive) for v in limits):
        parser.error("budgets require --adaptive and positive integers")
    if (args.max_tokens or args.total_tokens) and not args.strata:
        parser.error("token budgets require metered --strata runs")
    policy = {"selection": "public-v2", "max_calls": args.max_calls or 28,
              "max_tokens": (args.max_tokens or 165000) if args.strata else None,
              "total_calls": args.total_calls, "total_tokens": args.total_tokens} if args.adaptive else None
    if not __debug__ or not bench.BINARY.is_file():
        parser.error("build tools and use a non-optimized Python interpreter")
    paths = [p.resolve() for p in (args.output, args.compare, args.html) if p]
    if len(paths) != len(set(paths)) or args.output.suffix != ".json" or args.html and args.html.suffix != ".html":
        parser.error("use distinct .json and .html reports")
    keys = args.case or list(CASES)
    plans = STRATEGIES[:args.count]
    if args.repeat < 1 or len(set(keys)) != len(keys):
        parser.error("specify each case once and a positive repeat count")
    try:
        items = [(key, fixture(key)) for key in keys] * args.repeat
        prior = json.loads(args.compare.read_text(encoding="utf-8")) if args.compare else None
        if args.compare and (not prior.get("finished") or prior["metrics"].get("evaluated", prior["metrics"]["cases"]) != len(items)
                or any(c["phase"] != "complete" for c in prior["rounds"]) or any(
                prior.get(k) != v for k, v in identity(items, plans, args.strata, policy).items())):
            parser.error("comparison requires identical projects, strategies, repetitions and execution mode")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    report = asyncio.run(run(items, plans, args, prior, policy))
    print(json.dumps(report["metrics"]))
    if report["metrics"]["selected_passed"] != len(items) or report.get("comparison", {}).get("violations"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
