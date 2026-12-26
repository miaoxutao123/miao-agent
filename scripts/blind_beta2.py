"""Blind Beta 2. Offline controls by default. No candidate program is executed."""
import argparse
import ast
import asyncio
from dataclasses import dataclass
from hashlib import sha256
from itertools import product
import json
import operator
from pathlib import Path
import sys

from corpus19 import MANIFEST_HASH, snapshots

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agentflow"))
from miao.patch_equivalence import digest, tree_digest
from miao import source_patch


@dataclass(frozen=True)
class Issue:
    repo: str
    path: str
    line: int
    task: str
    original: str
    broken: str
    alternative: str
    wrong: str
    names: tuple
    inputs: tuple
    expected: object


# Expected values are independent of both the upstream expression and any model draft.
ISSUES = (
    Issue("h11", "h11/_events.py", 118,
          "构造 HTTP 请求时，只带一个 Host 头也被当成重复。请保留缺少必填头的既有检查，只有多个 Host 才报重复。",
          "host_count > 1", "host_count > 0", "host_count >= 2", "host_count == 2",
          ("host_count",), (range(65),), lambda n: n not in {0, 1}),
    Issue("mdurl", "mdurl/_decode.py", 48,
          "百分号编码的 URL 在解码时把高位为一的首个字节送进了 ASCII 缓存。只有七位 ASCII 可以走单字节快速路径。",
          "b1 < 0x80", "b1 <= 0x80", "b1 <= 127", "b1 < 127",
          ("b1",), (range(256),), lambda n: bytes([n]).isascii()),
    Issue("mdit_py_plugins", "mdit_py_plugins/colon_fence.py", 60,
          "Markdown 的冒号围栏不再识别恰好三个连续冒号的开头。最短开围栏为三个冒号，较长围栏也应继续可用。",
          "length < 3", "length < 4", "length <= 2", "length < 2",
          ("length",), (range(129),), lambda n: not (":" * n).startswith(":::")),
    Issue("pyyaml", "yaml/emitter.py", 541,
          "输出带版本声明的 YAML 时，受支持的 1.x 会抛出版本不支持错误。应允许所有 1.x，拒绝其他主版本。",
          "major != 1", "major == 1", "not (major == 1)", "major > 1",
          ("major",), (range(256),), lambda n: n not in {1}),
    Issue("starlette", "starlette/responses.py", 488,
          "文件响应拆分了首尾相接的字节范围。右端点采用半开区间语义，重叠和相邻的范围都应合并，真正留有空隙的应保持分开。",
          "start <= last_end", "start < last_end", "last_end >= start", "start == last_end",
          ("start", "last_end"), (range(65), range(1, 66)), lambda a, b: not range(b, a)),
    Issue("colorama", "colorama/winterm.py", 126,
          "在 Windows 终端清空屏幕时，矩形缓冲区内的字符单元总数算错了。请按完整缓冲区的行列数计算，保持各种清屏模式。",
          "csbi.dwSize.X * csbi.dwSize.Y", "csbi.dwSize.X + csbi.dwSize.Y",
          "csbi.dwSize.Y * csbi.dwSize.X", "csbi.dwSize.X * csbi.dwSize.X",
          ("csbi.dwSize.X", "csbi.dwSize.Y"), (range(1, 133), range(1, 51)),
          lambda w, h: sum(w for _ in range(h))),
    Issue("click", "click/formatting.py", 170,
          "命令帮助的用法行在增加缩进后反而变宽了。排版时应从总行宽扣除当前缩进，保留原来的换行策略。",
          "self.width - self.current_indent", "self.width + self.current_indent",
          "self.width + (-self.current_indent)", "self.width - self.current_indent - 1",
          ("self.width", "self.current_indent"), (range(16, 133), range(16)),
          lambda width, indent: len(range(indent, width))),
    Issue("httpx", "httpx/_models.py", 820,
          "根据 HTTP 响应状态抛出错误时，重定向、客户端错误和服务端错误的分类名称不对。应按三位状态码的百位数字选择分类。",
          "self.status_code // 100", "self.status_code // 10", "self.status_code // 10 // 10",
          "self.status_code // 101", ("self.status_code",), (range(100, 600),), lambda n: int(str(n)[0])),
)


def stamp(value):
    return digest(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def domain(issue):
    return [(values, issue.expected(*values)) for values in product(*issue.inputs)]


def freeze():
    pending = {x.repo: x for x in ISSUES}
    fixtures = {}
    for meta, sources, _ in snapshots():
        name = meta["name"]
        if name not in pending:
            continue
        issue = pending.pop(name)
        files = {k: "\n".join(v) + "\n" for k, v in sources.items() if source_patch.implementation(k)}
        original = files[issue.path]
        lines = original.splitlines(keepends=True)
        line = lines[issue.line - 1]
        if line.count(issue.original) != 1:
            raise ValueError("snapshot drift")
        lines[issue.line - 1] = line.replace(issue.original, issue.broken)
        files[issue.path] = "".join(lines)
        record = dict(id=name, repo=meta["repo"], version=meta["version"], files=len(files),
                      sources_sha256=tree_digest(files), task_sha256=digest(issue.task),
                      recorded_sha256=digest(original), oracle_sha256=stamp(domain(issue)),
                      controls_sha256=stamp([issue.alternative, issue.wrong]), line=issue.line, path=issue.path)
        fixtures[name] = issue, files, record
    if pending or len(fixtures) != len(ISSUES):
        raise ValueError("missing or duplicate fixture")
    manifest = stamp([MANIFEST_HASH, [fixtures[i.repo][2] for i in ISSUES]])
    return fixtures, manifest


MANIFEST = "4e35c68c97995f6c33adffe34c4ba4025bd525b22e3c35828e8d0e770eeed858"
FEEDBACK = "上次提案未通过检查。请核对出错的行为、分支边界与计算含义，重新定位最小改动，保留周围代码。"
OPS = {ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
       ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Add: operator.add, ast.Sub: operator.sub,
       ast.Mult: operator.mul, ast.FloorDiv: operator.floordiv, ast.Not: operator.not_, ast.USub: operator.neg}


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def interpreter(text, names):
    """Build small integer functions. Dotted names are table keys, never attribute reads."""
    check(0 < len(text) <= 128 and text.isascii() and not any(c in text for c in "#\r\n\\"),
          "unsupported expression")
    node = ast.parse(text.strip(), mode="eval").body
    check(sum(1 for _ in ast.walk(node)) <= 32, "expression too large")

    def lower(n):
        if isinstance(n, (ast.Name, ast.Attribute)):
            key = ast.unparse(n)
            check(key in names, "unbound name")
            return operator.itemgetter(names.index(key))
        if isinstance(n, ast.Constant) and type(n.value) is int and abs(n.value) <= 65536:
            return lambda _: n.value
        if isinstance(n, ast.UnaryOp) and type(n.op) in OPS:
            inner, op = lower(n.operand), OPS[type(n.op)]
            return lambda row: op(inner(row))
        if isinstance(n, ast.Compare) and len(n.ops) == 1:
            op, left, right = type(n.ops[0]), n.left, n.comparators[0]
        elif isinstance(n, ast.BinOp):
            op, left, right = type(n.op), n.left, n.right
        else:
            raise ValueError("unsupported operation")
        check(op in OPS, "unsupported operator")
        a, b = lower(left), lower(right)
        return lambda row: OPS[op](a(row), b(row))

    return lower(node)


def replacement(issue, files, expression):
    line = files[issue.path].splitlines(keepends=True)[issue.line - 1]
    return [dict(path=issue.path, line=issue.line, old=line, new=line.replace(issue.broken, expression))]


def score(fixture, edits):
    issue, files, meta = fixture
    if not isinstance(edits, list) or len(edits) != 1:
        return dict(ok=False, reason="edit_count")
    edit = edits[0]
    if edit["path"] != issue.path:
        return dict(ok=False, reason="wrong_file")
    old, new = edit["old"], edit["new"]
    src = files[issue.path]
    if not old or old == new or src.count(old) != 1 or src.count("\n", 0, src.index(old)) + 1 != edit["line"]:
        return dict(ok=False, reason="stale_edit")
    image = src.replace(old, new, 1)
    start = sum(map(len, src.splitlines(keepends=True)[:issue.line - 1]))
    offset = src.index(issue.broken, start)
    suffix = src[offset + len(issue.broken):]
    info = dict(image_sha256=digest(image))
    if not image.startswith(src[:offset]) or not image.endswith(suffix):
        return info | dict(ok=False, reason="outside_expression")
    expr = image[offset:-len(suffix)]
    try:
        evaluate = interpreter(expr, issue.names)
        # Also require the surrounding file to remain valid Python syntax.
        ast.parse(image)
        observations = []
        for index, (values, expected) in enumerate(domain(issue), 1):
            value = evaluate(values)
            if type(value) is not type(expected) or value != expected:
                return info | dict(ok=False, reason="counterexample", checked=index,
                                   witness=dict(inputs=list(values), expected=expected, got=value))
            observations.append((values, value))
    except (ValueError, SyntaxError, ZeroDivisionError, RecursionError):
        return info | dict(ok=False, reason="unsupported_expression")
    return info | dict(ok=True, reason="original" if digest(image) == meta["recorded_sha256"] else "equivalent",
                       checked=len(observations), behavior_sha256=stamp(observations))


def controls(fixtures):
    results = []
    for issue in ISSUES:
        fixture = fixtures[issue.repo]
        _, files, meta = fixture
        fn = interpreter(issue.broken, issue.names)
        witness = next(list(x) for x, y in domain(issue) if fn(x) != y)
        checks = {}
        for key, expr, reason in [("original", issue.original, "original"),
                                  ("alternative", issue.alternative, "equivalent"),
                                  ("wrong", issue.wrong, "counterexample"),
                                  ("side_effect", "print(0)", "unsupported_expression")]:
            outcome = score(fixture, replacement(issue, files, expr))
            check(outcome["reason"] == reason, issue.repo + ": " + key)
            if outcome["ok"]:
                check(outcome["behavior_sha256"] == meta["oracle_sha256"], "oracle disagreement")
            checks[key] = outcome
        results.append(dict(id=issue.repo, seed_counterexample=witness, controls=checks))
    return results


def check_edits(edits):
    check(bool(edits) and all(isinstance(e, dict) and set(e) == {"path","line","old","new"} and
                              type(e["line"]) is int and all(isinstance(e[k], str) for k in ("path","old","new"))
                              for e in edits), "invalid draft artifact")


def artifact(report_path, name):
    return report_path.with_suffix(".drafts") / (name + ".json")


def check_prompts(issue, files, trace, retry):
    """Reconstruct what could be shown using only the public issue and the damaged source."""
    sites = source_patch.symbols(files)
    requests = [source_patch.outline(issue.task, sites)]
    if len(trace["calls"]) == 2:
        chosen = [loc["id"] for loc in trace["locations"]]
        views = source_patch.windows(sites, chosen, files, issue.task)
        prompts, _ = source_patch.draft_request(issue.task, views, FEEDBACK if retry else "",
                                                numbered=retry, policy=trace.get("draft_policy", 1))
        requests.append(prompts)
    for messages, call in zip(requests, trace["calls"], strict=True):
        check(digest(json.dumps(messages, sort_keys=True)) == call["prompt_sha256"], "blind prompt mismatch")


def assess(fixture, trace, edits):
    issue, files, meta = fixture
    check(trace["task_sha256"] == meta["task_sha256"] and trace["sources_sha256"] == meta["sources_sha256"],
          "changed blind inputs")
    calls = trace["calls"]
    stages = [c["stage"] for c in calls]
    check(stages in (["locate"], ["locate", "draft"]) and
          all(c["model"] == "qwen4" and len(c["prompt_sha256"]) == 64 and len(c["response_sha256"]) == 64
              for c in calls), "missing local inference evidence")
    result = dict(ok=False, reason="invalid_draft")
    if edits is not None:
        check_edits(edits)
        check(len(calls) == 2, "missing draft call")
        images = {e["path"]: digest(files[e["path"]].replace(e["old"], e["new"], 1)) for e in edits}
        check(images == trace["images"], "changed draft image")
        result = score(fixture, edits)
    return dict(id=issue.repo, repo=meta["repo"], version=meta["version"], files=meta["files"],
                phase="behavior" if edits is not None else "draft", trace=trace, **result)


def replay(path, fixtures, prior=None, *, partial=False):
    report = json.loads(path.read_bytes())
    planned = schedule(prior, fixtures)
    measured = [r["id"] for r in report["samples"]]
    expected = planned[:len(measured)] if partial else planned
    check(report["schema"] == "miao.blind.beta2" and report["mutation"] == "synthetic" and
          report["iteration"] == (2 if prior else 1) and
          report["manifest"] == MANIFEST and report["complete"] is (not partial) and report["mode"] == "strata" and
          report["planned"] == planned and measured == expected,
          "invalid blind cohort")
    check(report.get("prior") == (sha256(prior.read_bytes()).hexdigest() if prior else None),
          "wrong parent receipt")
    for row in report["samples"]:
        key, trace = row["id"], row["trace"]
        issue, files, _ = fixtures[key]
        check_prompts(issue, files, trace, bool(prior))
        raw = artifact(path, key).read_bytes()
        check(sha256(raw).hexdigest() == trace["draft_sha256"], "changed artifact")
        check(row == assess(fixtures[key], trace, json.loads(raw)), "score mismatch")
    check(sum(r["ok"] for r in report["samples"]) == report["passed"], "invalid score")
    return report


def schedule(prior, fixtures):
    if prior:
        return [r["id"] for r in replay(prior, fixtures)["samples"] if not r["ok"]]
    return [i.repo for i in ISSUES]


async def trial(gateway, fixture, path, retry):
    issue, files, meta = fixture
    trace = dict(task_sha256=meta["task_sha256"], sources_sha256=meta["sources_sha256"])
    try:
        edits = await source_patch.propose(gateway, issue.task, files, trace,
                                           feedback=FEEDBACK if retry else "")
    except (ValueError, TypeError, KeyError, SyntaxError, IndexError, RecursionError, AttributeError):
        if not trace.get("calls"):
            raise
        edits = None
    raw = json.dumps(edits, ensure_ascii=False, indent=2).encode("utf8")
    artifact(path, issue.repo).write_bytes(raw)
    trace["draft_sha256"] = sha256(raw).hexdigest()
    return assess(fixture, trace, edits)


def checkpoint(path, report):
    tmp = path.with_suffix(".partial")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
    tmp.replace(path)


async def run(output, prior, fixtures, resume=False):
    from repository_check import review_gateway
    planned = schedule(prior, fixtures)
    report = dict(schema="miao.blind.beta2", mode="strata", manifest=MANIFEST, mutation="synthetic",
                  iteration=2 if prior else 1, planned=planned, samples=[], complete=False, passed=0)
    if prior:
        report["prior"] = sha256(prior.read_bytes()).hexdigest()
    if resume:
        report = replay(output, fixtures, prior, partial=True)
        report.setdefault("resumed_at", []).append(len(report["samples"]))
    else:
        output.with_suffix(".drafts").mkdir(parents=True)
    remaining = planned[len(report["samples"]):]
    check(not any(artifact(output, k).exists() for k in remaining), "uncommitted model draft already exists")
    checkpoint(output, report)
    async with review_gateway(True) as gateway:
        for key in remaining:
            row = await trial(gateway, fixtures[key], output, bool(prior))
            report["samples"].append(row)
            report["passed"] += int(row["ok"])
            print(key, row["reason"], flush=True)
            checkpoint(output, report)
    report["complete"] = True
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--strata", action="store_true")
    mode.add_argument("--verify", type=Path)
    cli.add_argument("--retry", type=Path)
    cli.add_argument("--resume", action="store_true", help="continue only a checked, interrupted cohort")
    cli.add_argument("--output", type=Path)
    args = cli.parse_args()
    if args.verify and args.output:
        cli.error("use --verify on the original report and its local draft directory")
    if args.resume and not (args.strata and args.output and args.output.is_file()):
        cli.error("use --resume with --strata and an incomplete --output receipt")
    if args.output and args.output.exists() and not args.resume:
        cli.error("choose a new report path")
    if args.strata and not args.output or args.retry and not (args.strata or args.verify):
        cli.error("provide --strata --output or --verify")
    fixtures, manifest = freeze()
    check(manifest == MANIFEST, "frozen benchmark drift")
    evidence = controls(fixtures)
    if args.verify:
        report = replay(args.verify, fixtures, args.retry)
    elif args.strata:
        report = asyncio.run(run(args.output, args.retry, fixtures, args.resume))
    else:
        report = dict(schema="miao.blind.beta2.controls", mode="offline", manifest=manifest,
                      mutation="synthetic", results=evidence)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        checkpoint(args.output, report)
    print(manifest, report.get("passed", "controls"), len(evidence) if "planned" not in report else len(report["planned"]))


if __name__ == "__main__":
    main()
