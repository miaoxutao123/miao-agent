"""Second attempt on failed integer comparisons, separate from first-pass measurement."""
import argparse
import asyncio
from functools import partial
import json
from pathlib import Path
import secrets
import tempfile

import corpus19 as suite
from corpus_verify19 import RECEIPT, replay, verify


async def retry(receipt, gateway, output):
    if (await gateway.info("models"))["qwen4"].get("local_strata") is not True:
        raise ValueError("expected local Strata")
    rows = []
    for (meta, files, case), previous in zip(suite.snapshots(), receipt["samples"], strict=True):
        if previous["fixed"]:
            continue
        sample, messages = suite.prepare(meta, files, case)
        if sample["prompt_sha256"] != previous["prompt_sha256"]:
            raise ValueError("changed question")
        # The reviewer sees the previous attempt and public task. Keep the oracle, reference
        # operator, target and hidden checks out of the messages. Don't change the first receipt.
        messages += [
            {"role":"assistant", "content":json.dumps(previous["proposal"])},
            {"role":"user","content":(
                "请独立复核上个提案。仅依据公开需求和源码，对候选比较的左右操作数分别取小于、等于和大于的值，"
                "检查零、负数、临界点和临界点两侧。注意原问题可能在相等时出现。选择最直接表达需求的条件。"
                "按相同格式只输出单个 JSON 对象，必须包含 path、line 和 op。")}]
        request = secrets.token_hex(16)
        msg, model, usage = await gateway.generate(request,"model:qwen4",messages,tools=[])
        if model != "qwen4" or msg.get("tool_calls"):
            raise ValueError("unexpected model or tools")
        proposal = None
        try:
            proposal, _ = suite.proposal_json(msg["content"])
        except ValueError:
            pass
        sample.update(suite.grade(sample, proposal), request_id=request)
        result = dict(name=meta["name"], model=model, previous=previous["request_id"], request_id=request,
                      proposal=sample["proposal"], usage=usage, equivalent=False)
        if sample["line_hit"]:
            with tempfile.TemporaryDirectory(prefix="miao-recheck-") as tmp:
                check = replay(Path(tmp), meta, case, files, sample, False)["proposal"]
            result.update(check)
        rows.append(result)
    output.write_text(json.dumps(dict(schema="miao.retry19", samples=rows,
                                      recovered=sum(r["equivalent"] for r in rows)),
                                 ensure_ascii=False, indent=2),encoding="utf8")
    print([(row["name"],row["equivalent"]) for row in rows])
    return all(r["equivalent"] for r in rows)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--input", type=Path, required=True)
    cli.add_argument("--sha256", default=RECEIPT)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    if args.output.exists():
        cli.error("choose a new report path")
    data = args.input.read_bytes()
    verify(data, args.sha256)
    if not asyncio.run(suite.local(args.output, run=partial(retry, json.loads(data)))):
        raise SystemExit("one or more proposed repairs still differ")
