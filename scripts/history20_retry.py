"""Independent, narrowed retries of rejected history proposals. Never send unpublished tests."""
import argparse
import asyncio
from hashlib import sha256
import json
from pathlib import Path

from history20_check import CASES, MANIFEST, bench, diagnose, historical
from history20_variants import alternatives
from miao.patch_equivalence import Variant, VerifiedImages


def retry_policy(case):
    path,=case.faults
    fault=case.faults[path]
    variants=[Variant(fault.broken, v, "reviewed") for v in fault.repairs]
    if case.title=="caret":
        variants.extend(alternatives())
    return VerifiedImages(case.seed(),{path:variants},case.profile)


def instruction(error):
    if error=="ambiguous_match":
        return ("上一次 old 未唯一匹配。重新读取原文件，逐字复制一个可唯一命中的短片段做 old，"
                "特别注意空格、括号、转义和否定符，避免自己重新拼写，优先只替换一行中的表达式。")
    return ("上轮未通过允许的修改范围。重新思考公开需求，选择最小替换。"
            "能复用原分支时不新增路径，不改原注释，先验证混合输入和边界，"
            "若问题涉及多种输入类型或大小写，不能只针对单个拼写或单种异常。")


async def run(args):
    original=args.input.read_bytes()
    prior=json.loads(original)
    if not (prior["mode"]=="strata" and prior["complete"] and prior["manifest"]==MANIFEST):
        raise ValueError("a full local history receipt is required")
    wanted={r["id"]:r["error"] for r in prior["samples"] if not r["ok"]
            and r.get("error") in ("unapproved_variant","ambiguous_match")}
    if not wanted or not set(wanted)<=CASES.keys():
        raise ValueError("no applicable retry")
    report=dict(schema="miao.history20.retry",prior=sha256(original).hexdigest(),manifest=MANIFEST,mode="strata",
                planned=list(wanted),samples=[])
    for key,error in wanted.items():
        case=historical(key)
        case.prompt+=instruction(error)
        policy=retry_policy(case)
        trial=await bench.one(key,case,True,args.explain,policy=policy)
        trial.update(previous_error=error,scope=policy.scope,task_sha256=sha256(case.prompt.encode()).hexdigest())
        diagnose(trial,case,"reconsider",2)
        report["samples"].append(trial)
        report.update(passed=sum(s["ok"] for s in report["samples"]),complete=len(report["samples"])==len(wanted))
        args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--explain",action="store_true")
    args=p.parse_args()
    if not __debug__ or args.output.exists():
        p.error("use a new file and non-optimized Python")
    asyncio.run(run(args))
