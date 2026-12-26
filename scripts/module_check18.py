"""Run pre-registered blind trials on complete, digest-pinned Go module sources."""
import argparse
import asyncio
from datetime import datetime, timezone
import json
import os
import tempfile
from pathlib import Path

if __name__ == "__main__":
    for name in ("MIAO_OPENAI_KEY", "OPENAI_API_KEY", "MIAO_KIMI_KEY", "MIAO_OFFLINE_CACHE", "MIAO_GOPLS", "MIAO_RUST_ANALYZER"):
        os.environ.pop(name, None)

import engineering_check as bench
from discovery_check import diagnose, score
from module_cases18 import suite


async def run(args, probe_cache):
    cases = [c for c in suite() if not args.case or c.title in args.case]
    if not cases or set(args.case or []) - {c.title for c in cases}:
        raise ValueError("unknown trial")
    meta = bench.identity([(c.title,c) for c in cases], args.strata)
    meta.update(kind="module.v18", planned=[c.title for c in cases],
                created_at=datetime.now(timezone.utc).isoformat(), samples=[])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    for case in cases:
        sample = await bench.one(case.title, case, args.strata, args.explain, probe_cache=probe_cache)
        diagnose(sample, case, "blind", 1)
        meta["samples"].append(sample)
        meta.update(metrics=score(meta["samples"]), finished=len(meta["samples"]) == len(cases))
        args.output.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf8")
    print("Passed", meta["metrics"]["passed"], "/", len(cases))
    return all(s["ok"] for s in meta["samples"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strata", action="store_true")
    parser.add_argument("--explain", action="store_true", help="local-only evidence of rejected edits and reviews")
    parser.add_argument("--case", action="append")
    parser.add_argument("--output", type=Path, required=True)
    if not __debug__:
        raise RuntimeError("use Python without -O")
    with tempfile.TemporaryDirectory(prefix="miao-probe-") as cache:
        if not asyncio.run(run(parser.parse_args(), cache)):
            raise SystemExit(1)
