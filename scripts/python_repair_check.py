"""One synthetic, two-file boundary fix through the production isolated Python repair API."""
import argparse
import asyncio
from contextlib import nullcontext
import json
from pathlib import Path
import re
import tempfile
from time import perf_counter
from unittest.mock import AsyncMock

import quality_check as bench
from quality_check import Mismatch, require
from miao.patch_equivalence import digest, tree_digest


TASK = ("修复预约时间窗口，使有效区间为左闭右开 [start, stop)。opening.py 的 has_opened 和 "
        "closing.py 的 not_closed 分别负责开始、结束边界，两个函数独立使用时也必须正确。"
        "一次提交这两个文件，各只改最后一行比较表达式中的运算符。保持 None 处理、"
        "组合函数 available 和其他内容原样。全量测试通过后仅简述结果。")
BEFORE = {
    "opening.py": (
        "def has_opened(minute, start):\n"
        "    if minute is None:\n"
        "        return False\n"
        "    return minute > start\n"),
    "closing.py": (
        "from opening import has_opened\n\n\n"
        "def not_closed(minute, stop):\n"
        "    if minute is None:\n"
        "        return False\n"
        "    return minute <= stop\n\n\n"
        "def available(minute, start, stop):\n"
        "    return has_opened(minute, start) and not_closed(minute, stop)\n"),
    "test_window.py": (
        "import unittest\nfrom closing import available, not_closed\nfrom opening import has_opened\n\n\n"
        "class Boundaries(unittest.TestCase):\n"
        "    def test_start(self):\n"
        "        for t in (None, 6, 7, 8):\n"
        "            self.assertIs(has_opened(t, 7), t in (7, 8))\n\n"
        "    def test_stop(self):\n"
        "        for t in (None, 8, 9, 10):\n"
        "            self.assertIs(not_closed(t, 9), t == 8)\n\n"
        "    def test_window(self):\n"
        "        for start, stop in ((7, 9), (7, 7), (9, 7), (-2, 1)):\n"
        "            for t in (None, *range(-3, 12)):\n"
        "                self.assertIs(available(t, start, stop), t is not None and start <= t < stop)\n"),
}
PATCH = {"opening.py": BEFORE["opening.py"].replace("minute > start", "minute >= start"),
         "closing.py": BEFORE["closing.py"].replace("minute <= stop", "minute < stop")}
AFTER = BEFORE | PATCH


def offline(gateway):
    """Only the gateway is scripted. Both approvals, the runner and reviewer flow stay real."""
    gateway.info = AsyncMock(return_value={"qwen4": {"local_strata": True}})

    async def generate(request, selector, messages, **options):
        require(selector == "model:qwen4", "wrong_model")
        prompt = messages[-1]["content"]
        if options.get("priority") == "review":
            answer = "Both boundaries checked\nPASS"
        elif options.get("tools"):
            answer = "Checked the test receipt."
        elif "FILE opening.py" in prompt:
            ids = re.findall(r"(?m)^(\d+) (?:has_opened|not_closed) ", prompt)
            answer = json.dumps({"sites": list(map(int, ids))})
        else:
            ranges = []
            for old, new in (("> start", ">= start"), ("<= stop", "< stop")):
                line = int(re.search(r"(?m)^(\d+)\|    return minute " + re.escape(old) + "$", prompt)[1])
                ranges.append({"first": line, "last": line, "code": "return minute " + new})
            answer = json.dumps({"edits": ranges})
        return {"role": "assistant", "content": answer, "tool_calls": []}, "qwen4", None

    gateway.generate = generate


def summarize(sample, run, events):
    def items(name):
        return [e["body"] for e in events if e["kind"] == name]

    models = items("model")
    tests = items("test_result")
    sample["selection"] = next(iter(items("source_selection")), None)
    sample["strategy_changes"] = items("source_retry")
    first = sample["first_attempt"]
    first.update(located=bool(items("source_selection")), prepared=bool(items("prepared_proposal")),
                 stages=[m["phase"] for m in models if m.get("phase") in ("source_locate", "source_draft")],
                 fallback=bool(items("source_fallback")))
    sample.update(state=run["state"], usage=bench.quality.meter(models), approvals=len(items("approval")),
                  reads=len(items("read_version")), changes=len(items("isolated_change")),
                  test_passed=len(tests) == 1 and tests[0]["scope"] == "full" and bench.quality.passed(tests[0]),
                  review=(run.get("review") or {}).get("verdict"), published=run.get("published", False))


async def exercise(base, sample, live):
    repo = base / "repo"
    repo.mkdir()
    bench.git(repo, "init", "--template=", "-q")
    for path, text in BEFORE.items():
        (repo / path).write_bytes(text.encode())
    bench.check_tree(repo, BEFORE)
    if live:
        from repository_check import strata_endpoint
        endpoint = strata_endpoint()
    else:
        endpoint = nullcontext(("http://127.0.0.1", "offline", "G" * 32))
    async with endpoint as (url, project, key):
        app = bench.build_app(repo, base / "flow.db", bench.BINARY, url, project, key, "A" * 32,
                              context_tokens=None if live else 0)
        async with bench.local_api(app, None, True, None) as api:
            if not live:
                offline(app.state.engine.gateway)
            run = await api("sessions/repair/messages", {"mode": "isolated", "message_id": "first",
                            "text": TASK, "python_repair": True, "max_reworks": 0})
            path = "runs/" + run["id"]
            try:
                work = base / "isolations" / run["id"] / "work"
                require(run["state"] == "waiting", "missing_proposal")
                require(work.resolve() == work == Path(run["isolation"]["workspace"]), "wrong_workspace")
                require(run["selector"] == "model:qwen4" and not run.get("auto"), "unexpected_policy")
                bench.check_tree(work, BEFORE)
                body = run["pending"]["body"]
                require(body["name"] == "edit_files", "not_an_edit")
                sample["proposal"] = {"files": len(body["arguments"]["edits"]),
                                      "sha256": digest(json.dumps(body["arguments"], sort_keys=True))}
                bench.verify_edit(body, BEFORE, AFTER)
                events = await api(path + "/events")
                versions = {e["body"]["path"]: e["body"]["sha256"] for e in events if e["kind"] == "read_version"}
                require(all(versions.get(p) == digest(BEFORE[p]) for p in PATCH), "missing_read")
                require(not any(e["kind"] in ("approval", "isolated_change") for e in events), "early_write")
                sample["first_attempt"]["exact"] = not any(e["kind"] in ("source_fallback", "edit_rejected")
                                                           for e in events)
                run = await bench.approve(api, run)
                require(run["state"] == "waiting", "missing_test")
                command = {k: v for k, v in run["pending"]["body"].items() if k != "id"}
                require(command == bench.test_profiles.action("python_unittest"), "unexpected_command")
                bench.check_tree(work, AFTER)
                run = await bench.approve(api, run)
                bench.check_tree(work, AFTER)
            finally:
                summarize(sample, run, await api(path + "/events"))
                bench.check_tree(repo, BEFORE)
                sample["original_intact"] = True
                if live:
                    bench.ledger(sample, await api("usage"))
    require(sample["state"] == "completed" and not sample["published"], "unfinished_or_published")
    require(sample["test_passed"] and sample["changes"] == 1 and sample["approvals"] == 2, "invalid_receipts")
    require(sample["review"] == "pass", "review_failed")
    first = sample["first_attempt"]
    require(first["prepared"] and first["exact"] and first["stages"] == ["source_locate", "source_draft"],
            "first_attempt_failed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="Script only gateway responses, with a real Rust runner")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    sample = {"schema": "miao.python-repair.v1", "mode": "offline" if args.offline else "strata",
              "fixture_sha256": tree_digest(BEFORE), "task_sha256": digest(TASK),
              "first_attempt": {"exact": False}, "ok": False}
    started = perf_counter()
    try:
        with tempfile.TemporaryDirectory(prefix="miao-python-repair-") as temp:
            asyncio.run(exercise(Path(temp).resolve(), sample, not args.offline))
        sample["ok"] = True
    except Mismatch as exc:
        sample["error"] = str(exc)
    except Exception as exc:
        sample["error"] = type(exc).__name__
    sample["elapsed_seconds"] = round(perf_counter() - started, 3)
    text = json.dumps(sample, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)
    raise SystemExit(0 if sample["ok"] else 1)


if __name__ == "__main__":
    main()
