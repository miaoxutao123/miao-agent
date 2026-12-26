"""Local Qwen4 API migration probes. Only fully enumerated fixture bytes may run."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from coding_check import project, decide, require_edit
from demo import ROOT

sys.path.insert(0, str(ROOT / "agentflow"))
from miao.engineering import inspect_batch
from miao.project_index import ProjectIndex
from miao.test_profiles import action


def fixture(case):
    if case == "python":
        files = {
            "price/core.py": "class Rate:\n    @classmethod\n    def total(cls, *, value): return value\n",
            "price/__init__.py": "from .core import Rate as Bill\n",
            "shop.py": "from price import Bill\ndef total(x): return Bill.total(value=x)\n",
            "test_shop.py": ("import unittest\nfrom shop import total\nclass Shop(unittest.TestCase):\n"
                             "    def test_total(self): self.assertEqual(total(8), 8)\n")}
        return "python_unittest", files, {
            p: [files[p].replace("value", "amount")] for p in ("price/core.py", "shop.py")
        }, "price/core.py 中 Rate.total 的关键字参数 value 重命名为 amount，原先的价格行为不变。"
    if case == "go":
        files = {
            "go.mod": "module local/shop\ngo 1.22\n",
            "price/api.go": "package price\nfunc Quote(x int) int { return x }\n",
            "shop.go": 'package shop\nimport p "local/shop/price"\nfunc Total() int { return p.Quote(9) }\n',
            "shop_test.go": ('package shop\nimport "testing"\nfunc TestTotal(t *testing.T) {'
                             'if Total() != 9 { t.Fatal("wrong price") } }\n')}
        return "go", files, {
            "price/api.go": [files["price/api.go"].replace("x int", params).replace("return x", "return " + expr)
                             for params in ("x, y int", "x,y int", "x int, y int", "x int,y int")
                             for expr in ("x-y", "x - y")],
            "shop.go": [files["shop.go"].replace("(9)", args) for args in ("(9, 0)", "(9,0)")]
        }, "price/api.go 的 Quote 新增第二个必填 int 参数 y 表示折扣，结果为原价减折扣，已有业务使用零折扣。"
    files = {
        "tsconfig.json": '{"compilerOptions":{"strict":true}}',
        "price.ts": "export const quote = (x:number) => x;\n",
        "shop.ts": "import {quote as price} from './price';\nexport const total = price(9);\n"}
    return "tsc", files, {
        "price.ts": [f"export const quote = ({x},{y}) => {expr};\n"
                     for x in ("x:number", "x: number") for y in ("y:number", " y:number", " y: number", "y: number")
                     for expr in ("x-y", "x - y")],
        "shop.ts": [files["shop.ts"].replace("(9)", args) for args in ("(9,0)", "(9, 0)")]
    }, "price.ts 的 quote 箭头函数新增第二个必填 number 参数 y 表示折扣，结果为原价减折扣，原来的调用折扣为零。"


def write(root, files):
    for p, text in files.items():
        (root / p).parent.mkdir(exist_ok=True, parents=True)
        (root / p).write_bytes(text.encode())


def verify(root, files):
    actual = {p.relative_to(root).as_posix() for p in root.rglob("*")
              if p.is_file() and p.relative_to(root).parts[0] != ".git"}
    assert actual == set(files), "unexpected project files"
    for p, text in files.items():
        assert (root / p).read_bytes() == text.encode(), "unexpected file content: " + p


def preflight(base, profile, files, allowed, row):
    definition, caller = allowed
    write(base / "original", files)
    write(base / "work", files | {definition: allowed[definition][0]})
    original, work = ProjectIndex(base / "original"), ProjectIndex(base / "work")
    first, _ = inspect_batch(original, work, {definition}, profile)
    assert any(f["path"] == caller and f["source"] == "interface" for f in first["findings"])
    write(base / "work", {caller: allowed[caller][0]})
    fixed, _ = inspect_batch(original, work, set(allowed), profile)
    assert not fixed["findings"]
    row.update(preflight=True, preflight_findings=first["findings"])


def live(base, profile, files, allowed, request, row):
    repo = base / "repo"
    write(repo, files)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    subprocess.run(["git", "init", "-q", "--template="], cwd=repo, env=env, check=True)
    prompt = (request + "请先单独修改定义所在文件，随后根据工程检查定位并同步所有调用方，作为同一项交付。"
              "仅改必要的参数和表达式，保留其余内容与原有格式、换行，不修改测试及配置。"
              "每批先用 read_file 读文件，再用 edit_files 提交，expected_sha256 填 read。")
    with project(base) as api:
        assert api("models")["qwen4"]["local_strata"]
        expected_action = action(profile)
        run = api("sessions/migration/messages", {
            "message_id": "change", "text": prompt, "mode": "isolated", "engineering": True,
            "test_profile": profile, "role_or_model": "model:qwen4", "review_model": "qwen4", "max_reworks": 0})
        row["run"] = run["id"]
        work = Path(run["isolation"]["workspace"]).resolve()
        assert work.is_relative_to(base.resolve() / "isolations" / run["id"])
        expected = files.copy()
        endpoint = "runs/" + run["id"]
        try:
            while run["state"] == "waiting":
                verify(repo, files)
                verify(work, expected)
                op = run["pending"]["body"]
                row["pending"] = op["name"]
                if op["name"] == "edit_files":
                    batch = {}
                    for edit in op["arguments"]["edits"]:
                        path = edit["path"]
                        assert path in allowed and path not in batch and expected[path] == files[path], "unexpected edit scope"
                        proposal = files[path].replace(edit["old"], edit["new"])
                        assert proposal in allowed[path], "proposal outside trusted fixture bytes: " + path
                        batch[path] = proposal
                    assert batch
                    require_edit(run, work, batch)
                    row["batches"].append(sorted(batch))
                    expected.update(batch)
                else:
                    assert op == {"id": op["id"], **expected_action}, "unexpected test action"
                    assert all(expected[p] in variants for p, variants in allowed.items()), "incomplete migration"
                    assert not row.get("test_approved")
                    row["test_approved"] = True
                run = decide(api, run, True)
                row.pop("pending", None)
            verify(repo, files)
            verify(work, expected)
            row["review"] = (run.get("review") or {}).get("verdict")
            assert row.get("test_approved") and run["state"] == "completed", "no completed migration"
            assert run["engineering"]["state"] == "passed" and run["engineering"]["full_passed"], "check failed"
            assert row["review"] == "pass", "review failed"
        finally:
            row.update(state=run["state"], engineering=run.get("engineering"), failure=run.get("failure"))
            trace = api(endpoint + "/events")
            row["findings"] = [f for e in trace if e["kind"] == "engineering" for f in e["body"]["findings"]]
            row["models"] = [e["body"]["model"] for e in trace if e["kind"] == "model"]
            row["tests"] = [{k: e["body"].get(k) for k in ("profile", "state", "exit_code", "scope", "job_id")}
                            for e in trace if e["kind"] == "test_result"]
        assert set(row["models"]) == {"qwen4"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=("python", "go", "ts"), action="append")
    parser.add_argument("--offline", action="store_true", help="only check the static fixture and diagnostic")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    cases = args.case or ["python", "go", "ts"]
    report = {"offline": args.offline, "total": len(cases), "passed": 0, "cases": []}
    for case in cases:
        start = time.monotonic()
        row = {"case": case, "ok": False, "batches": []}
        report["cases"].append(row)
        try:
            with tempfile.TemporaryDirectory(prefix="Miao migration ") as folder:
                profile, files, allowed, prompt = fixture(case)
                row["profile"] = profile
                preflight(Path(folder), profile, files, allowed, row)
                if not args.offline:
                    live(Path(folder), profile, files, allowed, prompt, row)
            row["ok"] = True
            report["passed"] += 1
        except Exception as exc:
            row["error"] = str(exc)[:180] if isinstance(exc, AssertionError) else type(exc).__name__
        row["seconds"] = round(time.monotonic() - start, 2)
        print("PASS" if row["ok"] else "FAIL", case, row.get("error", ""), row["batches"], flush=True)
        if args.output:
            args.output.parent.mkdir(exist_ok=True, parents=True)
            args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf8")
    if report["passed"] != len(cases):
        raise SystemExit(1)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    main()
