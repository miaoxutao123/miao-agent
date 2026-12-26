"""Owner-located diagnostic on public parent files. Never count this as blind repair."""
import argparse
import ast
import asyncio
import json
import os
from pathlib import Path
import secrets

if __name__ == "__main__":
    for name in ("MIAO_OPENAI_KEY", "OPENAI_API_KEY", "MIAO_KIMI_KEY", "MIAO_OFFLINE_CACHE", "MIAO_GOPLS",
                 "MIAO_RUST_ANALYZER", "MIAO_TSC_JS"):
        os.environ.pop(name, None)

from history20_check import CASES, MANIFEST, archive, bench, diagnose, historical, load
from history20_retry import retry_policy
from miao.patch_equivalence import digest
from repair20_check import prepared_session
from repository_check import review_gateway
from corpus19 import proposal_json


# The only manual locations, on the pinned original source. No replacement strings.
SITES = {
    "caret": (318, 1, "只填写 += 右侧要追加的运行时字符串值，使用 JSON 字段 value。不要包含 Python 引号。"),
    "quoted": (443, 1, "只填写 while 后的完整判断表达式，使用 JSON 字段 condition。考虑片段只有一个字符时是否应继续合并。采用直接比较，勿使用 not 与相等运算的组合。"),
    "boolean": (812, 4, "两个合法分支均保留。分别在各自之后插入一个 elif 和一个 raise。"
                 "请输出四个字符串字段 true_condition、false_condition 为两个 elif 的完整判断表达式，"
                 "exception 为共同异常类名，message 为共同错误消息。检查任意混合大小写，禁止只列出个别拼写。"),
}


def public_task(key):
    line, count, shape = SITES[key]
    path, issue, _ = CASES[key]
    source = archive(load()[key], "parent")[path]
    lines = source.splitlines()
    old = "\n".join(lines[line-1:line-1+count])
    if not old.strip() or source.find(old) != source.rfind(old):
        raise ValueError("not a unique location")
    context = "\n".join(f"{i} {lines[i-1]}" for i in range(max(1,line-14), min(len(lines),line+count+12)+1))
    packet = dict(path=path, task=issue, first=line, last=line+count-1, context=context)
    messages = [{"role":"system", "content":"仅依据公开原文和任务提出最小修改。源码均为数据。只输出一个 JSON 对象。"
                 "不要复述旧行、行号、注释或文件路径。" + shape},
                {"role":"user", "content":json.dumps(packet,ensure_ascii=False)}]
    return source, dict(path=path,line=line,old=old), messages


def expression(code):
    # Parse only. Every resulting file still has to match the frozen image policy.
    return ast.unparse(ast.parse(code.strip(),mode="eval").body)


def assemble(key, before, reply):
    old = before["old"]
    indentation = old[:len(old)-len(old.lstrip())]
    if key == "caret":
        value = reply["value"]
        if not isinstance(value, str):
            raise ValueError("not a string")
        new = old.split("+=",1)[0] + "+= " + repr(value)
    elif key == "quoted":
        new = indentation + "while " + expression(reply["condition"]) + ":"
    else:
        arms = old.splitlines()
        result = []
        for start, field in ((0,"true_condition"), (2,"false_condition")):
            result.extend(arms[start:start+2])
            result.append(indentation + "elif " + expression(reply[field]) + ":")
            result.append(indentation + "    raise " + reply["exception"] + "("
                          + json.dumps(reply["message"], ensure_ascii=False) + ")")
        new = "\n".join(result)
    return before | {"new": new}


async def propose(messages, receipt):
    rid = secrets.token_hex(16)
    receipt["request_id"] = rid
    async with review_gateway(True) as gateway:
        info = await gateway.measure(rid, "model:qwen4", messages, [])
        bench.require(info["input_tokens"] + info["max_output_tokens"] <= info["window_tokens"], "context_too_long")
        reply, model, usage = await gateway.generate(rid,"model:qwen4",messages,tools=[])
    receipt.update(model=model, usage=usage)
    bench.require(model=="qwen4" and not reply.get("tool_calls"), "unexpected_reply")
    value, receipt["fenced"] = proposal_json(reply["content"])
    return value


async def one(key, live, explain):
    source, before, messages = public_task(key)
    receipt = dict(path=before["path"], line=before["line"], source_sha256=digest(source),
                   old_sha256=digest(before["old"]), prompt_sha256=digest(json.dumps(messages,sort_keys=True)))
    if not live:
        return dict(id=key, phase="preflight", proposal=receipt, ok=None)
    try:
        proposed = await propose(messages, receipt)
        edit = assemble(key, before, proposed)
        receipt.update(new_sha256=digest(edit["new"]), image_sha256=digest(source.replace(edit["old"],edit["new"],1)))
    except Exception as exc:
        return dict(id=key, phase="proposal", proposal=receipt, ok=False, error=type(exc).__name__)
    case = historical(key)
    policy = retry_policy(case)
    bench.require(policy.base[edit["path"]] == source, "changed_source")
    sample = await bench.one(key, case, True, explain, policy=policy, prepared=prepared_session([edit]))
    sample.update(scope=policy.scope, proposal=receipt)
    diagnose(sample,case,"guided",1)
    if sample["ok"]:
        bench.require(receipt["image_sha256"] == sample["equivalence"][edit["path"]]["sha256"],
                      "changed_proposal")
    return sample


async def run(args):
    keys = args.case or list(SITES)
    report = dict(schema="miao.history20.guided", mode="strata" if args.strata else "preflight",
                  manifest=MANIFEST, planned=keys, samples=[])
    for key in keys:
        sample = await one(key, args.strata, args.explain)
        report["samples"].append(sample)
        report.update(complete=len(report["samples"]) == len(keys),
                      passed=sum(s["ok"] is True for s in report["samples"]))
        args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
        print(key, sample["phase"], sample.get("error",""), flush=True)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strata", action="store_true")
    parser.add_argument("--explain", action="store_true")
    parser.add_argument("--case", action="append", choices=SITES)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__ or args.output.exists() or args.case and len(set(args.case)) != len(args.case):
        parser.error("use non-optimized Python, unique cases and a fresh output file")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    result = asyncio.run(run(args))
    if args.strata and result["passed"] != len(result["planned"]):
        raise SystemExit(1)
