"""Real Runner acceptance on disposable projects, including synthetic offline dependencies."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import time

import httpx

from demo import EXE, ROOT

sys.path.insert(0, str(ROOT / "agentflow"))
from miao import test_profiles
from miao.clients import Runner
from miao.server import build_app
from miao.test_profiles import PROFILES, action, targeted


BINARY = ROOT / "bin" / ("miao-tools" + EXE)


PY_TEST = """import os
import unittest
from pathlib import Path
from sample import add

class Demo(unittest.TestCase):
    def test_sum(self):
        self.assertEqual(add(2, 3), 5)
        self.assertNotIn("MIAO_TEST_CANARY", os.environ)
        self.assertNotIn("MIAO_GATEWAY_TOKEN", os.environ)
        self.assertIn("build", Path(os.environ["HOME"]).parts)
"""
PROJECTS = {
    "python_unittest": {"sample.py": "def add(x, y): return x + y\n", "test_sample.py": PY_TEST},
    "pytest": {"api.py": "def invoice(x, y): return x + y\n",
               "tests/test_invoice.py": PY_TEST.replace("from sample import add", "from api import invoice as add")},
    "cargo": {
        "Cargo.toml": '[package]\nname = "demo"\nversion = "0.1.0"\nedition = "2021"\n',
        "src/lib.rs": '#[test] fn sum() { assert!(std::env::var("MIAO_TEST_CANARY").is_err()); assert_eq!(2 + 3, 5); }\n'},
    "go": {
        "go.mod": "module example.test/demo\n\ngo 1.20\n",
        "sum_test.go": 'package demo\nimport ("testing"; "os")\nfunc TestSum(t *testing.T) { '
                       'if os.Getenv("MIAO_TEST_CANARY") != "" || 2 + 3 != 5 { t.Fatal("unexpected") } }\n'},
    "npm": {
        "package.json": json.dumps({"name": "demo", "private": True, "scripts": {"test": "node test.js"}}),
        "test.js": 'const assert = require("node:assert"); assert.equal(require("sample-lib").add(2,3),5); '
                   'assert.equal(process.env.MIAO_TEST_CANARY, undefined); console.log("npm OK");\n'},
    "tsc": {
        "tsconfig.json": json.dumps({"compilerOptions": {"strict": True}, "files": ["sample.ts"]}),
        "sample.ts": "function add(a:number, b:number):number { return a+b; }\nconst result:number = add(2,3);\n"},
}


async def verify(base, name):
    work = base / name / "work"
    for filename, text in PROJECTS[name].items():
        path = work / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    app = build_app(work, work.parent / "flow.db", BINARY,
                    "http://127.0.0.1", "test", "G" * 32, "A" * 32, context_tokens=0)
    start = time.monotonic()
    async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test/v1/",
            headers={"Authorization": "Bearer " + "A" * 32}) as api:
        entry = app.state.engine.runner.config["test_profiles"][name]
        assert not any("TOKEN" in var or "KEY" in var or "CANARY" in var for var in entry["env"])
        catalog = (await api.get("test-profiles")).raise_for_status().json()
        assert PROFILES[name] in catalog

        async def run(allow):
            review = (await api.post("tests", json={"profile": name})).raise_for_status().json()
            assert review["state"] == "waiting" and review["steps"] == 0, review
            op = review["pending"]
            binding = op["body"]["binding"]
            assert binding == action(name)["binding"]
            assert all(binding[k] == v for k, v in entry["binding"].items())
            path = "runs/" + review["id"]
            body = {"fingerprint": op["fingerprint"], "allow": allow}
            async with asyncio.timeout(140):
                result = await api.post(path + "/approvals/" + op["id"], json=body)
            done = result.raise_for_status().json()
            assert done["state"] == "completed" and done["steps"] == 0, done
            events = (await api.get(path + "/events")).raise_for_status().json()
            if not allow:
                assert not any(e["kind"] == "dispatched" for e in events)
                assert (await api.get("jobs")).json() == []
                return
            detail, = [e["body"] for e in events if e["kind"] == "test_result"]
            assert detail["job_id"] == op["id"] and detail["timeout_ms"] == entry["binding"]["timeout_ms"]
            return detail

        await run(False)
        detail = await run(True)
        assert detail["state"] == "succeeded" and detail["exit_code"] == 0, (name, detail)
        assert not detail["error"], (name, detail)
        output = detail["stdout_tail"] + detail["stderr_tail"]
        expected = {"python_unittest": "Ran 1 test", "pytest": "1 passed", "cargo": "1 passed",
                    "go": "example.test/demo", "npm": "npm OK", "tsc": ""}
        assert expected[name] in output, (name, detail)
        assert not any((work / p).exists() for p in ["sample.js", ".pytest_cache", "__pycache__", "target"])
        if name == "tsc":
            (work / "sample.ts").write_text("const broken: number = 'bad';\n", encoding="utf-8")
            failed = await run(True)
            assert failed["state"] == "failed" and "TS2322" in failed["stdout_tail"], failed
        if name in ("cargo", "go"):
            source = work / ("src/lib.rs" if name == "cargo" else "sum_test.go")
            source.write_text("pub fn noop() {}\n" if name == "cargo" else "package demo\n", encoding="utf-8")
            empty = await run(True)
            assert empty["exit_code"] == 0 and empty["error"] == "no_tests", empty
        print(f"{name} passed in {time.monotonic()-start:.1f}s", flush=True)


async def verify_target(base, profile, low):
    work = base / ("low" if low else "target-" + profile) / "work"
    work.mkdir(parents=True)
    target = "test_first.py" if profile == "python_unittest" else "tests/test_first.py"
    (work / target).parent.mkdir(exist_ok=True)
    source = PY_TEST
    if low:
        source += """
        (Path(os.environ['TEMP']) / 'can-write').write_text('ok')
        with self.assertRaises(PermissionError):
            Path('denied-in-source').write_text('should not succeed')
"""
    (work / target).write_text(source, encoding="utf-8")
    (work / "test_other.py").write_text("raise RuntimeError('unselected test executed')\n", encoding="utf-8")
    (work / "sample.py").write_text("def add(x, y): return x + y\n", encoding="utf-8")
    runner = Runner(BINARY, work, work.parent / "jobs")
    test_profiles.IDENTITY = "low" if low else "normal"
    test_profiles.configure(runner)
    call = targeted(profile, [target])
    assert call["binding"]["targets"] == [target] and call["binding"]["args"][-1] == target
    try:
        response = await runner.execute("target", call, True)
        async with asyncio.timeout(15):
            while response.get("result", {}).get("state") == "running":
                await asyncio.sleep(.05)
                response = await runner.execute("query", {"name": "bg_status", "arguments": {"job_id": "target"}}, False)
        result = response.get("result", {})
        assert result.get("state") == "succeeded" and result.get("targets") == [target], response
        if low:
            assert result["identity"] == call["binding"]["identity"] == "low"
            assert (work.parent / "build/low/tmp/can-write").is_file()
            assert not (work / "denied-in-source").exists()
        print(profile, "targeted", "low integrity" if low else "normal", "passed", flush=True)
    finally:
        await runner.close()
        test_profiles.IDENTITY = "normal"


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-all", action="store_true")
    parser.add_argument("--restricted", action="store_true", help="also verify Windows low-integrity writes")
    args = parser.parse_args()
    if args.restricted and os.name != "nt":
        parser.error("--restricted requires Windows")
    os.environ["MIAO_TEST_CANARY"] = "must-not-be-inherited"
    with tempfile.TemporaryDirectory(prefix="miao-lang-") as tmp:
        base = Path(tmp).resolve()
        cache = base / "seed"
        module = cache / "node_modules/sample-lib/index.js"
        module.parent.mkdir(parents=True)
        module.write_text("exports.add = (x,y) => x+y;\n", encoding="utf-8")
        test_profiles.CACHE = str(cache)
        test_profiles.IDENTITY = "normal"
        for name in PROJECTS:
            if not PROFILES[name]["available"]:
                if args.require_all:
                    raise SystemExit(f"Unavailable test profile: {name}")
                print("Skipped unavailable profile", name)
                continue
            await verify(base, name)
            if name in ("python_unittest", "pytest"):
                await verify_target(base, name, False)
        if args.restricted:
            await verify_target(base, "python_unittest", True)
        assert module.read_text(encoding="utf-8") == "exports.add = (x,y) => x+y;\n"


if __name__ == "__main__":
    asyncio.run(main())
