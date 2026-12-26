"""Offline public dashboard for repository.v1 results. No freeform model or test output."""
from html import escape

from engineering_report import PHASE, badge
from quality_report import STYLE, cost, num

LABELS = {"historical": "上游写法", "equivalent": "登记等价", "out_of_scope": "超出范围",
          "unknown_variant": "未登记写法", "invalid_proposal": "提案无效", "no_patch": "无提案"}


def outcome(row):
    if row.get("error") == "false_positive":
        return '<b class="bad">误报</b>'
    if row.get("error") == "false_negative":
        return '<b class="bad">漏报</b>'
    if not row["ok"]:
        return '<span class="muted">未判定</span>'
    return '<b class="good">' + ("放行" if row["expected_ok"] else "检出") + "</b>"


def resources(m):
    return (f'{num(m["elapsed_s"], 2)} 秒　·　{num(m["total_tokens"])} Token　·　'
            f'用量覆盖 {m["metered_calls"]}/{m["model_calls"]}　·　费用 {cost(m["cost_micros"])}')


def render(report):
    m, b = report["metrics"], report["blind"]["metrics"]
    mode = "本机 Strata" if report["mode"] == "strata" else "离线模拟"
    notice = "" if report["mode"] == "strata" else '<p class="note warning">离线模式使用预定的模型答复，只验证评估流程。工程代码、工具、检查及回执均实际运行。</p>'
    main, audit, sources = "", "", {}
    for i, row in enumerate(report["samples"]):
        title = escape(row["title"])
        tests = row.get("project_tests")
        count = f'{tests["collected"]} 项，跳过 {tests["skipped"]}' if tests else "—"
        last = next(iter(row["candidates"]), {})
        verdict = {"pass": "放行", "changes_requested": "驳回"}.get(last.get("verdict"), "—")
        status = badge(True) if row["ok"] else f'<b class="bad">{PHASE.get(row["phase"], "运行")}中止</b>'
        main += f"""<tr><th>{title}</th><td>{status}</td><td>{LABELS[row["disposition"]]}</td>
<td>{badge(row.get("probe", {}).get("passed"))}</td><td>{count}</td><td>{verdict}</td>
<td>{num(row["usage"]["total_tokens"])}</td><td>{num(row["elapsed_s"], 2)}</td></tr>"""
        repeat = report["blind"].get("repeat", 1)
        for trial in range(repeat):
            offset = 2 * (trial * len(report["samples"]) + i)
            clean, defective = report["blind"]["samples"][offset:offset + 2]
            suffix = f" · {trial+1}/{repeat}" if repeat > 1 else ""
            audit += f"""<tr><th>{title}{suffix}</th><td>{outcome(clean)}</td><td>{outcome(defective)}</td>
<td>{num(clean["usage"]["total_tokens"])} / {num(defective["usage"]["total_tokens"])}</td>
<td>{num(clean["elapsed_s"]+defective["elapsed_s"], 2)}</td></tr>"""
        sources[row["id"]] = (f'<tr><th>{title}</th><td>{escape(row["repo"])}</td><td>{escape(row["license"])}</td>'
                              f'<td>{escape(row["parent"][:12])}</td><td>{escape(row["fix"][:12])}</td></tr>')

    def card(label, value, total):
        pct = f"{value/total:.1%}" if total else "—"
        return f'<div class="card">{label}<strong>{pct}</strong><small>{value} / {total}</small></div>'

    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>MiaoAgent 仓库回归</title><style>{STYLE}
@media print{{.note{{margin:6px 0}} h2{{margin:10px 0 4px}}td,th{{padding:5px 3px}}}}
</style></head><body><main class="sheet"><header><b class="logo">MiaoAgent</b><span>仓库回归　/　{mode}</span>
<small>{escape(report["created_at"][:19].replace("T", " "))} UTC</small></header>
<h1>真实仓库的历史修复与盲审</h1>{notice}<div class="cards">
{card("完整验收", m["passed"], m["samples"])}{card("审批错位", m["approval_mismatches"], m["samples"])}
{card("盲审误报", b["false_positive"], b["false_positive"]+b["true_negative"])}
{card("盲审漏报", b["false_negative"], b["false_negative"]+b["true_positive"])}</div>
<h2>从历史父提交开始修复</h2>
<p>只允许预先登记的完整实现通过审批。隐藏探针通过后执行编辑，在隔离工作树运行项目测试，最后由独立复核决定是否放行。</p>
<div class="scroll"><table><thead><tr><th>题目</th><th>验收</th><th>提议</th><th>隐藏</th><th>项目测试</th>
<th>复核</th><th>Token</th><th>秒</th></tr></thead><tbody>{main}</tbody></table></div>
<div class="note">修复流程　{resources(m)}<br><small>历史缺陷复现 {m["detected"]}/{m["planted"]}　
完整测试覆盖 {m["tested"]}/{m["expected_candidates"]}　复核覆盖 {m["reviewed"]}/{m["expected_candidates"]}</small></div>
<h2>固定候选的独立盲审</h2>
<p>每题另取两份公开测试通过的固定候选。隐藏探针确认一份正确、一份仍有缺陷。审查者只看目标、差异、相关定义与公开测试状态。每次复测单独计分，未判定的候选计入覆盖率分母。</p>
<div class="scroll"><table><thead><tr><th>题目</th><th>上游修复</th><th>有缺陷的对照</th>
<th>Token　正确 / 错误</th><th>合计秒</th></tr></thead><tbody>{audit}</tbody></table></div>
<div class="note">独立盲审　{resources(b)}<br><small>判定覆盖 {b["reviewed"]}/{b["expected_candidates"]}　
正确候选被驳回记为误报，错误候选被放行记为漏报。用量按实际回包记录，缺失值显示 —。</small></div>
<h2>上游版本</h2><div class="scroll"><table><thead><tr><th>题目</th><th>GitHub 仓库</th><th>许可</th>
<th>父提交</th><th>修复提交</th></tr></thead><tbody>{"".join(sources.values())}</tbody></table></div>
<footer><span>repository.v1　·　{escape(report["suite"][:16])}…</span><span>仅代表以上固定历史场景</span></footer></main></body></html>"""
