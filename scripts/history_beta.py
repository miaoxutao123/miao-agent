"""Same upstream pairs as 0.20. Direct model input is only a task and the parent sources."""
import argparse
import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path

if __name__=="__main__":
    for key in ("OPENAI_API_KEY","MIAO_OPENAI_KEY","MIAO_KIMI_KEY","MIAO_OFFLINE_CACHE","MIAO_GOPLS","MIAO_RUST_ANALYZER","MIAO_TSC_JS"):
        os.environ.pop(key,None)

from history20_check import CASES, MANIFEST, load, archive, historical, bench, diagnose
from history20_retry import retry_policy
from repair20_check import prepared_session
from repository_check import review_gateway
from miao.patch_equivalence import digest, tree_digest
from miao.source_patch import propose, implementation


def source_files(key):
    parent=archive(load()[key],"parent")
    return {k:v for k,v in parent.items() if implementation(k)}


def feedback(error):
    if error=="wrong_file_set":
        return "先前修改的函数范围有误。检查同名方法的实际职责、所属类和直接控制此行为的代码。"
    if error=="unapproved_variant":
        return ("上次改动没有通过审核。重新根据公开条件推导最小修改，不添加额外路径。"
                "用最小输入、空值、单字符、混合大小写或缺省参数分别检验，"
                "特别检查边界判断的方向和类型。保留已有结构，只写必要的更改。")
    return "上一次提案不能绑定到原文。请只提交完整的函数内部源码替换块，检查原始行号和相对缩进。"


async def trial(key, args, prior=None):
    task=CASES[key][1]
    files=source_files(key)
    trace=dict(task_sha256=digest(task),sources_sha256=tree_digest(files))
    try:
        async with review_gateway(True) as gateway:
            edits=await propose(gateway,task,files,trace,feedback=feedback(prior) if prior else "")
    except (ValueError,TypeError,KeyError) as exc:
        if args.explain:
            print(key, type(exc).__name__, str(exc)[:100],flush=True)
        return dict(id=key,ok=False,phase="draft",error="invalid_draft",trace=trace)
    # Never reuse an untrusted draft as a trusted fixture. Keep unexecuted text in the local lab only.
    artifact=args.output.with_suffix(".drafts")/(key+".json")
    artifact.parent.mkdir(exist_ok=True)
    artifact.write_text(json.dumps(edits,ensure_ascii=False,indent=2),encoding="utf8")
    trace["draft_sha256"]=sha256(artifact.read_bytes()).hexdigest()
    case=historical(key)
    # Exactly the same images used by the original strict first pass.
    if prior:
        policy=retry_policy(case)
    else:
        from miao.patch_equivalence import Variant, VerifiedImages
        policy=VerifiedImages(case.seed(),{p:[Variant(f.broken,t,"reviewed") for t in f.repairs]
                                         for p,f in case.faults.items()},case.profile)
    sample=await bench.one(key,case,True,args.explain,policy=policy,prepared=prepared_session(edits))
    sample.update(trace=trace,scope=policy.scope)
    diagnose(sample,case,"retry" if prior else "autonomous",2 if prior else 1)
    return sample


async def run(args):
    keys=args.case or list(CASES)
    prior={}
    report=dict(schema="miao.history.beta1",mode="strata",manifest=MANIFEST,planned=keys,samples=[])
    if args.retry:
        raw=args.retry.read_bytes()
        base=json.loads(raw)
        if base["manifest"]!=MANIFEST or base.get("prior") or not base["complete"]:
            raise ValueError("expected completed initial assessment")
        prior={r["id"]:r["error"] for r in base["samples"] if not r["ok"] and
               r.get("error") in ("unapproved_variant","wrong_file_set","invalid_draft","ambiguous_match")}
        if not prior:
            raise ValueError("no applicable retry")
        report.update(prior=sha256(raw).hexdigest(),planned=list(prior))
    for key in report["planned"]:
        row=await trial(key,args,prior.get(key))
        report["samples"].append(row)
        report.update(complete=len(report["samples"])==len(report["planned"]),
                      passed=sum(r["ok"] for r in report["samples"]))
        args.output.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf8")
        print(key,row["phase"],row.get("error","pass"),flush=True)
    return report


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    group=cli.add_mutually_exclusive_group()
    group.add_argument("--case",action="append",choices=CASES)
    group.add_argument("--retry",type=Path)
    cli.add_argument("--explain",action="store_true")
    cli.add_argument("--output",type=Path,required=True)
    options=cli.parse_args()
    if not __debug__ or options.output.exists() or (options.case and len(set(options.case))!=len(options.case)):
        cli.error("use a fresh receipt, distinct cases and non-optimized Python")
    options.output.parent.mkdir(exist_ok=True,parents=True)
    result=asyncio.run(run(options))
    if result["passed"]!=len(result["planned"]):
        raise SystemExit(1)
