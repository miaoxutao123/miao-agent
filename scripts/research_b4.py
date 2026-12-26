"""Preview or approve a bounded public AnySearch research plan. No model or workspace."""
import argparse
import asyncio
from contextlib import nullcontext
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from anysearch_key import NAME, for_mcp

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agentflow"))
from miao.research import PROFILE, Plan, research


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--query", action="append", required=True, help="short public terms, repeatable")
    cli.add_argument("--domain", action="append", required=True, help="exact public hostname, repeatable")
    cli.add_argument("--extract", action="append", default=[], help="exact HTTPS page URL, repeatable")
    cli.add_argument("--check", default="", help="local literal phrase comparison on extracted pages")
    cli.add_argument("--budget", type=int, required=True, help="one unit per query/hostname pair and page")
    cli.add_argument("--approve-search", action="store_true", help="allow the listed public searches")
    cli.add_argument("--approve-extract", action="store_true", help="also allow the exact listed pages")
    cli.add_argument("--public", action="store_true", help="connect anonymously")
    cli.add_argument("--output", type=Path, help="write a new JSON receipt")
    args = cli.parse_args()
    plan = Plan(tuple(args.query), tuple(args.domain), args.budget, tuple(args.extract), args.check)
    key = None
    try:
        plan.calls()
        if args.approve_search and not args.public:
            with TemporaryDirectory(prefix="miao-research-") as work:
                key = for_mcp(PROFILE, Path(work)).get(NAME)
        with (args.output.open("x", encoding="utf-8") if args.output else nullcontext(sys.stdout)) as out:
            report = asyncio.run(research(plan, approve_search=args.approve_search,
                                          approve_extract=args.approve_extract, public=args.public, key=key))
            json.dump(report, out, indent=2, ensure_ascii=out is sys.stdout)
            out.write("\n")
    except (ValueError, OSError) as exc:
        cli.error(str(exc))
    if args.output:
        print(report["status"], report["spent"], "/", report["budget"], report["comparison"]["status"])
    return int(report["status"] not in ("ok", "preview"))


if __name__ == "__main__":
    raise SystemExit(main())
