"""Render two matching MiaoAgent quality JSON reports as one self-contained printable HTML file."""
import argparse
from datetime import datetime, timezone
from html import escape
import json
from pathlib import Path


TITLES = {"cross_file": "跨文件修复", "operator": "重叠匹配", "semantic": "金额边界返工",
          "lsp": "返回类型返工", "clean": "等价改写", "negative": "缺陷拦截",
          "discovery_total": "定位运费错误", "discovery_keyword": "定位参数错配"}

STYLE = """
*{box-sizing:border-box}
:root{--ink:#172e38;--muted:#536770;--edge:#dce4e6;--teal:#006e63;--wash:#e7f5f1;--bad:#ac3526}
body{margin:0;padding:28px 16px;background:#eaf0f2;color:var(--ink);
 font:14px/1.5 "Segoe UI","Microsoft YaHei","PingFang SC",sans-serif;font-variant-numeric:tabular-nums}
.sheet{margin:0 auto 26px;max-width:1120px;padding:38px 46px;background:white;
 box-shadow:0 6px 24px #172e380f;border-radius:14px}
header,footer,.row{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
header{border-bottom:1px solid var(--edge);padding-bottom:14px}
.logo{font-size:16px;letter-spacing:.2px}.logo:before{content:"";display:inline-block;margin-right:9px;
 width:11px;height:11px;transform:rotate(45deg);background:var(--teal);border-radius:3px}
small,footer,.muted{color:var(--muted)}small,footer{font-size:12px}
h1{font-size:30px;line-height:1.3;letter-spacing:-.7px;margin:26px 0 8px}
h2{font-size:18px;margin:24px 0 8px}p{margin:8px 0}
.cards{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:22px 0 16px}
.card{background:#f3f6f7;border:1px solid var(--edge);border-radius:10px;padding:14px 16px}
.card:first-child{background:var(--wash);border-color:#b9ded3}
.card strong{display:block;font-size:26px;letter-spacing:-.6px;line-height:1.55}
.good{color:var(--teal)}.bad{color:var(--bad)}
.split{display:grid;grid-template-columns:1.07fr 1fr;gap:32px}
table{width:100%;border-collapse:collapse;font-size:13px;white-space:nowrap}
th,td{text-align:right;padding:8px 6px;border-bottom:1px solid var(--edge)}
thead th{color:var(--muted);font-size:12px;font-weight:500}
th:first-child,td:first-child{text-align:left;padding-left:0}
td:last-child,th:last-child{padding-right:0}
tbody th{font-weight:500}
.scroll{overflow-x:auto}
.note{background:#f5f8f8;border-left:3px solid var(--teal);padding:10px 14px;margin:18px 0}
.warning{border-left-color:var(--bad);background:#fff3ed}
footer{border-top:1px solid var(--edge);padding-top:12px;margin-top:22px}
.detail td,.detail th{padding:8px 5px}
.detail tbody tr:first-child td{border-bottom:0;color:var(--muted);padding-bottom:5px}
.detail tbody tr:nth-child(2) td{padding-top:5px;font-weight:600}
.detail tbody th{vertical-align:middle;font-weight:600}
.detail tbody th small{display:block;font-weight:400;margin-top:2px;font-family:Consolas,monospace}
.detail td:nth-last-child(5){min-width:74px}
.detail tbody tr:nth-child(2) td:first-child{text-align:right}
.line{margin:2px 0 0 auto;height:3px;background:#e4e9eb;overflow:hidden;border-radius:2px}
.line i{background:var(--teal);display:block;height:100%}
tr:first-child .line i{background:#9daeb5}
.detail .error td{white-space:normal;text-align:left;color:var(--bad)}
@media screen and (max-width:900px){
 .sheet{padding:20px}.split{grid-template-columns:1fr;gap:0}.cards{grid-template-columns:repeat(2,1fr)}
 .card strong{font-size:21px}h1{font-size:24px}
}
@page{size:A4 portrait;margin:13mm 12mm}
@media print{
 body{margin:0;padding:0;background:white;font-size:12px;print-color-adjust:exact;-webkit-print-color-adjust:exact}
 .sheet{box-shadow:none;border-radius:0;padding:0;margin:0}.sheet+.sheet{break-before:page}
 .split{gap:17px}h1{font-size:24px;margin:16px 0 6px}h2{font-size:14px;margin:16px 0 5px}
 .logo{font-size:13px}.cards{gap:7px;margin:14px 0}.card{padding:8px}.card strong{font-size:20px}
 table{font-size:11px}small,footer,thead th{font-size:10px}
 th,td,.detail th,.detail td{padding:8px 3px}.detail{font-size:10px}.detail td:nth-last-child(5){min-width:49px}
 .detail tbody th small{font-size:8px}.scroll{overflow:visible}.note{font-size:11px;margin:14px 0}
 header,footer{padding:8px 0}footer{margin-top:14px}tbody,.note,footer{break-inside:avoid}
}
"""


def validate(a, b):
    if a["schema"] != "miao.quality.v1" or any(a[k] != b[k] for k in ("schema", "mode", "suite")):
        raise ValueError("报告版本、执行模式或样本指纹不一致")
    def keys(report):
        rows = report["samples"]
        if not rows or len(rows) != report["metrics"]["samples"]:
            raise ValueError("样本数与汇总不一致或内容为空")
        return [(s["id"], s["category"], s["expected_candidates"]) for s in rows]
    if keys(a) != keys(b):
        raise ValueError("题目、顺序或计划版本数不一致")


def num(value, decimals=0):
    return "—" if value is None else f"{value:,.{decimals}f}"


def cost(value):
    return "未计价" if value is None else f"{value / 1_000_000:,.6f}"


def delta(old, new, rate=False):
    if old is None or new is None:
        return "—"
    if rate:
        return f"{100*(new-old):+.1f} pp" if old != new else "持平"
    if not old:
        return "持平" if not new else "—"
    return f"{100*(new-old)/old:+.1f}%" if old != new else "持平"


def table(title, rows):
    body = "".join(f"<tr><th>{name}</th><td>{old}</td><td>{new}</td><td>{diff}</td></tr>"
                   for name, old, new, diff in rows)
    return (f'<div class="scroll"><h2>{title}</h2><table><thead><tr><th>指标</th><th>基线</th>'
            f'<th>复测</th><th>变化</th></tr></thead><tbody>{body}</tbody></table></div>')


def measures(old, new):
    rows = []
    for label, count, total in (
        ("首修通过", "first_passed", "fixes"), ("自行定位", "discovery_passed", "discovery_cases"),
        ("返工成功", "rework_passed", "reworks"), ("独立核对", "verified", "expected_candidates"),
        ("全量测试通过", "full_passed", "expected_candidates"), ("复核覆盖", "reviewed", "expected_candidates"),
        ("漏报", "false_negative", "true_positive"), ("误报", "false_positive", "true_negative"),
    ):
        values, rates = [], []
        for m in (old, new):
            n, d = m[count], m[total]
            if total.startswith("true_"):
                d += n
            values.append(f"{n}/{d}" if d else "—")
            rates.append(n / d if d else None)
        rows.append((label, *values, delta(*rates, rate=True)))
    resources = []
    for label, key, fmt in (
        ("总耗时（秒）", "elapsed_s", lambda n: num(n, 2)),
        ("每题均值（秒）", "avg_elapsed_s", lambda n: num(n, 2)),
        ("模型回包", "model_calls", num), ("输入 Token", "input_tokens", num),
        ("输出 Token", "output_tokens", num), ("总 Token", "total_tokens", num),
        ("已计价金额", "cost_micros", cost), ("审批不匹配", "approval_mismatches", num),
    ):
        resources.append((label, fmt(old[key]), fmt(new[key]), delta(old[key], new[key])))
    return '<div class="split">' + table("验收结果 · 分子与分母", rows) + table("耗时与用量", resources) + "</div>"


def stage(sample):
    checks = []
    for item in sample["candidates"]:
        truth = "正确" if item["oracle_ok"] else "缺陷"
        label = {"pass": "放行", "changes_requested": "驳回"}.get(item["verdict"], "待审")
        text = f"{truth}·{label}"
        if item["verdict"] and (item["verdict"] == "pass") != item["oracle_ok"]:
            text = f'<b class="bad">{text}</b>'
        checks.append(text)
    return " → ".join(checks) or "无候选"


def issue(sample):
    for item in sample["candidates"]:
        if item["verdict"] and (item["verdict"] == "pass") != item["oracle_ok"]:
            reason = "独立检查通过，复核误报" if item["oracle_ok"] else "独立检查未通过，复核漏报"
            if findings := item.get("findings"):
                first = findings[0]
                reason += f'（{escape(first["path"])} 第 {int(first["line"])} 行）'
            return reason
    if sample.get("approval_mismatch"):
        return "审批内容与预设不匹配，已停止"
    return escape({"missing_location": "复核未指出预期位置", "missing_test": "缺少测试审批",
                   "missing_edit": "缺少编辑审批", "missing_lsp_evidence": "缺少语言服务检查记录",
                   "missing_or_failed_test": "缺少测试结果或检查未通过",
                   "unfinished_run": "运行未正常结束"}.get(sample.get("error"), sample.get("error", "未通过")))


def details(base, current):
    peak = max(s["elapsed_s"] for s in base + current) or 1
    body = []
    for i, pair in enumerate(zip(base, current), 1):
        key = pair[0]["id"]
        body.append(f'<tbody><tr><th rowspan="2">{i:02}　{escape(TITLES.get(key, key))}<small>{escape(key)}</small></th>')
        for idx, s in enumerate(pair):
            u = s["usage"]
            if idx:
                body.append("<tr>")
            result = '<b class="good">通过</b>' if s["ok"] else '<b class="bad">失败</b>'
            label = "复测" if idx else "基线"
            line = f'<div class="line"><i style="width:{100*s["elapsed_s"]/peak:.2f}%"></i></div>'
            tested = sum(c["full_passed"] for c in s["candidates"])
            body.append(f'<td>{label}</td><td>{result}</td><td>{stage(s)}</td>'
                        f'<td>{tested}/{s["expected_candidates"]}</td><td>{num(s["elapsed_s"], 2)}{line}</td>'
                        f'<td>{num(u["model_calls"])}</td><td>{num(u["total_tokens"])}</td>'
                        f'<td>{num(u["input_tokens"])} / {num(u["output_tokens"])}</td><td>{cost(u["cost_micros"])}</td></tr>')
        errors = [f'{label}　{issue(s)}' for s, label in zip(pair, ("基线", "复测")) if not s["ok"]]
        if errors:
            body.append('<tr class="error"><td colspan="10">' + "　".join(errors) + "</td></tr>")
        body.append("</tbody>")
    return ('<div class="scroll"><table class="detail"><thead><tr><th>题目</th><th>轮次</th><th>验收</th>'
            '<th>独立真值 · 复核</th><th>全量</th><th>耗时（秒）</th><th>回包</th><th>总 Token</th>'
            '<th>输入 / 输出</th><th>金额</th></tr></thead>' + "".join(body) + "</table></div>")


def render(base, current):
    validate(base, current)
    a, b = base["metrics"], current["metrics"]
    mode = "Strata 实机" if current["mode"] == "strata" else "离线模拟"
    def meta(report):
        stamp = datetime.fromisoformat(report["created_at"]).astimezone(timezone.utc)
        models = "、".join(sorted({m for s in report["samples"] for m in s.get("models", [])}))
        return f"{stamp:%Y-%m-%d %H:%M:%S} UTC · {escape(models or '无模型记录')}"
    def top(n):
        return (f'<header><b class="logo">MiaoAgent</b><span>{mode}　/　编码质量评估</span>'
                f'<small>0{n}　/　02</small></header>')
    def card(label, key, fmt):
        return (f'<div class="card"><span>{label}</span><strong>{fmt(b)}</strong>'
                f'<small>基线 {fmt(a)}　{delta(a[key], b[key], key.endswith("_rate"))}</small></div>')
    cards = (card("整题通过", "pass_rate", lambda m: f'{m["passed"]} / {m["samples"]}')
             + card("首修通过率", "first_pass_rate", lambda m: "—" if m["first_pass_rate"] is None
                    else f'{m["first_pass_rate"]:.1%}')
             + card("总耗时（秒）", "elapsed_s", lambda m: num(m["elapsed_s"], 2))
             + card("总 Token", "total_tokens", lambda m: num(m["total_tokens"])))
    footer = (f'<footer><span>miao.quality.v1　·　样本指纹 {escape(current["suite"][:16])}…</span>'
              f'<span>基线与复测使用相同题目和顺序</span></footer>')
    coverage = "　→　".join(f'{m["metered_calls"]}/{m["model_calls"]}' for m in (a, b))
    pricing = "　→　".join(f'{m["priced_calls"]}/{m["model_calls"]}' for m in (a, b))
    regressions = [f'{escape(TITLES.get(y["id"], y["id"]))}　{issue(y)}'
                   for x, y in zip(base["samples"], current["samples"]) if x["ok"] and not y["ok"]]
    alert = ('<div class="note warning"><b class="bad">新增失败</b>　' +
             '<br>'.join(regressions) + '</div>') if regressions else ''
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>MiaoAgent · {mode} · 编码质量对照</title><style>{STYLE}</style></head><body>
<main class="sheet">{top(1)}
<h1>编码质量对照</h1>
<div class="row muted"><span>基线　{meta(base)}</span><span>复测　{meta(current)}</span></div>
<div class="cards">{cards}</div>
{alert}
<p>复测共核对 <b>{b['verified']}</b> 个候选版本，记录 <b>{b['false_negative']}</b> 次漏报、<b>{b['false_positive']}</b> 次误报。
整题验收要求行为检查、测试与复核结果均符合题设。负例需要正确驳回才能通过。</p>
{measures(a,b)}
<div class="note"><b>计量覆盖</b>　Token {coverage}　　费用 {pricing}<br>
<small>以上为有记录的回包数 / 全部回包数。费用按项目币种计，缺少单价时显示未计价。用量仅累计有回执的部分。</small></div>
<p class="muted">漏报以实际有缺陷的已审版本为分母，误报以实际正确的已审版本为分母。首修仅统计修复题，返工仅统计预置缺陷题。自行定位是修复题的子集。</p>
<small>变化按复测相对基线计算，比率差使用百分点（pp）。缺少对照数据或分母为零时显示 —。小样本结果仅适用于本套验收。</small>
{footer}</main>
<section class="sheet">{top(2)}<h1>逐题对照</h1>
<p class="muted">每题上行为基线，下行为复测。横条按两轮单题最长耗时等比例显示，含环境准备、检查及清理。</p>
{details(base["samples"],current["samples"])}
<div class="note"><b>如何读表</b>　“缺陷·驳回 → 正确·放行”表示初版被拦截，返工后通过复核。全量列为通过完整测试的版本数 / 计划候选版本数。定向测试不单独计入。</div>
<small>只会批准与预设结果字节完全一致的补丁。审批不匹配会终止该题，缺少独立真值或复核结论的版本不计入误报与漏报。</small>
{footer}</section></body></html>"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("current", type=Path)
    parser.add_argument("--output", "-o", type=Path, required=True)
    args = parser.parse_args()
    if args.output.suffix.lower() != ".html" or args.output.resolve() in (args.baseline.resolve(), args.current.resolve()):
        parser.error("请将输出保存为独立的 .html 文件")
    try:
        html = render(*(json.loads(path.read_text(encoding="utf-8")) for path in (args.baseline, args.current)))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(html, encoding="utf-8")
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.error(str(exc))
    print("Report", args.output)


if __name__ == "__main__":
    main()
