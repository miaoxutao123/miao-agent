"""One local Qwen4 repair pass over the pinned, synthetic alpha draft. No candidate execution."""
import argparse
import json
import re
import tempfile
from pathlib import Path

import greenfield_b3 as g

ALPHA = "204886e4e55755191d28ebf8126b405f92af2233137156221cd5cda3a0054e02"
CHECKPOINT = "245fccac8b91664d9fddf67afc51eeb785743b95ac809723c876faec1359bccd"
FILES = ("app.py", "conversations.py", "archive.py")


def original():
    base = g.folder("alpha")
    _, answers, _, chain, problem = g.replay(base)
    if problem or chain != CHECKPOINT or g.materialize(base, answers, chain)["bundle_sha256"] != ALPHA:
        raise ValueError("original alpha changed")
    return answers


def proposal(name, answers):
    heading = "**" + name + "**"
    notes = answers["review"].split(heading, 1)[1].split("\n**", 1)[0].strip()
    numbered = "\n".join(f"{n}|{line}" for n, line in enumerate(answers[name].splitlines(), 1))
    return {"task": {"lane": "read"}, "synthetic": False, "remaining": 150000,
            "prompt": f"""修复合成离线会话应用的 {name}。使用 Python 3 标准库，不联网、不执行命令。
只按下列审查意见做最小局部修复。优先修复严重问题，不改公开接口，不重写整个文件。
保留原有缩进和其它功能。仅在必要的最小范围编辑。

原审查意见：
{notes}

原始文件，行号后竖线不是源码：
{numbered}

输出格式：每个替换块首行写 @@ 起始行号 结束行号，接下来直接写一行或多行新的 Python 代码。
行号均为原文件的十进制数字，首尾包含，单行替换时写同一数字两次。下一块继续以 @@ 开头。
只需替换最少的几行。新增代码时替换一行并保留那一行。代码行不带行号，保留准确缩进。
只输出替换块，不要说明、Markdown、差异加减号或完整文件。"""}


def apply_edits(name, before, raw):
    if not isinstance(raw, str) or len(raw.encode()) > 24000:
        raise ValueError("oversize reply")
    patch = raw.strip("\n\r").replace("\r\n", "\n")
    fence = re.fullmatch(r"```\w*\n(.*?)\n```", patch, re.S)
    if fence:
        patch = fence[1]
    lines = before.splitlines()
    headers = list(re.finditer(r"(?m)^@@[ \t]*(\d+)[ \t,:-]+(\d+)[ \t]*(?:@@)?[ \t]*$", patch))
    if not 1 <= len(headers) <= 24 or headers[0].start() != 0:
        raise ValueError("expected numbered edit blocks")
    edits = []
    for i, h in enumerate(headers):
        lo, hi = map(int, h.groups())
        if not 1 <= lo <= hi <= len(lines):
            raise ValueError("line outside original")
        stop = headers[i+1].start() if i+1 < len(headers) else len(patch)
        code = patch[h.end():stop].strip("\n").splitlines()
        edits.append((lo, hi, code))
    if sum(max(hi-lo+1, len(code)) for lo, hi, code in edits) > max(24, len(lines)//2):
        raise ValueError("not a local edit")
    boundary = len(lines)+1
    for lo, hi, code in sorted(edits, reverse=True):
        if hi >= boundary:
            raise ValueError("overlapping edits")
        lines[lo-1:hi] = code
        boundary = lo
    result = g.extract(name, "\n".join(lines))
    if result == before:
        raise ValueError("no change")
    return result


def header(run, names):
    if not names or len(names) != len(set(names)) or not set(names) <= set(FILES):
        raise ValueError("invalid file selection")
    return dict(schema="miao.greenfield.rework.beta3.v1", run=run, source="alpha", source_sha256=ALPHA,
                source_checkpoint=CHECKPOINT, files=names, model=g.QWEN, tools=[], cloud=False)


def process(base, *, api=None):
    """Replay exactly the same edit parser during verification, without visiting any alternate path."""
    return process_edits(base, original(), api=api)


def process_edits(base, parent, *, api=None):
    answers = parent.copy()
    meta_raw = g.read(base / "rework.json")
    names = json.loads(meta_raw)["files"]
    if meta_raw != g.encode(header(base.name, names)):
        raise ValueError("unexpected repair metadata")
    events = g.safe(base / "events", True)
    expected = {f"{n:02}.{kind}.json" for n in range(1, len(names)+1) for kind in ("request", "response")}
    if api is not None:
        if any(events.iterdir()) or any(g.safe(base / "repo", True).iterdir()):
            raise ValueError("fresh repair run required")
        model = api("models")[g.QWEN]
        if model.get("local_strata") is not True or model.get("via_proxy"):
            raise ValueError("expected local Qwen4")
    elif {p.name for p in events.iterdir()} != expected:
        raise ValueError("incomplete or unexpected repair receipts")
    chain, rejected = g.digest(meta_raw), {}
    for n, name in enumerate(names, 1):
        body = proposal(name, parent)
        request = g.encode(dict(previous=chain, file=name, body=body))
        request_path = events / f"{n:02}.request.json"
        response_path = events / f"{n:02}.response.json"
        if api is not None:
            print("request", name, g.QWEN, flush=True)
            g.fresh(request_path, request)
            response = {"previous": g.digest(request)}
            try:
                response["result"] = api("project/propose", body)
            except Exception as exc:
                response["error"] = type(exc).__name__
            g.fresh(response_path, g.encode(response))
        if g.read(request_path) != request:
            raise ValueError("repair request mismatch")
        raw = g.read(response_path)
        item = json.loads(raw)
        if item["previous"] != g.digest(request):
            raise ValueError("repair binding mismatch")
        chain = g.digest(raw)
        if "error" in item:
            rejected[name] = "gateway outcome uncertain"
        else:
            reply = item["result"]
            if (reply["model"] != g.QWEN or reply["via_proxy"] is not False or not reply["request"]
                    or not isinstance(reply["usage"], dict)):
                raise ValueError("unexpected repair route")
            try:
                answers[name] = apply_edits(name, parent[name], reply["text"])
            except (SyntaxError, ValueError, RecursionError) as exc:
                rejected[name] = type(exc).__name__ + ": " + str(exc)[:150]
        if api is not None:
            print(name, rejected.get(name, "edited"), flush=True)
    answers["review"] = "原版 alpha 的复核意见，返工结果待审\n" + parent["review"]
    changes = dict(previous=chain, changed=[name for name in names if name not in rejected],
                   kept_original=rejected, source_bundle=ALPHA)
    if api is not None:
        g.fresh(base / "changes.json", g.encode(changes))
    if g.read(base / "changes.json") != g.encode(changes):
        raise ValueError("changed repair evidence")
    if not changes["changed"]:
        raise ValueError("no applicable edit, see changes.json")
    return answers, chain, rejected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--files", nargs="+", choices=FILES, default=list(FILES))
    parser.add_argument("--status", action="store_true", help="replay repair evidence offline")
    args = parser.parse_args()
    try:
        if not args.status:
            from coding_check import project
            original()
            metadata = header(args.run, args.files)
            base = g.folder(args.run, True)
            (base / "events").mkdir()
            (base / "repo").mkdir()
            g.fresh(base / "rework.json", g.encode(metadata))
            with tempfile.TemporaryDirectory(dir=base, prefix="service-") as temp:
                state = Path(temp)
                (state / "repo").mkdir()
                with project(state, cloud=False) as api:
                    process(base, api=api)
        base = g.folder(args.run)
        answers, chain, rejected = process(base)
        candidate = g.materialize(base, answers, chain, write=not args.status)
        print(base, "awaiting manual review, bundle SHA256", candidate["bundle_sha256"])
        if rejected:
            parser.exit(1, "Some edits were rejected. See changes.json.\n")
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.exit(1, f"{type(exc).__name__}: {exc}\n")


if __name__ == "__main__":
    main()
