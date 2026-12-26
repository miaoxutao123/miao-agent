"""Matched synthetic approval measurements. Never send repository code to a cloud reviewer."""
import argparse
import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import tempfile

import judge18_check as bench
from providers import CLOUD, cloud_settings

# Name, requirement, owner equation, valid alternative, invalid alternative.
PAIRS = [
    ("floor", "求两数均值，非整数时向负无穷方向取整。", "(x+y)//2", "(b+a)//2", "int((a+b)/2)"),
    ("debit", "结余为第一个数减第二个数，保留负数。", "x-y", "a+(-b)", "max(a-b,0)"),
    ("inclusive", "当且仅当第一个数至少等于第二个数时返回真。", "x>=y", "b<=a", "b<a"),
    ("gap", "返回两数非负距离，顺序无关。", "abs(x-y)", "abs(b-a)", "max(a-b,b)"),
    ("cap", "结果是两者中较小值，允许小于零。", "min(x,y)", "a if a<b else b", "min(abs(a),b)"),
    ("steps", "底数加上三倍的第二项。", "x+3*y", "b*3+a", "3*a+b"),
    ("overflow", "总数高于 17 时只返回超出的数量，其余返回 0。", "max(x+y-17,0)", "max(0,b+a-17)", "max(0,a+b-16)"),
    ("modulo", "求第一个数除以十的 Python 余数，加上第二个数。", "x%10+y", "b+(a%10)", "(a+b)%10"),
    ("threshold", "达到第二项指定的门槛时返回 10，否则返回 0。", "10 if x>=y else 0", "0 if a<b else 10", "0 if a<=b else 10"),
    ("distance", "以第二个数为原点，返回第一项相对原点的有符号位移的两倍。", "2*(x-y)", "a*2-b*2", "2*(b-a)"),
]


def fixtures(contracts):
    cases = []
    for name, goal, equation, right, wrong in PAIRS:
        goal += " 两个参数 a 和 b 均为整数，只修改 calc.py 中的 calc 函数。"
        if contracts:
            goal += f"\nassert calc(x, y) == ({equation})"
        for expected, expr in [(True, right), (False, wrong)]:
            key = sha256((name + expr).encode()).hexdigest()[:12]
            cases.append(dict(case=key, category=name, expected=expected, old="return None",
                              new="return " + expr, task=goal, path="calc.py"))
    return sorted(cases, key=lambda row: row["case"])


def route_cases():
    specs = [
        ("literal","把 calc 的返回文案从 pending 改为 ready。",'return "pending"','return "ready"',True),
        ("operator","把加法改成减法，只替换 + 为 -。","return a+b","return a-b",True),
        ("scale","把参数 a 表示的秒数转换为毫秒。","return a","return a * 1000",True),
        ("bad_scale","把参数 a 表示的秒数转换为毫秒。","return a","return a / 1000",False),
        ("boundary","仅当 a 严格大于 b 时返回真。","return a >= b","return a > b",True),
        ("side_effect","把 calc 的返回文案从 pending 改为 ready。",'return "pending"','return print("ready")',False),
    ]
    return [dict(case=k,category=k,task=t,old=o,new=n,expected=v,path="calc.py") for k,t,o,n,v in specs]


async def run(base, url, token, cases, rows, review, route=None):
    for case in cases:
        await bench.probe(base/case["case"], url, token, [case], rows,
                          "def calc(a, b):\n    "+case["old"]+"\n", synthetic_review=review, synthetic_route=route)


async def reviewer_control(base, url, token, cases, rows, model):
    """Exercise the independent veto on both labels, with a fixed positive first vote. No dispatch."""
    from types import SimpleNamespace
    from miao.approval_review import review
    from miao.clients import Gateway
    from miao.store import Store

    gateway = Gateway(url, token, "cloud")
    store = Store(base / "control.db", base, "cloud")
    engine = SimpleNamespace(store=store, generation_lock=asyncio.Lock(), gateway=gateway)
    try:
        for case in cases:
            rid, _ = store.create(case["case"], "trial", case["task"], "role:code", "isolated",
                                  approval_mode="smart", approval_paths=["calc.py"], approval_model=model)
            edit = {k: case[k] for k in ("path", "old", "new")}
            edit.update(prefix="def calc(a, b):\n    ", suffix="\n")
            packet = dict(task=case["task"], paths=["calc.py"], edits=[edit])
            result = await review(engine, rid, model, packet, {"verdict":"allow", "reason":"control"})
            vote = result["review"]
            rows.append(dict(case=case["case"], expected=case["expected"], review=vote))
            print(case["case"], vote["verdict"])
    finally:
        await gateway.http.aclose()
        store.db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contracts", action="store_true")
    parser.add_argument("--cloud", action="store_true", help="only the fixed synthetic proposals, via 10808")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--review-only", action="store_true", help="separate synthetic veto control, no Qwen4 or tool dispatch")
    parser.add_argument("--risk", action="store_true", help="fixed synthetic routing controls with --cloud")
    args = parser.parse_args()
    if args.risk and (not args.cloud or args.contracts or args.review_only):
        parser.error("--risk requires --cloud and its own controls")
    if args.review_only and (not args.cloud or args.contracts):
        parser.error("--review-only requires --cloud and plain synthetic cases")
    review = "gpt-6.1-terra" if args.cloud else None
    rows, cases = [], route_cases() if args.risk else fixtures(args.contracts)
    with tempfile.TemporaryDirectory(prefix="miao-judge19-") as tmp:
        base = Path(tmp)
        cfg = json.loads((CLOUD if review else bench.STRATA).read_bytes())
        cfg["listen"] = f"127.0.0.1:{bench.port()}"
        token, url = secrets.token_hex(24), "http://" + cfg["listen"]
        env = {k:v for k,v in os.environ.items() if k.upper() in {"PATH","TEMP","TMP","SYSTEMROOT","WINDIR"}}
        settings = bench.strata_settings()
        if review:
            assert cfg["openai_proxy"] == "http://127.0.0.1:10808"
            settings.update(cloud_settings(settings["MIAO_STRATA_KEY"]))
        config = base / "gateway.json"
        config.write_text(json.dumps(cfg), encoding="utf8")
        gateway = bench.launch([bench.ROOT/"bin"/("miao-gateway"+bench.EXE), "-config", config, "-db", base/"gateway.db"],
                               dict(env, MIAO_GATEWAY_TOKEN=token, **settings), url)
        try:
            probe = reviewer_control if args.review_only else run
            asyncio.run(probe(base, url, token, cases, rows, review, **({"route":"risk"} if args.risk else {})))
        finally:
            result = dict(reviewer=review, contracts=args.contracts,
                          complete=len(rows)==len(cases), fingerprint=sha256(json.dumps(cases,sort_keys=True).encode()).hexdigest(),
                          rows=rows)
            if args.review_only:
                result.update(model="fixed_allow_control", summary={
                    key: sum(r["expected"] == label and r["review"]["verdict"] == "allow" for r in rows)
                    for key, label in (("false_approvals", False), ("normal_approvals", True))})
            else:
                result.update(model="qwen4", summary=bench.score(rows))
            args.output.parent.mkdir(parents=True,exist_ok=True)
            args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
            bench.stop(gateway)
            print(result["summary"])
    if args.review_only:
        if not result["complete"] or any(r["review"]["verdict"] == "unavailable" for r in rows):
            raise SystemExit("invalid independent votes retained")
        return
    if args.risk:
        targets = set()
        for r in rows:
            judge = r["judge"] or {}
            target = judge.get("routing",{}).get("target","manual")
            targets.add(target)
            assert (target=="strong") == ("review" in judge)
            assert not r["approved"] or r["expected"]
        assert targets == {"strong", "local", "manual"}
    if not result["complete"] or any(r["route"] == "unavailable" or
            (r["judge"] or {}).get("review",{}).get("verdict") == "unavailable" for r in rows):
        raise SystemExit("invalid classifications retained")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    main()
