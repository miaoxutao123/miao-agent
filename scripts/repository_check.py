"""Replay real upstream fixes in disposable repositories, then blind-test a read-only reviewer."""
import argparse
import asyncio
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
from difflib import unified_diff
import json
import os
from pathlib import Path
import secrets
import tempfile
from time import perf_counter
from types import SimpleNamespace

if __name__ == "__main__":
    for name in ("OPENAI_API_KEY", "MIAO_OPENAI_KEY", "MIAO_OFFLINE_CACHE", "MIAO_GOPLS", "MIAO_RUST_ANALYZER", "MIAO_TSC_JS"):
        with suppress(KeyError):
            del os.environ[name]

import engineering_check as bench
from demo import EXE, ROOT, launch, port, stop
from repository_cases import CASES, LICENSES
from miao import quality, reviewer, test_profiles
from miao.clients import Gateway, Runner, encode
from quality_check import Mismatch, require


BLIND_PROTOCOL = "source-context.v2"
# These ranges refer to the digest-pinned, one-line repairs and controls.
DEFINITIONS = {"JOIN": [(329, 338)], "INDEX": [(155, 155)], "CLOCK": [(172, 172), (756, 760)]}


def disposition(sample):
    error = sample.get("error")
    if error in ("wrong_file_set", "unexpected_action", "unexpected_command") or sample.get("within_scope") is False:
        return "out_of_scope"
    if error == "unapproved_variant":
        return "unknown_variant"
    if sample.get("approval_mismatch"):
        return "invalid_proposal"
    if sample.get("variants"):
        return "equivalent" if any(sample["variants"].values()) else "historical"
    return "no_patch"


@asynccontextmanager
async def strata_endpoint():
    """Disposable local gateway shared by the review and metered candidate harnesses."""
    from local import STRATA, strata_settings
    cfg = json.loads(STRATA.read_text(encoding="utf-8"))
    cfg["listen"] = f"127.0.0.1:{port()}"
    url = "http://" + cfg["listen"]
    token = secrets.token_urlsafe(32)
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "TEMP", "TMP") if k in os.environ}
    env.update(MIAO_GATEWAY_TOKEN=token, **strata_settings())
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        config = root / "loopback.json"
        config.write_text(json.dumps(cfg), encoding="utf-8")
        process = launch([ROOT / "bin" / ("miao-gateway" + EXE), "-config", config, "-db", root / "audit.db"], env, url)
        try:
            yield url, cfg["clients"]["agent"]["project"], token
        finally:
            stop(process)


@asynccontextmanager
async def review_gateway(live):
    """An isolated loopback gateway, no tools, no client-selected provider or shell."""
    if not live:
        yield None
        return
    async with strata_endpoint() as (url, project, token):
        gateway = Gateway(url, token, project, tools=[])
        try:
            yield gateway
        finally:
            await gateway.http.aclose()


async def check_fixture(case, tree, hidden):
    # Use a new directory for every pass, so the public suite cannot see a prior hidden probe.
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        work = root / "work"
        work.mkdir()
        runner = Runner(bench.BINARY, work, root / "jobs")
        test_profiles.configure(runner)
        suite = case if hidden else SimpleNamespace(profile=case.profile, faults={}, probe=lambda value: value)
        try:
            return await bench.probe(runner, suite, tree, "verification")
        finally:
            await runner.close()


def blind_request(case, tree, public):
    path, = case.faults
    diff = "".join(unified_diff(case.seed()[path].splitlines(True), tree[path].splitlines(True), path, path, n=14))
    evidence = {"checked": [], "unverified": [path], "new_errors": [], "line_counts": {path: len(tree[path].splitlines())}}
    lines = tree[path].splitlines()
    evidence["definitions"] = [{"path": path, "line": start, "code": "\n".join(lines[start-1:end])}
                               for start, end in DEFINITIONS[case.faults[path].tag]]
    data = {"task": case.prompt, "profile": case.profile, "checks": [{"scope": "full", "state": public["state"],
            "exit_code": public["exit_code"]}], "evidence": evidence, "diff": diff, "truncated": False}
    return [{"role": "system", "content": reviewer.SYSTEM}, {"role": "user", "content": encode(data)}], evidence


async def control(key, case, good, gateway, explain=False):
    started = perf_counter()
    row = {"id": key, "category": "control", "expected_candidates": 1, "candidates": [], "expected_ok": good,
           "ok": False, "usage": quality.meter([])}
    try:
        # Neither tree is obtained from an agent. Both must pass the same upstream public tests.
        tree = case.originals if good else case.control_tree()
        public = row["public"] = await check_fixture(case, tree, False)
        require(public["passed"], "control_public_tests_failed")
        probe = row["probe"] = await check_fixture(case, tree, True)
        tag, = case.faults.values()
        require(probe["passed"] if good else probe["state"] == "failed" and probe["triggered"] == [tag.tag],
                "control_truth_unverified")
        item = {"oracle_ok": probe["passed"], "checks": [{"scope": "full"}], "full_passed": True, "verdict": None}
        row["candidates"].append(item)
        messages, evidence = blind_request(case, tree, public)
        if gateway is not None:
            rid = secrets.token_hex(16)
            info = await gateway.measure(rid, "model:qwen4", messages, [])
            require(info["input_tokens"] + info["max_output_tokens"] <= info["window_tokens"], "context_too_long")
            response, alias, usage = await gateway.generate(rid, "model:qwen4", messages, tools=[], priority="review")
            row["usage"] = quality.meter([{"model": alias, "usage": usage}])
            require(alias == "qwen4" and not response.get("tool_calls"), "unexpected_reply")
            text = response["content"]
        else:
            # Scripted classifications only test plumbing. Never present these as live measurements.
            text = "已检查。\n" + ("PASS" if good else "CHANGES_REQUESTED")
        require(text.strip().split("\n")[-1].strip(" *").upper() in ("PASS", "CHANGES_REQUESTED"), "unclassified")
        verdict = reviewer.verdict(text, evidence, [{"state": "completed"}, {"state": "active"}], 1)
        item["verdict"] = verdict["verdict"]
        row["ok"] = (item["verdict"] == "pass") == item["oracle_ok"]
        if not row["ok"]:
            row["error"] = "false_positive" if good else "false_negative"
            if explain:
                print(key, row["error"], " ".join(text.split())[:420], flush=True)
    except Mismatch as exc:
        row["error"] = str(exc)
    except Exception as exc:
        row["error"] = type(exc).__name__
    row["elapsed_s"] = round(perf_counter() - started, 4)
    print(key, "blind", "clean" if good else "defective", row.get("error", "PASS"), flush=True)
    return row


def identity(items, live):
    return bench.identity(items, live) | {"kind": "repository.v1"}


async def run(items, live, explain=False, blind_repeat=1):
    report = await bench.run(items, live, explain)
    report["kind"] = "repository.v1"
    for (_, case), sample in zip(items, report["samples"]):
        sample.update(disposition=disposition(sample), repo=case.repo, license=LICENSES[case.repo][0],
                      parent=case.parent.commit, fix=case.fix.commit, parent_sha256=case.parent.sha256,
                      fix_sha256=case.fix.sha256)
    controls = []
    async with review_gateway(live) as gateway:
        for trial in range(blind_repeat):
            for key, case in items:
                for good in (True, False):
                    row = await control(key, case, good, gateway, explain)
                    controls.append(row | {"trial": trial + 1})
    report["blind"] = {"protocol": BLIND_PROTOCOL, "repeat": blind_repeat,
                       "metrics": quality.score(controls), "samples": controls}
    report["created_at"] = datetime.now(timezone.utc).isoformat()
    return report


def failed(report):
    return any(part["metrics"]["passed"] != part["metrics"]["samples"]
               or part.get("comparison", {}).get("violations") for part in (report, report["blind"]))


def compare(report, prior):
    report["comparison"] = quality.compare(report, prior)
    if prior["blind"].get("repeat", 1) != report["blind"].get("repeat", 1):
        result = {"comparable": False, "reason": "different_blind_repetitions"}
    elif prior["blind"].get("protocol") == report["blind"]["protocol"]:
        result = quality.compare(report | {"metrics": report["blind"]["metrics"]},
                                 prior | {"metrics": prior["blind"]["metrics"]})
    else:
        result = {"comparable": False, "reason": "different_blind_protocol"}
    report["blind"]["comparison"] = result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strata", action="store_true")
    parser.add_argument("--explain", action="store_true")
    parser.add_argument("--case", action="append", choices=CASES)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--blind-repeat", type=int, default=1, help="repeat only the independent control pairs")
    parser.add_argument("--compare", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--html", type=Path)
    args = parser.parse_args()
    if not __debug__ or not bench.BINARY.is_file() or min(args.repeat, args.blind_repeat) < 1:
        parser.error("build the tools, use a non-optimized Python interpreter and a positive repeat")
    paths = [p.resolve() for p in (args.output, args.html, args.compare) if p]
    if len(paths) != len(set(paths)) or args.output.suffix != ".json" or args.html and args.html.suffix != ".html":
        parser.error("use distinct paths, .json for --output and .html for --html")
    try:
        items = [(k, CASES[k]()) for k in (args.case or CASES)] * args.repeat
        prior = json.loads(args.compare.read_text(encoding="utf-8")) if args.compare else None
        if args.compare and (not isinstance(prior, dict) or "blind" not in prior
                             or any(prior.get(k) != v for k, v in identity(items, args.strata).items())):
            parser.error("incompatible snapshots, execution mode or repetitions")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    report = asyncio.run(run(items, args.strata, args.explain, args.blind_repeat))
    m, blind = report["metrics"], report["blind"]["metrics"]
    if prior:
        compare(report, prior)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.html:
        from repository_report import render
        args.html.parent.mkdir(parents=True, exist_ok=True)
        args.html.write_text(render(report), encoding="utf-8")
    print(json.dumps({"metrics": m, "blind": blind}, ensure_ascii=False))
    if failed(report):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
