"""Four model collaboration on a closed two-function exercise. Never opens a project or runs model text."""
import argparse
from hashlib import sha256
from itertools import product
import json
import re
from pathlib import Path
import sys
import tempfile

from beta_team import SOL, KIMI, TERRA, SYSTEM, ints
from coding_check import project
from providers import CLOUD

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agentflow"))
from miao.behavior_checks import owner_checks
from miao.source_patch import assemble, symbols, windows

# Fixed synthetic code. The only information forwarded across requests is bounded integers.
SCOPE = ("A synthetic tariff has two functions. Function 0 total(q) uses function 1 billed(q). "
         "For non-positive integer quantities total is zero. For positive quantities bill only "
         "the units above a free quota L at 3 each. Add handling H only when the billed quantity is positive. ")
ORDER = SCOPE + "Return JSON [first_id,second_id] in dependency-first implementation order."
PARAMETERS = SCOPE + "Choose test parameters. Return only JSON [L,H], L between 5 and 30, H between 1 and 4."
CHOICES = (" Select one replacement in each group. For billed(q) return "
           "0:max(q+L,0), 1:max(q-L,0), 2:max(q-L+1,0). For total(q) set b=billed(q) then return "
           "0:3*b+H, 1:3*b if b>0 else H, 2:3*b+H if b>0 else 0.")
LANES = [("design", SOL), ("examples", KIMI), ("read", "qwen4"), ("review", TERRA)]


def question(i, answers):
    if i < 2:
        return [ORDER, PARAMETERS][i]
    order, (limit, fee) = answers[:2]
    context = SCOPE + f"L={limit}, H={fee}, dependency-first order={order}." + CHOICES
    if i == 2:
        return ("合成计费练习。仅输出由两个整数构成的 JSON 数组，不要代码和说明。"
                f"正整数数量 q 的免费额度是 {limit}，只对超出部分每单位收取 3。"
                f"计费量大于零时另加固定费用 {fee}。零或负数不收费。"
                f"先实现依赖再实现调用方，顺序为 {order}。"
                f"请选择计费量 b 的表达式编号，0=max(q+{limit},0)，1=max(q-{limit},0)，2=max(q-{limit}+1,0)。"
                f"再选总价编号，0=3*b+{fee}，1=3*b if b>0 else {fee}，2=3*b+{fee} if b>0 else 0。"
                "按 [计费量编号,总价编号] 作答，两个数字各自只能是 0、1 或 2。")
    return (context + f" Candidate [billed_choice,total_choice]={answers[2]}. Independently check zero, "
            "the exact quota and one more unit, and the implementation order. "
            "Return only JSON [order_ok,billed_ok,total_ok] as three integers, 0 or 1.")


def validate(i, raw):
    if i == 1:
        limit, fee = ints(raw, 2, 1, 30)
        if limit < 5 or fee > 4:
            raise ValueError("parameters out of scope")
    return ints(raw, 3 if i == 3 else 2, 0, [1, 30, 2, 1][i])


def vector(i, text):
    # Permit only one numeric array, optionally fenced. Do not forward model prose.
    match = re.fullmatch(r"\s*(?:```(?:json)?\s*)?(\[[\d,\s]+\])\s*(?:```)?\s*", text, re.IGNORECASE)
    if not match:
        raise ValueError(f"non-vector reply in {LANES[i][0]}")
    return validate(i, json.loads(match[1]))


def verify(answers):
    order, (limit, fee), selected, votes = [validate(i, a) for i, a in enumerate(answers)]
    billed, total = selected
    # Build and inspect syntax using only the fixed vocabulary. No generated Python is executed.
    raw = {"quota.py":"def billed(q):\n    return q\n",
           "invoice.py":"from quota import billed\n\ndef total(q):\n    b = billed(q)\n    return 0\n"}
    sites = symbols(raw)
    edges = windows(sites, [0], raw)[1]
    if "billed(q):" not in edges or "total(q):" not in edges:
        raise ValueError("caller or callee not visible")
    terms = [f"max(q+{limit},0)", f"max(q-{limit},0)", f"max(q-{limit}+1,0)"]
    cases = [f"3*b+{fee}", f"3*b if b>0 else {fee}", f"3*b+{fee} if b>0 else 0"]
    edits = assemble(raw, [("quota.py",2,2,"return "+terms[billed]), ("invoice.py",5,5,"return "+cases[total])])
    source = {e["path"]:raw[e["path"]].replace(e["old"],e["new"]) for e in edits}
    # Check the inner function with the product assertion evaluator and test the pair separately.
    snippet = {}
    owner_checks(f"assert billed(q) == (q-{limit} if q>{limit} else 0)",
                 {"quota.py":(source["quota.py"],2,2)}, {"quota.py":snippet})
    checks = snippet["checks"]
    valid = []
    for a,b in product(range(3), repeat=2):
        for q in range(-10, 121):
            due = [max(q+limit,0), max(q-limit,0), max(q-limit+1,0)][a]
            result = [3*due+fee, 3*due if due>0 else fee, 3*due+fee if due>0 else 0][b]
            expected = 0 if q<=limit else sum(3 for _ in range(limit,q)) + fee
            if result != expected:
                break
        else:
            valid.append([a,b])
    return dict(passed=order==[1,0] and valid==[selected] and votes==[1,1,1] and checks[0]["passed"],
                inputs=131, alternatives=9, valid=valid, owner=checks,
                patches={p:sha256(text.encode()).hexdigest() for p,text in source.items()})


def replay(report):
    if (report["openai_proxy"]!="127.0.0.1:10808" or report["tools"] or report["workspace_files"]
            or report["system"]!=SYSTEM or len(report["calls"])!=4):
        raise ValueError("unexpected team setup")
    answers = []
    for i, (call, (lane, model)) in enumerate(zip(report["calls"], LANES)):
        prompt = question(i, answers)
        if (call["model"] != model or call["lane"] != lane or prompt != call["prompt"]
                or call["sha256"] != sha256(prompt.encode()).hexdigest()
                or model in (SOL,TERRA) and not call["via_proxy"]
                or model == KIMI and call["via_proxy"] != report["kimi_proxy"]):
            raise ValueError("inconsistent routing or prompt")
        answers.append(validate(i, call["answer"]))
    result = verify(answers)
    if result != report["result"]:
        raise ValueError("inconsistent verdict")
    return result


def run(api, report):
    models = api("models")
    if not models["qwen4"]["local_strata"] or not all(models[m]["via_proxy"] for m in (SOL, TERRA)):
        raise ValueError("expected local and proxied routes")
    answers = []
    for i, (lane, model) in enumerate(LANES):
        prompt = question(i, answers)
        result = api("project/propose", {"task":{"lane":lane}, "synthetic":True, "remaining":150000, "prompt":prompt})
        if result["model"] != model or model in (SOL,TERRA) and not result["via_proxy"]:
            raise ValueError("wrong project route")
        try:
            answer = vector(i, result["text"])
        except ValueError:
            report["invalid"] = {"model":model, "length":len(result["text"]), "id":result["request"],
                                 "sha256":sha256(result["text"].encode()).hexdigest()}
            raise
        answers.append(answer)
        report["calls"].append(dict(lane=lane, model=model, via_proxy=result["via_proxy"], id=result["request"],
                                    usage=result["usage"], prompt=prompt, sha256=sha256(prompt.encode()).hexdigest(),
                                    answer=answer))
        print(lane, model, answer, flush=True)
    report["result"] = verify(answers)
    replay(report)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--kimi-proxy", action="store_true", help="use the local 10808 CONNECT proxy for Kimi too")
    args = ap.parse_args()
    if args.output.exists() or json.loads(CLOUD.read_bytes())["openai_proxy"]!="http://127.0.0.1:10808":
        ap.error("fresh output and explicit loopback proxy required")
    report = dict(schema="miao.beta2.tariff",openai_proxy="127.0.0.1:10808",system=SYSTEM,
                  workspace_files=0,tools=[],calls=[])
    with tempfile.TemporaryDirectory(prefix="miao-tariff-") as tmp:
        base = Path(tmp)
        (base/"repo").mkdir()
        proxy = "http://127.0.0.1:10808" if args.kimi_proxy else None
        report["kimi_proxy"] = args.kimi_proxy
        with project(base, cloud=True, kimi_proxy=proxy) as api:
            try:
                run(api, report)
            finally:
                report["spent_micros"]=api("usage")["spent_micros"]
                args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf8")
    if not report["result"]["passed"]:
        raise SystemExit("model comparison failed")


if __name__ == "__main__":
    main()
