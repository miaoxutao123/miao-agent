"""Combine discovery.v1 runs, including unsuccessful attempts. Standard library only."""
import argparse
from collections import defaultdict
from dataclasses import asdict
from hashlib import sha256
from html import escape
import json
from pathlib import Path

from discovery_cases import CASES, fixture
from engineering_cases import INSTRUCTIONS
from quality_report import STYLE, num

PROMPTS = {"blind": "仅症状", "guided": "含定位"}
VERDICTS = {"pass": "通过", "changes_requested": "返工", None: "—"}
PATCHES = {"historical": "上游解", "equivalent": "已登记等价解", "unknown_variant": "未登记写法",
           "out_of_scope": "范围外", "invalid_proposal": "提案无效", "no_patch": "无补丁"}


def validate(report):
    if (report["schema"] != "miao.quality.v1" or report["kind"] != "discovery.v1"
            or report["mode"] not in ("strata", "offline")):
        raise ValueError("需要 discovery.v1 报告")
    rows = report["samples"]
    actual = [[s["id"], s["prompt_mode"], s["iteration"]] for s in rows]
    # The earliest completed reports recorded the full schedule in the rows themselves.
    schedule = report.get("schedule", actual)
    if (not rows or len(schedule) != report["expected"] or actual != schedule[:len(rows)]
            or report["finished"] != (len(rows) == len(schedule))):
        raise ValueError("题目顺序或轮数不一致")
    items = []
    for key, mode, cycle in schedule:
        if key not in CASES or mode not in PROMPTS or type(cycle) is not int or cycle < 1:
            raise ValueError("未知题目、提示模式或轮次")
        case = fixture(key, mode == "guided")
        items.append((f"{key}/{mode}/{cycle}", asdict(case)))
    fingerprint = sha256(json.dumps([INSTRUCTIONS, items], sort_keys=True).encode()).hexdigest()
    if fingerprint != report["suite"]:
        raise ValueError("当前题库与报告指纹不匹配")


def count(rows, key):
    return f"{sum(bool(s[key]) for s in rows)} / {len(rows)}" if rows else "—"


def flag(value):
    return "是" if value else "否"


def details(index, row):
    label = f"{index} · {row['iteration']}"
    candidate = next(iter(row["candidates"]), {})
    review = VERDICTS.get(candidate.get("verdict"), "无结论")
    tests = row.get("project_tests", {})
    public = "—"
    if candidate.get("checks"):
        public = "通过" if candidate["full_passed"] else "失败"
        if "passed_packages" in tests:
            public += f" · {num(tests['passed_packages'])} 包"
        elif "collected" in tests:
            public += f" · {num(tests['collected'] - tests['skipped'])} 项"
    hidden = flag(row["probe"]["passed"]) if "probe" in row else "—"
    result = "通过" if row["ok"] else "未通过"
    status = "good" if row["ok"] else "bad"
    usage = row["usage"]
    info = ""
    if not row["ok"]:
        detail = escape(row["phase"]) + " / " + escape(row.get("error", "unknown"))
        info = f'<tr><td colspan="12" class="failure">{detail}</td></tr>'
    return f"""<tr><th>{label}</th><td>{row['id']}</td><td>{PROMPTS[row['prompt_mode']]}</td>
<td>{flag(row['target_read'])}</td><td>{flag(row['target_proposed'])}</td><td>{PATCHES[row['disposition']]}</td>
<td>{hidden}</td><td>{public}</td><td>{review}</td><td class="{status}">{result}</td>
<td>{num(usage['total_tokens'])}</td><td>{num(row['elapsed_s'], 1)}</td></tr>{info}"""


def render(report, *others):
    reports = [report, *others]
    for data in reports:
        validate(data)
        if data["mode"] != report["mode"]:
            raise ValueError("离线与实机报告必须分开展示")
    samples = [(i, row) for i, data in enumerate(reports, 1) for row in data["samples"]]
    grouped = defaultdict(list)
    pairs = defaultdict(dict)
    for index, row in samples:
        key, mode = row["id"], row["prompt_mode"]
        grouped[key, mode].append(row)
        grouped["total", mode].append(row)
        pairs[index, key, row["iteration"]][mode] = row["ok"]
    paired = [p for p in pairs.values() if len(p) == 2]
    helped = sum(p["guided"] and not p["blind"] for p in paired)
    regressed = sum(p["blind"] and not p["guided"] for p in paired)
    rows, origins = [], []
    for key in dict.fromkeys(s["id"] for _, s in samples):
        case = fixture(key)
        path, = case.faults
        line = case.seed()[path].split(case.faults[path].broken)[0].count("\n") + 1
        repo, parent, fix = case.origins
        name = "Go" if case.profile == "go" else "Python"
        cells = "".join(f"<td>{count(grouped[key, mode], field)}</td>"
                        for mode in PROMPTS for field in ("target_read", "target_proposed", "ok"))
        rows.append(f'<tr><th>{case.title}<br><small>{name} · {key}</small></th>{cells}</tr>')
        origins.append(f"<p>{repo}　{parent[:10]} → {fix[:10]}　·　{path} 的第 {line} 行</p>")
    body = "".join(details(i, s) for i, s in samples)
    mode = "本机 Strata" if report["mode"] == "strata" else "离线固定回复"
    calls = sum(s["usage"]["model_calls"] for _, s in samples)
    metered = sum(s["usage"]["metered_calls"] for _, s in samples)
    incomplete = sum(not d["finished"] for d in reports)
    elapsed = sum(s["elapsed_s"] for _, s in samples)
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>跨语言仓库定位与修复</title><style>{STYLE}
.failure{{text-align:left;color:var(--bad);font-family:Consolas,monospace}}
@media print{{@page{{size:landscape}}.scroll{{overflow:visible}}tr{{break-inside:avoid}}}}
</style></head><body><main class="sheet">
<header><b class="logo">MiaoAgent</b><span>真实仓库修复　/　{mode}</span><small>discovery.v1</small></header>
<h1>只给症状，能找到并修好缺陷吗</h1>
<p>两种提示使用相同的上游父提交、独立探针和审批条件。含定位版额外提供出错文件和函数。
候选必须先通过字节核对和隐藏断言，再经完整项目测试与独立复核。</p>
<div class="cards">
<div class="card">仅症状通过<strong>{count(grouped['total','blind'], 'ok')}</strong></div>
<div class="card">含定位通过<strong>{count(grouped['total','guided'], 'ok')}</strong></div>
<div class="card">同轮对照组<strong>{len(paired)}</strong></div>
<div class="card">总耗时（秒）<strong>{num(elapsed,1)}</strong></div></div>
<div class="scroll"><table><thead><tr><th>历史缺陷</th><th colspan="3">仅症状</th><th colspan="3">含定位</th></tr>
<tr><th>项目与题目</th><th>读目标</th><th>提议改目标</th><th>通过</th><th>读目标</th><th>提议改目标</th><th>通过</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></div>
<div class="note">同一报告的同题同轮才配对。其中 {helped} 组只有含定位版通过，{regressed} 组只有仅症状版通过。
分母为实际留档轮次，含失败。共 {len(reports)} 份输入，其中 {incomplete} 份尚未跑完。</div>
<h2>逐轮验收</h2>
<div class="scroll"><table><thead><tr><th>报告 · 轮</th><th>题目</th><th>提示</th><th>已读</th><th>提议</th><th>补丁</th>
<th>隐藏通过</th><th>公开测试</th><th>复核</th><th>结果</th><th>Token</th><th>秒</th></tr></thead><tbody>{body}</tbody></table></div>
<p>读取目标文件、提议修改该文件都不保证选对表达式。范围外和未登记的实现均未执行。
破折号表示无证据或未计量。离线模式只验证评估程序和工具链。</p>
<h2>真实修复位置</h2>{''.join(origins)}
<footer><span>输入顺序即报告编号　·　已记录 {len(samples)} 次尝试</span><span>用量覆盖 {metered} / {calls}</span></footer>
</main></body></html>"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    paths = [p.resolve() for p in args.reports]
    if args.output.suffix != ".html" or args.output.resolve() in paths or len(paths) != len(set(paths)):
        parser.error("use distinct input paths and a separate .html output")
    try:
        page = render(*(json.loads(p.read_text(encoding="utf-8")) for p in paths))
    except (KeyError, TypeError, ValueError, OSError) as exc:
        parser.error(str(exc))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(page, encoding="utf-8")


if __name__ == "__main__":
    main()
