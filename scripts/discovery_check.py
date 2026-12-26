"""Compare symptom-only and guided repairs of the same complete, digest-pinned repositories."""
import argparse
import asyncio
from contextlib import suppress
from datetime import datetime, timezone
import json
import os
from pathlib import Path

if __name__ == "__main__":
    for name in ("OPENAI_API_KEY", "MIAO_OPENAI_KEY", "MIAO_OFFLINE_CACHE", "MIAO_GOPLS", "MIAO_RUST_ANALYZER", "MIAO_TSC_JS"):
        with suppress(KeyError):
            del os.environ[name]

import engineering_check as bench
from discovery_cases import CASES, fixture, sources
from quality_check import quality
from repository_check import disposition


def plan(keys, prompts, repeat):
    return [(key, mode, cycle, fixture(key, mode == "guided"))
            for cycle in range(1, repeat + 1) for key in keys for mode in prompts]


def identity(items, live):
    keyed = [(f"{key}/{mode}/{cycle}", case) for key, mode, cycle, case in items]
    return bench.identity(keyed, live) | {"kind": "discovery.v1"}


def diagnose(sample, case, mode, cycle):
    targets = set(case.faults)
    read = targets.intersection(sample.get("read_files", []))
    submitted = set(sample.get("proposed_targets", []))
    for candidate in sample["candidates"]:
        # Keep only measured outcomes and paths belonging to the pinned worktree.
        candidate.pop("findings", None)
        if "checked" in candidate:
            candidate["checked"] = sorted(set(candidate["checked"]) & case.originals.keys())
    sample.update(discovery=mode == "blind", prompt_mode=mode, iteration=cycle,
                  language="Go" if case.profile == "go" else "Python",
                  target_read=read == targets, target_proposed=submitted == targets,
                  disposition=disposition(sample))


def score(samples):
    metrics = quality.score(samples)
    for field in ("target_read", "target_proposed"):
        metrics[field] = sum(s[field] for s in samples)
        metrics[field + "_rate"] = quality.ratio(metrics[field], len(samples))
    return metrics


def write(report, target, html):
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if html:
        from discovery_report import render
        html.parent.mkdir(parents=True, exist_ok=True)
        html.write_text(render(report), encoding="utf-8")


async def run(items, live, explain, output, html, prior):
    samples = []
    meta = identity(items, live)
    meta["schedule"] = [[key, mode, cycle] for key, mode, cycle, _ in items]
    meta["sources"] = {key: sources(case) for key, _, _, case in items}
    for key, mode, cycle, case in items:
        print(f"{key} {mode} #{cycle}", flush=True)
        sample = await bench.one(key, case, live, explain)
        diagnose(sample, case, mode, cycle)
        samples.append(sample)
        report = meta | {"created_at": datetime.now(timezone.utc).isoformat(),
                         "finished": len(samples) == len(items), "expected": len(items),
                         "samples": samples, "metrics": score(samples),
                         "modes": {m: score([s for s in samples if s["prompt_mode"] == m])
                                   for m in sorted({s["prompt_mode"] for s in samples})}}
        if report["finished"] and prior:
            report["comparison"] = quality.compare(report, prior)
            for m, metrics in report["modes"].items():
                for field in ("pass_rate", "target_read_rate", "target_proposed_rate"):
                    if metrics[field] < prior["modes"][m][field]:
                        report["comparison"]["violations"].append(f"{m}.{field}")
        write(report, output, html)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", action="append", choices=CASES)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--guided", action="store_true")
    modes.add_argument("--paired", action="store_true")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--strata", action="store_true")
    parser.add_argument("--explain", action="store_true")
    parser.add_argument("--compare", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--html", type=Path)
    args = parser.parse_args()
    if not __debug__ or not bench.BINARY.is_file():
        parser.error("build tools and use a non-optimized Python interpreter")
    paths = [p.resolve() for p in (args.output, args.compare, args.html) if p]
    if len(paths) != len(set(paths)) or args.output.suffix != ".json" or args.html and args.html.suffix != ".html":
        parser.error("use distinct .json and .html report files")
    keys = args.case or list(CASES)
    if args.repeat < 1 or len(set(keys)) != len(keys):
        parser.error("specify each case once and a positive repeat count")
    prompts = ["blind", "guided"] if args.paired else ["guided" if args.guided else "blind"]
    try:
        items = plan(keys, prompts, args.repeat)
        prior = json.loads(args.compare.read_text(encoding="utf-8")) if args.compare else None
        if args.compare and (not prior.get("finished") or any(
                prior.get(k) != v for k, v in identity(items, args.strata).items())):
            parser.error("expected a completed matching suite, prompts, repetitions and execution mode")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    report = asyncio.run(run(items, args.strata, args.explain, args.output, args.html, prior))
    print(json.dumps(report["metrics"]))
    if report["metrics"]["passed"] != len(items) or report.get("comparison", {}).get("violations"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
