"""Separate, pre-reviewed branch equivalence control. No claim about unrecorded proposals."""
import argparse
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from history20_check import historical, bench
from miao.patch_equivalence import Variant, VerifiedImages


def alternatives():
    before="if pattern[i] == '!':"
    # All other characters fall through. Both branches emit the same anchor and advance by one.
    def expected(ch):
        return ("^",1) if ch in "!^" else ("",0)
    def branch(ch, op):
        if op(ch):
            return ("^",1)
        if ch=="^":
            return (r"\^",1)
        return ("",0)
    for text,op in [
        ("pattern[i] == '!' or pattern[i] == '^'",lambda ch:ch=="!" or ch=="^"),
        ("pattern[i] in ('!', '^')",lambda ch:ch in ("!","^")),
        ("pattern[i] in '!^'",lambda ch:ch in "!^"),
        ("pattern[i] == '^'",lambda ch:ch=="^"),
    ]:
        yield Variant.compare(before,"if "+text+":","character_class",map(chr,range(128)),expected,
                              lambda ch:branch(ch,op))


async def compare():
    case=historical("caret")
    key,=case.faults
    variants=list(alternatives())
    policy=VerifiedImages(case.seed(),{key:variants},case.profile)
    results=[]
    for change in variants:
        proposed=change.image(case.seed()[key])
        text,evidence=policy.match(key,proposed)
        if text is None:
            assert change.witness and evidence["example"]
            results.append(dict(variant=change.after,admitted=False,evidence=evidence))
            continue
        # A fixed, reviewed hand-written fixture drives the ordinary operation and test path.
        scripted=SimpleNamespace(patches=[{key:(change.before,change.after)}],finding=None)
        trial=await bench.one("caret",case,False,policy=policy,script=scripted)
        results.append(dict(variant=change.after,admitted=True,evidence=evidence,trial=trial))
    return dict(schema="miao.history20.variants",mode="offline",results=results)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output",type=Path,required=True)
    args=p.parse_args()
    if not __debug__ or args.output.exists():
        p.error("use a fresh report and non-optimized Python")
    report=asyncio.run(compare())
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
    admitted=[row for row in report["results"] if row["admitted"]]
    if len(admitted)!=3 or not all(r["trial"]["ok"] for r in admitted):
        raise SystemExit("unexpected equivalence control")
