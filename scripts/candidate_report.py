"""Read one or more completed candidate benchmarks and render their independently graded choices."""
import argparse
from html import escape
import json
from pathlib import Path

from candidate_check import STRATEGIES, evidence, fixture, identity, metrics
from quality_report import STYLE, cost, num


NAMES = {"baseline": "原提示", "caller": "调用链", "boundary": "边界", "counterexample": "反例"}
VERDICT = {"pass": "通过", "fail": "失败", "changes_requested": "返工", "unknown": "—"}
STATUS = {"historical": "上游解", "equivalent": "登记变体", "unknown_variant": "未登记",
          "out_of_scope": "范围外", "invalid_proposal": "无效提案", "no_patch": "未提交"}
STOP = {"verified": "公开检查和复核通过", "limit": "候选名额已用完", "call_budget": "调用额度已用完",
        "token_budget": "剩余 token 不足", "unmetered": "计量不完整", "incomplete": "证据不完整",
        "suite_budget": "整轮预算已用完", "short_runway": "按已观测提案成本估算，余额不足以完成复核"}


def validate(data):
    plans = STRATEGIES[:len(data["strategies"])]
    policy = data.get("policy")
    if (data["mode"] not in ("offline", "strata") or data["kind"] != ("candidates.v2" if policy else "candidates.v1")
            or [key for key, _ in plans] != data["strategies"] or len(plans) < 2):
        raise ValueError("未知评估版本或策略")
    if data["finished"]:
        items = [(r["id"], fixture(r["id"])) for r in data["rounds"]]
        if len(items) != data["expected"] or data["suite"] != identity(items, plans, data["mode"] == "strata", policy)["suite"]:
            raise ValueError("题库、提示或轮次指纹不匹配")


def attempt(sample, decision, truth, chosen):
    item = evidence(sample)
    digest = decision.get("patch_sha256")
    fingerprint = escape(digest[:10]) if digest else "—"
    duplicate = sample.get("duplicate_of")
    state = "同 " + NAMES[duplicate] if duplicate else STATUS[sample["disposition"]]
    if not duplicate and (prior := sample.get("proposal", {}).get("duplicate_of")):
        state += " · 同" + NAMES[prior]
    quality = "—" if truth is None else "通过" if truth["passed"] else "失败"
    selected = " ✓" if chosen else ""
    failure = ""
    if sample.get("error"):
        detail = escape(sample["phase"]) + " / " + escape(sample["error"])
        failure = f'<tr><td class="failure" colspan="10">{detail}</td></tr>'
    return f"""<tr><th>{NAMES[item["id"]]}{selected}</th>
<td>{num(decision.get("rank"))}</td><td>{state}</td><td><code>{fingerprint}</code></td>
<td>{"是" if item["approved"] else "否"}</td><td>{VERDICT[item["test"]]}</td><td>{VERDICT[item["review"]]}</td>
<td>{quality}</td><td>{num(sample["usage"]["total_tokens"])}</td><td>{num(sample["elapsed_s"],1)}</td></tr>{failure}"""


def section(index, result):
    ranking = result.get("ranking", {})
    selected = ranking.get("selected")
    order = {x["id"]: x for x in ranking.get("ranked", [])}
    rows = "".join(attempt(sample, order.get(sample["id"], {}), result["truth"].get(sample["id"]),
                           sample["id"] == selected) for sample in result["attempts"])
    if result["phase"] != "complete":
        label = "未完成验收 · " + escape(result.get("error", result["phase"]))
    elif not selected:
        label = "没有满足条件的候选"
    else:
        label = "选中" + NAMES[selected] + ("，独立验收通过" if result["selected_passed"] else "，独立验收失败")
    repo = escape(result["sources"]["repo"])
    note = ""
    if budget := result.get("budget"):
        progression = " → ".join(NAMES[s["id"]] for s in result["attempts"]) or "未启动"
        reason = STOP.get(result.get("stop"), "验收中断")
        note = f"<p>{progression}　·　{reason}，省去 {num(budget['skipped'])} 个候选。</p>"
        if "used_calls" in budget:
            note += (f"<p>调用 {num(budget['used_calls'])} / {num(budget['max_calls'])} 次，"
                     f"token {num(budget['used_tokens'])} / {num(budget['max_tokens'])}。")
            if budget["refused_reservation"]:
                note += f"下一次需预留 {num(budget['refused_reservation'])} token，未发送。"
            note += "</p>"
        if proof := result.get("equivalence"):
            checks = proof["checks"]
            chosen = checks.get(selected)
            status = "无入选补丁" if not chosen else "通过" if chosen["passed"] else "发现差异"
            if result["phase"] == "complete":
                note += (f"<p>上游对照通过，原缺陷已复现。每份核准补丁另比对 {num(proof['vectors_per_patch'])} "
                         f"组输入。入选补丁的差分结果为{status}。</p>")
    return f"""<section><h2>{index}　{escape(result['title'])} <small>{repo}</small></h2>
<p>{label}</p>{note}<div class="scroll"><table><thead><tr><th>策略</th><th>排名</th><th>提案</th><th>补丁摘要</th>
<th>执行审批</th><th>公开测试</th><th>复核</th><th>隐藏</th><th>Token</th><th>秒</th></tr></thead>
<tbody>{rows}</tbody></table></div></section>"""


def render(*reports):
    header = reports[0]
    for data in reports:
        validate(data)
        if any(data.get(key) != header.get(key) for key in ("mode", "strategies", "schema", "policy")):
            raise ValueError("请分别展示不同模型环境或策略组合")
    cases = [r for data in reports for r in data["rounds"]]
    m = metrics(cases)
    baseline, total = m["baseline_resources"], m["resources"]
    mode = "本机 Strata" if header["mode"] == "strata" else "离线固定回复"
    details = "".join(section(i, c) for i, c in enumerate(cases, 1))
    def resource(title, data):
        return f"""<tr><th>{title}</th><td>{num(data['elapsed_s'],1)}</td>
<td>{data['metered_calls']} / {data['model_calls']}</td><td>{num(data['total_tokens'])}</td>
<td>{data['priced_calls']} / {data['model_calls']}</td><td>{cost(data['cost_micros'])}</td></tr>"""
    incomplete = sum(d["expected"] - len(d["rounds"]) for d in reports)
    summary = ""
    if limits := header.get("policy"):
        summary = (f'<p>按公开结果追加候选，共省去 {m["skipped"]} 个候选名额。'
                   f'已核准的不同补丁中有 {m["semantic_passed"]} / {m["semantic_checked"]} 份通过与上游实现的差分检查。'
                   '有限输入只能验证已覆盖的行为，不能证明所有输入都等价。</p>')
        if limits["total_calls"] or limits["total_tokens"]:
            summary += (f'<p>每份报告全程限额为 {num(limits["total_calls"])} 次调用，'
                        f'{num(limits["total_tokens"])} token。</p>')
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>候选补丁竞争</title><style>{STYLE}section{{break-inside:avoid}}.failure{{color:var(--bad);text-align:left}}
@media print{{@page{{size:landscape}}.scroll{{overflow:visible}}}}</style></head><body><main class="sheet">
<header><b class="logo">MiaoAgent</b><span>候选补丁竞争　/　{mode}</span><small>{header["kind"]}</small></header>
<h1>独立尝试能否补救首次失败</h1>
<p>每题从同一份真实上游父本出发。首个候选与单次盲测使用相同提示，其他候选分别从新的工作树、会话和服务开始。
先核对授权字节，执行完整公开测试和独立复核，选定结果后才检验各个候选的隐藏行为。</p>
<div class="cards"><div class="card">选中并通过<strong>{m["selected_passed"]} / {m["evaluated"]}</strong></div>
<div class="card">首次即通过<strong>{m["single_passed"]} / {m["evaluated"]}</strong></div>
<div class="card">补救 / 退步<strong>{m["rescued"]} / {m["regressed"]}</strong></div>
<div class="card">唯一提案 / 重复<strong>{m["distinct_proposals"]} / {m["repeated_proposals"]}</strong></div></div>
<div class="note">产生 {m["attempts"]} 次尝试，{m["available_passed"]} 题存在通过隐藏验收的已登记方案，
其中 {m["missed"]} 题未能选中并通过。{m["cases"]-m["evaluated"]} 题验收不完整，{incomplete} 题尚未记录，均未进入成功率分母。</div>
<p>同题同轮共比较 {m["proposals_observed"]} 份提案，重复项中有 {m["repeated_refused"]} 份未通过字节核对。
通过字节核对的补丁有 {m["distinct"]} 份不同内容，跳过 {m["duplicates"]} 次重复执行。
另有 {m["unmeasured_proposals"]} 份旧报告提案缺少去重证据。</p>
{summary}<h2>资源开销</h2>
<div class="scroll"><table><thead><tr><th>范围</th><th>秒</th><th>计量 / 调用</th><th>Token</th><th>计价 / 调用</th><th>已知费用</th></tr></thead>
<tbody>{resource('首个候选',baseline)}{resource('全部候选（含首个）',total)}</tbody></table></div>
<p>资源表只统计各次候选流程。含父本、参考解及隐藏验收的总耗时 {num(m["elapsed_s"],1)} 秒。计量不全时只合计已知部分。</p>
{details}
<div class="note">✓ 表示公开证据选中的候选。只有本次获得批准、公开测试与复核均通过且回执完整的候选才可入选。
等价证据优先改动行数少、文件数少、生成在先的候选。重复补丁不重复执行，也不继承其他候选的审批。
破折号表示没有对应证据。未登记提案不能据此判定语义错误。</div>
<footer><span>原项目未发布变更</span><span>离线固定回复仅检验评估流程</span></footer></main></body></html>"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    paths = [p.resolve() for p in args.reports]
    if args.output.suffix != ".html" or args.output.resolve() in paths or len(paths) != len(set(paths)):
        parser.error("use distinct inputs and a separate .html output")
    try:
        reports = [json.loads(p.read_text(encoding="utf-8")) for p in paths]
        if not all(d["finished"] for d in reports):
            raise ValueError("汇总只接收全部轮次已记录的报告")
        page = render(*reports)
    except (OSError, TypeError, KeyError, ValueError) as exc:
        parser.error(str(exc))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(page, encoding="utf-8")


if __name__ == "__main__":
    main()
