"""Render redacted project-regression results without any external assets."""
import argparse
from html import escape
import json
from pathlib import Path

from quality_report import STYLE, cost, delta, num, validate


PHASE = {"prepare": "环境准备", "reference": "原版", "seed": "植入缺陷", "agent": "编码运行", "approval": "审批",
         "candidate": "隐藏检查", "edit": "实际编辑", "test": "完整测试", "review": "独立复核"}
TOOL = {"python_unittest": "Python", "go": "Go", "cargo": "Rust"}
TITLES = {"py_receipts": "空测试误判", "py_context": "多字节上下文预算",
          "go_usage": "用量解析和向上取整", "rust_patch": "重叠补丁歧义"}
EXTRA = """
.sheet{max-width:1080px}.lineage{font:12px/1.6 Consolas,monospace;color:var(--muted)}
.case{padding:14px 0;border-top:1px solid var(--edge);break-inside:avoid}
.case h2{margin:0}.case p{margin:.35em 0}
.case strong{font-size:16px}.case code{font-weight:600;color:#31556b}
.compare{font-weight:400;color:var(--muted);display:block}
@media print{.case{padding:8px 0}.case strong{font-size:12px}.lineage{font-size:9px}
 th,td{padding:4px 3px}.note{padding:6px 8px;margin:8px 0}.case h2{font-size:12px}
 .cards{margin:8px 0}h1{margin:10px 0}.case p{margin:2px 0}}
"""


def public_summary(report):
    """Allowlist only counters and outcomes. No project paths, model aliases, or logs."""
    def numbers(values):
        return {k: v for k, v in values.items() if type(v) in (int, float, type(None))}
    data = {k: report[k] for k in ("schema", "kind", "suite", "mode", "created_at")}
    data.update(public=True, metrics=numbers(report["metrics"]), samples=[])
    for s in report["samples"]:
        tags = {t["tag"]: str(i) for i, t in enumerate(s["targets"], 1)}
        checked = s.get("seed", {}).get("triggered", [])
        data["samples"].append({
            "id": s["id"], "title": TITLES[s["id"]], "category": "fix", "profile": s["profile"],
            "ok": s["ok"], "phase": s["phase"], "elapsed_s": s["elapsed_s"], "usage": numbers(s["usage"]),
            "approval_mismatch": s.get("approval_mismatch"),
            "expected_candidates": 1, "targets": [{"tag": n} for n in tags.values()],
            "reference": {"passed": s.get("reference", {}).get("passed")},
            "seed": {"triggered": [tags[tag] for tag in checked]},
            "variants": {"equivalent": any(s["variants"].values())} if s.get("variants") else {},
            "probe": {"passed": s.get("probe", {}).get("passed")},
            "candidates": [{"full_passed": r["full_passed"], "verdict": r["verdict"]} for r in s["candidates"]],
        })
    return data


def badge(value):
    if value is None:
        return '<span class="muted">未核对</span>'
    return '<b class="good">通过</b>' if value else '<b class="bad">失败</b>'


def breakdown(sample, previous):
    row = next(iter(sample["candidates"]), {})
    usage = sample["usage"]
    tags = len(sample.get("seed", {}).get("triggered", []))
    size = len(sample["targets"])
    verdict = {"pass": "放行", "changes_requested": "驳回"}.get(row.get("verdict"), "未复核")
    variant = "—" if not sample.get("variants") else "等价" if any(sample["variants"].values()) else "原版"
    values = [badge(sample["ok"]), badge(sample.get("reference", {}).get("passed")), f"{tags}/{size}",
              variant, badge(sample.get("probe", {}).get("passed")), badge(row.get("full_passed")), verdict,
              num(usage["model_calls"]), num(usage["total_tokens"]), num(sample["elapsed_s"], 2)]
    if previous:
        for index, before, after in ((8, previous["usage"]["total_tokens"], usage["total_tokens"]),
                                     (9, previous["elapsed_s"], sample["elapsed_s"])):
            values[index] += f'<small class="compare">{delta(before, after)}</small>'
    title = f'{TOOL[sample["profile"]]} · {escape(sample["title"])}'
    return f'<tr><th>{title}</th>' + "".join(f"<td>{v}</td>" for v in values) + "</tr>"


def location(s):
    tags = set(s.get("seed", {}).get("triggered", []))
    def address(f):
        return f'{escape(f["path"])}:{int(f["line"])}' if "path" in f else f'检查点 {f["tag"]}'
    target = "　".join(f'<code>{address(f)}</code> {"检出" if f["tag"] in tags else "未检出"}'
                      for f in s["targets"])
    label = "　".join(map(escape, s.get("origins", [])))
    issue = ""
    if not s["ok"]:
        phase = PHASE.get(s["phase"], "执行")
        focus = escape(s.get("failed_path", ""))
        if s.get("candidates"):
            findings = s["candidates"][-1].get("findings", [])
            focus = "　".join(f'{escape(f["path"])}:{int(f["line"])}' for f in findings) or focus
        reason = f' · {escape(s["error"])}' if s.get("error") else ""
        issue = f'<p class="bad">停止于{phase}{reason}　{focus}</p>'
    return (f'<article class="case"><div class="row"><h2>{escape(s["title"])}</h2>'
            f'<span>{target}</span></div><p class="lineage">{label}</p>{issue}</article>')


def render(report, prior=None):
    if report.get("kind") != "engineering.v1":
        raise ValueError("expected engineering.v1")
    validate(report, prior or report)
    m = report["metrics"]
    mode = "本机 Strata" if report["mode"] == "strata" else "离线模拟"
    cards = []
    for title, key, total in (("整题通过", "passed", "samples"), ("原版通过", "reference_passed", "samples"),
                              ("植入缺陷检出", "detected", "planted"), ("等价修复", "equivalent", "verified")):
        note = ""
        if prior:
            p = prior["metrics"]
            note = f'<small>基线 {p[key]} / {p[total]}</small>'
        cards.append(f'<div class="card">{title}<strong>{m[key]} / {m[total]}</strong>{note}</div>')
    prev = prior["samples"] if prior else [None] * len(report["samples"])
    rows = "".join(breakdown(s, old) for s, old in zip(report["samples"], prev))
    detail = "".join(location(s) for s in report["samples"])
    diff = ""
    if prior:
        old = prior["metrics"]
        diff = (f'<p>对照基线　通过率 {delta(old["pass_rate"],m["pass_rate"],True)} · '
                f'总耗时 {delta(old["elapsed_s"],m["elapsed_s"])} · '
                f'Token {delta(old["total_tokens"],m["total_tokens"])}。逐题灰字为相对变化。</p>')
    section = ("缺陷检出明细" if report.get("public") else "缺陷位置与来源")
    caption = ("" if report.get("public") else "行号对应临时工程的缺陷版。下方路径为片段的项目内来源。")
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>MiaoAgent 工程回归评估</title><style>{STYLE}{EXTRA}</style></head>
<body><main class="sheet"><header><b class="logo">MiaoAgent</b><span>工程回归　/　{mode}</span>
<small>{escape(report['created_at'][:19].replace('T',' '))} UTC</small></header>
<h1>真实源码片段回归评估</h1>
<p>先核对原始实现，再植入已知缺陷。只有预审的结果字节进入隐藏测试和实际编辑。公开测试及独立复核均通过才计为整题通过。</p>
<div class="cards">{''.join(cards)}</div>
{diff}
<div class="scroll"><table><thead><tr><th>题目</th><th>验收</th><th>原版</th><th>检出</th><th>修复</th>
<th>隐藏</th><th>公开</th><th>复核</th><th>回包</th><th>Token</th><th>秒</th></tr></thead>
<tbody>{rows}</tbody></table></div>
<div class="note">累计 <b>{num(m["elapsed_s"],2)} 秒</b>　·　模型回包 {m["model_calls"]} 次　·　
输入 / 输出 Token　{num(m["input_tokens"])} / {num(m["output_tokens"])}　·　已计价金额 {cost(m["cost_micros"])}
<br><small>用量覆盖 {m["metered_calls"]}/{m["model_calls"]}　费用覆盖 {m["priced_calls"]}/{m["model_calls"]}。
缺失值显示 —。耗时含构建、工具启动、测试和清理，离线模式仅模拟模型回复。</small></div>
<h2>{section}</h2>
<p class="muted">{caption}检出表示独立检查在缺陷版观察到预期的失败标记。</p>
{detail}
<footer><span>engineering.v1　·　{escape(report["suite"][:16])}…</span><span>小样本仅代表本套回归场景</span></footer>
</main></body></html>"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--compare", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--public", action="store_true", help="omit internal source paths and diagnostics")
    parser.add_argument("--summary", type=Path, help="also export a path-free JSON summary")
    args = parser.parse_args()
    if args.output.suffix != ".html":
        parser.error("use an .html file")
    if args.summary and (args.summary.suffix != ".json" or args.summary.resolve() in
                         {p.resolve() for p in (args.report, args.compare) if p}):
        parser.error("use a separate .json file for the public summary")
    data = json.loads(args.report.read_text(encoding="utf-8"))
    summary = public_summary(data) if args.public or args.summary else None
    content = render(summary if args.public else data,
                     json.loads(args.compare.read_text(encoding="utf-8")) if args.compare else None)
    if args.summary:
        args.summary.parent.mkdir(parents=True, exist_ok=True)
        args.summary.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(content, encoding="utf-8")
