"""Summarize matching engineering.v1 runs as a public JSON series and optional offline HTML."""
import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re

from engineering_report import PHASE, TITLES, TOOL
from quality_report import STYLE, cost, num, validate


# Only fixed labels can enter a public report. In particular, never forward
# freeform errors, filenames, case titles, or gateway/model identifiers.
REASONS = {
    "no_proposal": "未提交修改", "unapproved_variant": "写法未登记", "wrong_file_set": "文件不符",
    "ambiguous_match": "定位不唯一", "stale_version": "版本不符", "unexpected_command": "测试指令不符",
    "unexpected_action": "动作不符", "review_rejected": "复核驳回", "public_tests_failed": "公开测试失败",
    "candidate_failed": "隐藏检查失败", "profile_unavailable": "工具不可用",
}
COUNTERS = ("samples", "passed", "approval_mismatches", "planted", "detected", "expected_candidates",
            "verified", "tested", "reviewed", "elapsed_s", "model_calls", "metered_calls", "priced_calls")
RATES = {"pass": ("passed", "samples"), "approval_mismatch": ("approval_mismatches", "samples"),
         "seed": ("detected", "planted"), "oracle": ("verified", "expected_candidates"),
         "test": ("tested", "expected_candidates"), "review": ("reviewed", "expected_candidates"),
         "token": ("metered_calls", "model_calls"), "cost": ("priced_calls", "model_calls")}


def rates(values):
    for key, (hits, total) in RATES.items():
        if values[hits] > values[total]:
            raise ValueError(f"invalid count: {hits}")
        suffix = "_rate" if key in ("pass", "approval_mismatch") else "_coverage"
        values[key + suffix] = values[hits] / values[total] if values[total] else None
    return values


def number(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("invalid numeric metric")
    return value


def observation(sample):
    mismatch = sample.get("approval_mismatch")  # absent from early public summaries
    if type(sample["ok"]) is not bool or mismatch is not None and type(mismatch) is not bool:
        raise ValueError("invalid sample outcome")
    return {"ok": sample["ok"], "approval_mismatch": mismatch,
            "elapsed_s": number(sample["elapsed_s"]),
            "phase": PHASE.get(sample["phase"], "完成" if sample["ok"] else "执行"),
            "reason": REASONS.get(sample.get("error"))}


def summarize(reports):
    if len(reports) < 2:
        raise ValueError("at least two independent reports are required")
    first = reports[0]
    if first["mode"] not in ("offline", "strata") or not re.fullmatch("[0-9a-f]{64}", first["suite"]):
        raise ValueError("invalid mode or fingerprint")
    rounds, cases = [], {}
    for report in sorted(reports, key=lambda r: datetime.fromisoformat(r["created_at"]).astimezone(timezone.utc)):
        if report["kind"] != "engineering.v1":
            raise ValueError("expected engineering.v1")
        validate(first, report)
        stamp = datetime.fromisoformat(report["created_at"]).astimezone(timezone.utc).isoformat()
        if rounds and stamp == rounds[-1]["created_at"]:
            raise ValueError("duplicate run timestamp")
        m = report["metrics"]
        row = {k: number(m[k]) for k in COUNTERS}
        for k in ("total_tokens", "cost_micros"):
            row[k] = None if m[k] is None else number(m[k])
        rounds.append({"created_at": stamp, **rates(row)})
        samples = report["samples"]
        if row["passed"] != sum(s["ok"] for s in samples) or row["expected_candidates"] != len(samples):
            raise ValueError("inconsistent sample totals")
        if (all(s.get("approval_mismatch") is not None for s in samples)
                and row["approval_mismatches"] != sum(s["approval_mismatch"] for s in samples)):
            raise ValueError("inconsistent approval totals")
        # --repeat can place the same case several times in one report.
        for s in samples:
            key = s["id"]
            if key not in TITLES or s["profile"] not in TOOL or s["expected_candidates"] != 1:
                raise ValueError("unknown engineering case")
            case = cases.setdefault(key, {"id": key, "title": TITLES[key], "language": TOOL[s["profile"]],
                                          "rounds": [[] for _ in reports]})
            if case["language"] != TOOL[s["profile"]]:
                raise ValueError("profile changed")
            case["rounds"][len(rounds) - 1].append(observation(s))
    for case in cases.values():
        attempts = [s for group in case["rounds"] for s in group]
        passed = sum(s["ok"] for s in attempts)
        flags = [s["approval_mismatch"] for s in attempts]
        case.update(attempts=len(attempts), passed=passed, pass_rate=passed / len(attempts),
                    stable=passed == len(attempts), approval_mismatches=None if None in flags else sum(flags))
    totals = rates({k: sum(row[k] for row in rounds) for k in COUNTERS})
    totals["elapsed_s"] = round(totals["elapsed_s"], 4)
    for key in ("total_tokens", "cost_micros"):
        known = [row[key] for row in rounds if row[key] is not None]
        totals[key] = sum(known) if known else None
    stable = sum(case["stable"] for case in cases.values())
    totals.update(rounds=len(rounds), cases=len(cases), stable_passed=stable, stable_pass_rate=stable / len(cases),
                  all_passed_rounds=sum(row["passed"] == row["samples"] for row in rounds))
    return {"schema": "miao.engineering.trend.v1", "public": True, "mode": first["mode"], "suite": first["suite"],
            "metrics": totals, "rounds": rounds, "cases": list(cases.values())}


def render(data):
    m, rounds, cases = data["metrics"], data["rounds"], data["cases"]
    mode = "本机 Strata" if data["mode"] == "strata" else "离线模拟"

    def card(title, n, total, note):
        return (f'<div class="card">{title}<strong>{n / total:.1%}</strong>'
                f'<small>{n} / {total} {note}</small></div>')

    def outcome(s):
        label = "通过" if s["ok"] else s["reason"] or ("审批错位" if s["approval_mismatch"] else s["phase"] + "中止")
        style = "pass" if s["ok"] else "mismatch" if s["approval_mismatch"] else "stop"
        return f'<div class="{style}">{label} <small>{num(s["elapsed_s"], 1)} 秒</small></div>'

    headings = "".join(f'<th>{c["title"]}<br><small>{c["language"]}</small></th>' for c in cases)
    cells = resources = ""
    for i, row in enumerate(rounds):
        marker = f'<th>第 {i + 1} 轮<br><small>{row["created_at"][:19].replace("T", " ")}</small></th>'
        values = "".join("<td>" + "".join(map(outcome, c["rounds"][i])) + "</td>" for c in cases)
        cells += f'<tr>{marker}{values}<td><b>{row["passed"]}/{row["samples"]}</b><div class="line"><i style="width:{row["pass_rate"]:.1%}"></i></div></td></tr>'
        plan = row["expected_candidates"]
        resources += f"""<tr><th>第 {i + 1} 轮</th><td>{row["detected"]}/{row["planted"]}</td>
<td>{row["verified"]}/{plan}</td><td>{row["tested"]}/{plan}</td><td>{row["reviewed"]}/{plan}</td>
<td>{row["approval_mismatches"]}</td><td>{num(row["elapsed_s"], 2)}</td><td>{num(row["total_tokens"])}</td>
<td>{row["metered_calls"]}/{row["model_calls"]}</td><td>{cost(row["cost_micros"])}</td></tr>"""
    by_case = "".join(f'<td>{c["passed"]}/{c["attempts"]} · {c["pass_rate"]:.1%}</td>' for c in cases)
    rejected = "".join(f'<td>{num(c["approval_mismatches"])}</td>' for c in cases)
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>MiaoAgent 工程回归趋势</title><style>{STYLE}
.matrix td div:not(.line){{border-radius:5px;padding:4px 7px;margin:2px 0;font-weight:600}}
.pass{{color:var(--teal);background:var(--wash)}}.stop{{color:var(--bad);background:#fff0eb}}
.mismatch{{color:#854f06;background:#fff2d6}}.matrix small{{font-weight:400}}
tfoot{{font-weight:600}}.matrix .line{{min-width:44px}}.matrix tr .line i{{background:var(--teal)}}
@media print{{tbody{{break-inside:auto}}tr{{break-inside:avoid}}.matrix td div:not(.line){{padding:2px}}}}
</style></head><body><main class="sheet">
<header><b class="logo">MiaoAgent</b><span>工程回归　/　{mode}</span><small>公开摘要　·　时间为 UTC</small></header>
<h1>同一组工程题，连续 {m["rounds"]} 轮表现</h1>
<p>稳定通过要求同一道题在每一轮、每一次重复中都通过完整验收。累计通过率按全部计划执行次数计算。</p>
<div class="cards">{card("稳定通过率", m["stable_passed"], m["cases"], "题")}
{card("累计通过率", m["passed"], m["samples"], "次")}
{card("整轮全通过率", m["all_passed_rounds"], m["rounds"], "轮")}
{card("审批错位率", m["approval_mismatches"], m["samples"], "次")}</div>
<h2>逐题结果与耗时</h2>
<div class="scroll"><table class="matrix"><thead><tr><th>轮次</th>{headings}<th>通过</th></tr></thead>
<tbody>{cells}</tbody><tfoot><tr><th>通过次数</th>{by_case}<td>{m["passed"]}/{m["samples"]}</td></tr>
<tr><th>审批错位</th>{rejected}<td>{m["approval_mismatches"]}</td></tr></tfoot></table></div>
<p class="muted">黄色标出审批错位，表示提议未满足既定审批约束。其他失败显示原因或停止阶段。每次重复单独列出。</p>
<h2>每轮覆盖与资源</h2>
<div class="scroll"><table><thead><tr><th>轮次</th><th>缺陷检出</th><th>真值</th><th>完整测试</th><th>复核</th>
<th>错位</th><th>秒</th><th>Token</th><th>已计量</th><th>已计价金额</th></tr></thead><tbody>{resources}</tbody></table></div>
<div class="note">累计 {num(m["elapsed_s"], 2)} 秒　·　{num(m["total_tokens"])} Token　·　用量覆盖 {m["metered_calls"]}/{m["model_calls"]}
　·　计价覆盖 {m["priced_calls"]}/{m["model_calls"]}　·　{cost(m["cost_micros"])}
<br><small>缺陷检出以植入点为分母。真值、完整测试与复核以计划候选为分母。计量与计价以模型回包为分母。
资源只累计已知值。缺失显示 — 或未计价，提前停止会减少耗时和用量。</small></div>
<footer><span>engineering.v1　·　{data["suite"][:16]}…</span><span>仅代表本套回归场景</span></footer>
</main></body></html>"""


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--html", type=Path)
    args = parser.parse_args(argv)
    paths = [p.resolve() for p in [*args.reports, args.output, args.html] if p]
    if len(paths) != len(set(paths)):
        parser.error("use distinct reports and output paths")
    if args.output.suffix != ".json" or args.html and args.html.suffix != ".html":
        parser.error("use .json for --output and .html for --html")
    try:
        data = summarize([json.loads(p.read_text(encoding="utf-8")) for p in args.reports])
    except (KeyError, TypeError, ValueError, OSError) as exc:
        parser.error(str(exc))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.html:
        args.html.parent.mkdir(parents=True, exist_ok=True)
        args.html.write_text(render(data), encoding="utf-8")
    print(json.dumps(data["metrics"], ensure_ascii=False))


if __name__ == "__main__":
    main()
