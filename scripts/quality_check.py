"""Run a labelled, disposable quality suite with the real tools. Strata is opt-in."""
import argparse
import asyncio
from contextlib import asynccontextmanager, nullcontext
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from time import perf_counter
from unittest.mock import AsyncMock

import httpx

from demo import EXE, ROOT
from quality_fixtures import CASES, INSTRUCTIONS, scripted

sys.path.insert(0, str(ROOT / "agentflow"))
from miao import quality, test_profiles
from miao.isolation import git
from miao.server import build_app


BINARY = ROOT / "bin" / ("miao-tools" + EXE)
SCHEMA = "miao.quality.v1"


class Mismatch(Exception):
    pass


def require(condition, code):
    if not condition:
        raise Mismatch(code)


def check_tree(folder, expected):
    """Only flat, exact fixture files may be tested. Compare bytes before every approval."""
    entries = {f.name: f for f in folder.iterdir() if f.name != ".git"}
    require(set(entries) == set(expected), "unexpected_files")
    for name, path in entries.items():
        require(path.is_file() and path.resolve() == path and path.stat().st_nlink == 1
                and path.read_bytes() == expected[name].encode(), "unexpected_content")


def verify_edit(body, before, after):
    require(body.get("name") == "edit_files" and not body.get("binding"), "unexpected_action")
    edits = body["arguments"]["edits"]
    changed = {p for p in before if before[p] != after[p]}
    require(len(edits) == len(changed) and {e["path"] for e in edits} == changed, "unexpected_paths")
    for edit in edits:
        source = before[edit["path"]]
        require(edit["expected_sha256"] == sha256(source.encode()).hexdigest(), "stale_edit")
        old = edit["old"]
        require(old and source.find(old) == source.rfind(old) != -1, "ambiguous_edit")
        require(source.replace(old, edit["new"], 1) == after[edit["path"]], "unexpected_patch")


def oracle(work, case):
    # Executed only after full-tree byte equality with a local, reviewed fixture.
    program = ("import os, sys\nsys.path.insert(0, os.getcwd())\n" + case.oracle +
               "\nprint('match' if ok else 'mismatch')\n")
    env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR"}}
    result = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", program],
                            cwd=work, env=env, capture_output=True, timeout=12)
    require(result.returncode == 0 and result.stdout.strip() in (b"match", b"mismatch"), "oracle_unavailable")
    return result.stdout.strip() == b"match"


@asynccontextmanager
async def service(base, case, live, *, budget=None):
    if live and budget is None:
        from coding_check import project
        with project(base) as endpoint:
            async def api(path, body=None):
                return endpoint(path, body)
            require("qwen4" in await api("models"), "strata_model_unavailable")
            yield api
        return
    if live:
        from repository_check import strata_endpoint
        endpoint = strata_endpoint()
    else:
        endpoint = nullcontext(("http://127.0.0.1", "qa", "G" * 32))
    async with endpoint as (url, project_id, key):
        app = build_app(base / "repo", base / "flow.db", BINARY, url, project_id, key, "A" * 32,
                        **({"context_bytes": 512000, "review_selector": "role:review"} if live
                           else {"context_tokens": 0}))
        async with local_api(app, case, live, budget) as api:
            yield api


@asynccontextmanager
async def local_api(app, case, live, budget):
    async with app.router.lifespan_context(app), httpx.AsyncClient(
            base_url="http://test/v1/", transport=httpx.ASGITransport(app=app),
            headers={"Authorization": "Bearer " + "A" * 32}) as client:
        gateway = app.state.engine.gateway
        if not live:
            gateway.generate = AsyncMock(side_effect=list(scripted(case)))
        if budget is not None:
            budget.attach(gateway)

        async def api(path, body=None):
            response = await client.get(path) if body is None else await client.post(path, json=body)
            return response.raise_for_status().json()
        yield api


async def approve(api, run):
    op = run["pending"]
    return await api(f"runs/{run['id']}/approvals/{op['id']}", {"fingerprint": op["fingerprint"], "allow": True})


def evidence(sample, events, case):
    """Join each isolated change with its own tests and review, in persisted order."""
    models, index = [], -1
    for event in events:
        kind, item = event["kind"], event["body"]
        if kind == "model":
            models.append(item)
        if kind == "isolated_change":
            index += 1
        if not 0 <= index < len(sample["candidates"]):
            continue
        row = sample["candidates"][index]
        if kind == "test_result":
            scope = item.get("scope", "full")
            row["checks"].append({"scope": scope, "passed": quality.passed(item), "exit_code": item.get("exit_code")})
            if scope == "full":
                row["full_passed"] = quality.passed(item)
        if kind == "review":
            row["verdict"] = item["verdict"]
            row["checked"] = sorted(item.get("checked", []))
            row["findings"] = [{k: f.get(k) for k in ("path", "line", "source")} for f in item["findings"]]
            if case.finding:
                row["located"] = any((f["path"], f["line"], f["source"].lower()) == case.finding
                                     for f in row["findings"])
    sample["models"] = sorted({m["model"] for m in models})
    sample["usage"] = quality.meter(models)


def ledger(sample, report):
    """A dedicated fresh gateway per case prevents attributing any unrelated request."""
    models = report["models"]
    priced = [m for m in models if m.get("cost_micros") is not None]
    usage = sample["usage"]
    sample["gateway"] = [{k: model.get(k) for k in ("model", "requests", "completed", "metered", "unmetered",
                          "input_tokens", "output_tokens", "cost_micros")} for model in models]
    if priced and sum(m["completed"] for m in models) == usage["model_calls"]:
        usage["priced_calls"] = sum(m["metered"] for m in priced)
        usage["cost_micros"] = sum(m["cost_micros"] for m in priced)
        usage["cost_coverage"] = quality.ratio(usage["priced_calls"], usage["model_calls"])


async def exercise(sample, case, base, live):
    repo = base / "repo"
    repo.mkdir()
    git(repo, "init", "--template=", "-q")
    for name, text in case.initial.items():
        (repo / name).write_bytes(text.encode())
    check_tree(repo, case.initial)
    sample["initial_ok"] = oracle(repo, case)
    require(sample["initial_ok"] == (case.category == "clean"), "bad_initial_fixture")
    snapshots = case.snapshots()
    async with service(base, case, live) as api:
        run = await api("sessions/quality/messages", {"mode": "isolated", "message_id": "fixture",
                        "text": case.task + INSTRUCTIONS, "max_reworks": 1 if case.category == "seeded" else 0})
        path = "runs/" + run["id"]
        try:
            work = base / "isolations" / run["id"] / "work"
            require(run.get("isolation") and work.resolve() == work == Path(run["isolation"]["workspace"]),
                    "missing_workspace")
            for before, after in zip(snapshots, snapshots[1:]):
                require(run["state"] == "waiting", "missing_edit")
                check_tree(work, before)
                verify_edit(run["pending"]["body"], before, after)
                run = await approve(api, run)
                check_tree(work, after)
                sample["candidates"].append({"oracle_ok": oracle(work, case), "verdict": None,
                                             "full_passed": False, "checks": []})
                tests = [test_profiles.action("python_unittest")]
                if case.target:
                    tests.insert(0, test_profiles.targeted("python_unittest", [case.target]))
                for expected in tests:
                    require(run["state"] == "waiting", "missing_test")
                    op = run["pending"]["body"]
                    require({k: v for k, v in op.items() if k != "id"} == expected, "unexpected_command")
                    check_tree(work, after)
                    run = await approve(api, run)
                    check_tree(work, after)
            require(run["state"] == "completed" and not run.get("published"), "unfinished_run")
        finally:
            sample["state"] = run["state"]
            evidence(sample, await api(path + "/events"), case)
            if live:
                ledger(sample, await api("usage"))
            check_tree(repo, case.initial)
    for index, row in enumerate(sample["candidates"]):
        should_fail = bool(case.finding and index == 0)
        require(row["oracle_ok"] != should_fail, "unexpected_oracle_result")
        require(row["verdict"] == ("changes_requested" if should_fail else "pass"), "wrong_verdict")
        require(not should_fail or row["located"], "missing_location")
        require(set(case.patches[index]) <= set(row["checked"]), "missing_lsp_evidence")
        scopes = ["targeted", "full"] if case.target else ["full"]
        require([t["scope"] for t in row["checks"]] == scopes and all(t["passed"] for t in row["checks"]),
                "missing_or_failed_test")


def suite_key(names, live):
    fixtures = json.dumps([INSTRUCTIONS, [(key, asdict(CASES[key])) for key in names]],
                          sort_keys=True, ensure_ascii=False).encode()
    return {"schema": SCHEMA, "mode": "strata" if live else "offline", "suite": sha256(fixtures).hexdigest()}


async def suite(names, live):
    samples = []
    for key in names:
        start = perf_counter()
        case = CASES[key]
        sample = {"id": key, "category": case.category, "expected_candidates": len(case.patches),
                  "discovery": key.startswith("discovery_"), "approval_mismatch": False,
                  "candidates": [], "usage": quality.meter([]), "ok": False}
        try:
            with tempfile.TemporaryDirectory(prefix="miao-quality-") as temp:
                await exercise(sample, case, Path(temp).resolve(), live)
            sample["ok"] = True
        except Mismatch as exc:
            sample["error"] = str(exc)
            sample["approval_mismatch"] = str(exc) in {
                "unexpected_action", "unexpected_paths", "stale_edit", "ambiguous_edit",
                "unexpected_patch", "unexpected_command"}
        except Exception as exc:
            # Never persist provider responses, stack traces or local paths in reports.
            sample["error"] = type(exc).__name__
        sample["elapsed_s"] = round(perf_counter() - start, 4)
        samples.append(sample)
        print(key, sample.get("error", "PASS"), sample["elapsed_s"], "s", flush=True)
    return suite_key(names, live) | {"created_at": datetime.now(timezone.utc).isoformat(),
                                     "metrics": quality.score(samples), "samples": samples}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strata", action="store_true", help="run serially against local Qwen4")
    parser.add_argument("--case", choices=CASES, action="append", help="repeat this option to select several cases")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--compare", type=Path, help="compare a report with matching fixtures, repeats and mode")
    parser.add_argument("--max-drop", type=float, default=0, help="permitted absolute rate regression, 0..1")
    parser.add_argument("--max-growth", type=float, help="permitted relative latency, tokens and cost regression")
    args = parser.parse_args()
    if not __debug__ or not BINARY.is_file():
        parser.error("use a non-optimized Python interpreter and run scripts/build.py first")
    if (args.repeat < 1 or not 0 <= args.max_drop <= 1 or args.max_growth is not None
            and (not math.isfinite(args.max_growth) or args.max_growth < 0)):
        parser.error("expected positive repeat, 0..1 max-drop and nonnegative max-growth")
    if args.output and args.compare and args.output.resolve() == args.compare.resolve():
        parser.error("keep the baseline and new report separate")
    names = (args.case or list(CASES)) * args.repeat
    prior = None
    if args.compare:
        try:
            prior = json.loads(args.compare.read_text(encoding="utf-8"))
            key = suite_key(names, args.strata)
            if not isinstance(prior, dict) or any(prior.get(k) != v for k, v in key.items()):
                parser.error("comparison requires matching schema, fixtures, repetitions and execution mode")
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
    report = asyncio.run(suite(names, args.strata))
    if prior is not None:
        try:
            report["comparison"] = quality.compare(report, prior, max_drop=args.max_drop, max_growth=args.max_growth)
        except (KeyError, ValueError) as exc:
            parser.error(str(exc))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("Report", args.output)
    print(json.dumps({k: v for k, v in report.items() if k != "samples" or not args.output}, ensure_ascii=False))
    if not all(s["ok"] for s in report["samples"]) or report.get("comparison", {}).get("violations"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
