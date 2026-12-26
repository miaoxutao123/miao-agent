"""Run the same synthetic edit on separate models; compare receipts without publishing."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile
import time

from coding_check import decide, kind, project, require_edit
from parallel_check import test_approval

START = "def pages(n, size):\n    return n // size\n"
TASK = ("修复 pages.py 的 pages 函数。n 是非负整数，size 是正整数。"
        "按整数运算返回所需页数，有不足一页的余数时多算一页，0 条需要 0 页。"
        "先读 pages.py，用一次 edit_files 仅替换返回表达式，不改测试、签名、空格或末尾换行。"
        "expected_sha256 填 read，系统自动安排单元测试，完成后简述结果。")
ALLOWED = {START.replace("n // size", expr) for expr in (
    "(n + size - 1) // size", "(n - 1 + size) // size", "-(-n // size)", "-((-n) // size)",
    "n // size + (n % size != 0)", "n // size + int(n % size != 0)", "(n - 1) // size + 1")}
TESTS = """import unittest
from pages import pages

class TestPages(unittest.TestCase):
    def test_pages(self):
        for n, size, expected in [(0, 4, 0), (1, 4, 1), (15, 3, 5), (16, 3, 6), (10**25+1, 10**25, 2)]:
            self.assertEqual(pages(n, size), expected)
"""


def check(base, args):
    repo = base / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "--template=", "-q"], cwd=repo, check=True)
    for path, text in (("pages.py", START), ("test_pages.py", TESTS)):
        (repo / path).write_bytes(text.encode())
    models = ["qwen4", "gpt-6.1-terra", "gpt-6.2-sol"] if args.cloud else ["qwen4", "qwen4"]
    run_ids, labels, edits = [], {}, {}
    start = time.monotonic()
    with project(base, cloud=args.cloud) as api:
        for i, model in enumerate(models, 1):
            run = api(f"sessions/entry{i}/messages", {"mode": "isolated", "message_id": "entry",
                      "text": TASK, "role_or_model": "model:" + model, "max_reworks": 0, "review_model": "qwen4"})
            batch = kind(run, "edit_files")["edits"]
            assert len(batch) == 1 and batch[0]["path"] == "pages.py", "file outside the fixture"
            edit = batch[0]
            output = START.replace(edit["old"], edit["new"], 1)
            assert output in ALLOWED, "outside synthetic approval set"
            work = Path(run["isolation"]["workspace"])
            require_edit(run, work, {"pages.py": output})
            check_run = decide(api, run, True)
            test_approval(check_run)
            done = decide(api, check_run, True)
            rid = done["id"]
            assert done["state"] == "completed" and not done["published"]
            assert (work / "pages.py").read_bytes() == output.encode()
            events = api("runs/" + rid + "/events")
            assert {e["body"]["model"] for e in events if e["kind"] == "model" and not e["body"].get("phase")} == {model}
            run_ids.append(rid)
            labels[rid] = "C" + str(i)
            edits[rid] = sha256(output.encode()).hexdigest()
            print("PASS measured edit and full test", model, flush=True)
        request = {"runs": run_ids}
        result = api("quality/contest", request)
        selected = result["selected"]
        assert selected in run_ids and result["distinct"] == len(set(edits.values()))
        assert result["duplicates"] + result["distinct"] == len(run_ids)
        assert result["ranked"][0]["eligible"] and result["ranked"][0]["id"] == selected
        if args.app or args.tui:
            from competition_clients_check import inspect_clients
            inspect_clients(api, run_ids, result, args.app, args.tui, args.shots)
        usage = api("usage")
        assert api("quality/contest", request) == result and api("usage") == usage
        assert not api("changes") and (repo / "pages.py").read_bytes() == START.encode()
        for rid in run_ids:
            assert api("runs/" + rid + "/discard", {})["discarded"]
        ranked = [{**row, "id": labels[row["id"]], "duplicate_of": labels.get(row["duplicate_of"]),
                   "semantic_of": labels.get(row["semantic_of"])}
                  for row in result["ranked"]]
        return {**result, "ranked": ranked, "selected": labels[selected], "usage": usage,
                "decision": {**result["decision"], "selected": labels[selected]},
                "published": False, "elapsed_s": round(time.monotonic()-start, 2)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cloud", action="store_true")
    parser.add_argument("--app", action="store_true")
    parser.add_argument("--tui", action="store_true")
    parser.add_argument("--shots", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    with tempfile.TemporaryDirectory(prefix="Miao candidates ") as folder:
        report = check(Path(folder), args)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("PASS compared", report["distinct"], "distinct;", report["duplicates"], "duplicates")
