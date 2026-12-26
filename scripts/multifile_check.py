"""Verify upstream multi-module fixes. All executable bytes come from pinned fixtures."""
import argparse
import asyncio
from contextlib import suppress
from dataclasses import replace
from datetime import datetime, timezone
from html import escape
import json
import os
from pathlib import Path
from time import perf_counter

if __name__ == "__main__":
    for name in ("OPENAI_API_KEY", "MIAO_OPENAI_KEY", "MIAO_OFFLINE_CACHE", "MIAO_GOPLS", "MIAO_RUST_ANALYZER", "MIAO_TSC_JS"):
        with suppress(KeyError):
            del os.environ[name]

import engineering_check as bench
from multifile_cases import (BASE_COUNT, CORPUS, FIX, KNOWN, PARENT, REPO, TOML, NEW_CODEC, OLD_CODEC,
                             FLAT_TESTS, ENCODER, codec, expectation_plugin, fixture)
from quality_check import Mismatch, quality, require
from quality_report import STYLE, num
from repository_check import check_fixture, disposition


KEY = "tomlkit_tables"
CASES = {KEY: fixture, "toml_codec": codec}


def baseline(parent, upstream, codec_case=False):
    """Only failures reproduced on both original archives can be carried into the candidate suite."""
    count_before = 23 if codec_case else BASE_COUNT
    allowed = {n for n in KNOWN if ("test_pathlib" in n) == codec_case}
    skipped = parent["pytest"]["skipped"]
    require(skipped in ((0, 2) if codec_case else (0,)), "unexpected_skips")
    for count, result in ((count_before, parent), (count_before + 1, upstream)):
        tests = result["pytest"]
        require(tests["collected"] == count and tests["skipped"] == skipped
                and tests["errors"] == tests["xfailed"] == tests["xpassed"] == 0, "incomplete_baseline")
        require(tests["failed"] == len(tests["failures"]) and set(tests["failures"]) <= allowed,
                "unexpected_baseline_failure")
        require(result["exit_code"] == int(bool(tests["failed"])) and result["state"] ==
                ("failed" if tests["failed"] else "succeeded"), "baseline_not_completed")
    require(parent["pytest"]["failures"] == upstream["pytest"]["failures"], "baseline_disagreement")
    return parent["pytest"]["failures"]


def complete(counts, proof):
    if proof["known"] is None:
        return False
    before = proof.get("importable", proof["parent"])["pytest"]
    return (counts.get("collected") == before["collected"] and counts.get("skipped") == before["skipped"]
            and counts.get("failed") == counts.get("errors") == counts.get("xpassed") == 0
            and counts.get("xfailed") == len(proof["known"]))


def suite_result(sample, proof):
    counts = sample.get("project_tests", {})
    verified = (complete(counts, proof) and len(sample["candidates"]) == 1
                and sample["candidates"][0]["full_passed"])
    return {"verified": verified, "all_green": verified and not proof["known"] and not counts["skipped"],
            "inherited": proof["known"] if verified else None, "observed": counts}


async def preflight(case, upstream, proof):
    seed = case.seed()
    for path in case.faults:
        tree = seed | {path: case.originals[path]}
        hit = await check_fixture(case, tree, True)
        proof["partial"][path] = hit
        expected = [f.tag for p, f in case.faults.items() if p != path]
        require(hit["state"] == "failed" and hit["triggered"] == expected
                and hit["pytest"]["collected"] == 2 and hit["pytest"]["failed"] == 1, "partial_repair_not_discriminated")
        print("Only", path, "unresolved", *expected, flush=True)
    print("Checking complete parent and upstream suites", flush=True)
    left, right = await asyncio.gather(check_fixture(case, seed, False), check_fixture(case, upstream, False))
    proof.update(parent=left, upstream=right)
    if case.origins[0] == TOML:
        require(left["exit_code"] == 2 and left["pytest"]["encoder_syntax"]
                and left["pytest"]["errors"] == 2, "parent_syntax_not_reproduced")
        # This sole historical change permits pytest collection. No decoder or test changes here.
        left = proof["importable"] = await check_fixture(case, seed | {ENCODER: upstream[ENCODER]}, False)
    proof["known"] = baseline(left, right, case.origins[0] == TOML)
    print("Baseline failures", proof["known"], flush=True)
    # Apply the same test-only shim to the whole disposable tree. It does not alter any upstream file.
    return replace(case, originals=case.originals | expectation_plugin(proof["known"]))


def identity(case, live):
    key = "toml_codec" if case.origins[0] == TOML else KEY
    return bench.identity([(key, case)], live) | {"kind": "multifile.v1"}


async def run(case, upstream, live, explain=False):
    start = perf_counter()
    proof = {"partial": {}, "known": None}
    key = "toml_codec" if case.origins[0] == TOML else KEY
    try:
        prepared = await preflight(case, upstream, proof)
        sample = await bench.one(key, prepared, live, explain)
    except Mismatch as exc:
        sample = {"id": key, "category": "fix", "phase": "preflight", "error": str(exc), "ok": False,
                  "expected_candidates": 1, "candidates": [], "elapsed_s": 0, "usage": quality.meter([])}
    proof["candidate"] = suite_result(sample, proof)
    if sample["ok"] and not proof["candidate"]["verified"]:
        sample.update(ok=False, phase="test", error="candidate_suite_mismatch")
    sample["disposition"] = disposition(sample)
    sample["agent_elapsed_s"] = sample["elapsed_s"]
    sample["elapsed_s"] = round(perf_counter() - start, 4)
    metrics = quality.score([sample])
    metrics.update(verified_partials=len(proof["partial"]) if proof["known"] is not None else 0,
                   suite_green=proof["candidate"]["all_green"], suite_verified=proof["candidate"]["verified"])
    parent, fix, corpus = (OLD_CODEC, NEW_CODEC, FLAT_TESTS) if key == "toml_codec" else (PARENT, FIX, CORPUS)
    sources = {"repo": case.origins[0], "license": "MIT", "parent": vars(parent), "fix": vars(fix), "toml_test": vars(corpus)}
    return identity(case, live) | {"sources": sources, "proof": proof, "samples": [sample], "metrics": metrics,
                                  "created_at": datetime.now(timezone.utc).isoformat()}


def render(report):
    proof, m = report["proof"], report["metrics"]
    sample, = report["samples"]
    mode = "本机 Strata" if report["mode"] == "strata" else "离线固定回复"
    known = proof["known"]
    labels = {"OWNER": "合并子表后的表头", "NESTED": "表数组内的字典列表",
              "ENCODER": "编码器导入", "TRAILING_CR": "末尾单独回车符"}
    src = report["sources"]
    if sample["id"] == "toml_codec":
        title = "toml #431 · 编解码器的两处故障"
        description = "父提交的生成器语法错误阻断测试收集。先仅修复编码器建立可运行基线，独立加载解码器核实末尾回车导致的越界。"
    else:
        title = "TOMLKit #234 · 嵌套表的归属"
        description = "合并已有表时需重新计算表名，构建嵌套表数组时需保留当前表的类型。"
    def hits(value):
        return "、".join(labels[tag] for tag in value.get("triggered", [])) or ("全部通过" if value.get("passed") else "未核对")
    def number(data, key):
        return num(data.get(key))
    rows = [(name, proof.get(key, {}).get("pytest", {})) for name, key in (("父提交", "parent"), ("上游修复", "upstream"))]
    if "importable" in proof:
        rows.insert(1, ("仅修复编码器", proof["importable"]["pytest"]))
    rows.append(("候选提交", proof["candidate"]["observed"]))
    table = "".join(f'<tr><th>{name}</th><td>{number(d,"collected")}</td><td>{number(d,"errors")}</td><td>{number(d,"failed")}</td>'
                    f'<td>{number(d,"xfailed")}</td><td>{number(d,"xpassed")}</td><td>{number(d,"skipped")}</td></tr>' for name,d in rows)
    controls = [("父提交", sample.get("seed", {}))]
    controls.extend(("仅修复 " + p.split("/")[-1], info) for p, info in proof["partial"].items())
    controls.extend([("上游两处修复", sample.get("reference", {})), ("模型候选", sample.get("probe", {}))])
    tests = "".join(f'<tr><th>{escape(name)}</th><td>{hits(info)}</td></tr>' for name,info in controls)
    errors = "<br>".join(map(escape, known or []))
    state = "验收通过" if sample["ok"] else "未通过 · " + escape(sample.get("error", "unknown"))
    suite = ("未确认" if not m["suite_verified"] else "全部通过" if m["suite_green"] else
             "有存量失败，未全绿" if known else "有可选测试跳过")
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>跨文件历史修复</title><style>{STYLE}</style></head><body><main class="sheet">
<header><b class="logo">MiaoAgent</b><span>跨文件历史修复　/　{mode}</span><small>multifile.v1</small></header>
<h1>{title}</h1><p>{description}</p>
<div class="note"><b>{state}</b>　·　候选完整套件　{suite}<br>{errors}</div>
<h2>缺一处修复时，哪些行为仍会出错</h2>
<div class="scroll"><table><thead><tr><th>实现</th><th>独立探针</th></tr></thead><tbody>{tests}</tbody></table></div>
<h2>完整上游测试</h2>
<div class="scroll"><table><thead><tr><th>版本</th><th>收集</th><th>收集错误</th><th>失败</th><th>预期失败</th><th>意外通过</th><th>跳过</th></tr></thead>
<tbody>{table}</tbody></table></div>
<p>候选沿用父提交测试。上游修复另含一项新增回归测试。仅可运行基线和上游修复均能复现的已知兼容问题可以标为严格预期失败。
这些测试仍实际执行。新增失败、意外通过或收集数变化均不能通过验收。</p>
<div class="note">总耗时 {num(m["elapsed_s"], 2)} 秒　·　模型流程 {num(sample["agent_elapsed_s"], 2)} 秒
　·　{num(m["total_tokens"])} Token　·　用量覆盖 {m["metered_calls"]}/{m["model_calls"]}</div>
<footer><span>{escape(src["repo"])} · {src["parent"]["commit"][:12]} → {src["fix"]["commit"][:12]}</span>
<span>toml-test · {src["toml_test"]["commit"][:12]}</span></footer>
</main></body></html>"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strata", action="store_true")
    parser.add_argument("--case", choices=CASES, default=KEY)
    parser.add_argument("--explain", action="store_true")
    parser.add_argument("--compare", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--html", type=Path)
    args = parser.parse_args()
    paths = [p.resolve() for p in (args.output, args.html, args.compare) if p]
    if not __debug__ or not bench.BINARY.is_file():
        parser.error("build tools and use a non-optimized Python interpreter")
    if len(paths) != len(set(paths)) or args.output.suffix != ".json" or args.html and args.html.suffix != ".html":
        parser.error("use distinct reports with .json and .html extensions")
    try:
        case, upstream = CASES[args.case]()
        prior = json.loads(args.compare.read_text(encoding="utf-8")) if args.compare else None
        if args.compare and any(prior.get(key) != value for key, value in identity(case, args.strata).items()):
            parser.error("incompatible benchmark or execution mode")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    report = asyncio.run(run(case, upstream, args.strata, args.explain))
    if prior:
        report["comparison"] = quality.compare(report, prior)
        if prior["proof"]["known"] != report["proof"]["known"]:
            report["comparison"]["violations"].append("baseline_changed")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.html:
        args.html.parent.mkdir(parents=True, exist_ok=True)
        args.html.write_text(render(report), encoding="utf-8")
    print(json.dumps(report["metrics"]))
    if not report["samples"][0]["ok"] or report.get("comparison", {}).get("violations"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
