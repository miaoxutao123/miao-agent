"""Run just LiveLanguageTests via scripts/lsp_check.py to require real servers."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from miao.lsp import LanguageServices
from miao.lsp_projects import project_files
from miao.lsp_transport import environment, uri_path
from miao.project_index import ProjectIndex
from miao.store import Conflict


class Workspace(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "带 空格"
        self.root.mkdir()
        self.index = ProjectIndex(self.root)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, "utf-8")
        return path


class LanguageTests(Workspace):
    async def test_slow_review_diagnostics_get_the_full_request_deadline(self):
        self.write("quota.py", "def quota() -> int: return '317'")
        client = LanguageServices(commands={"py": ["fixture"]})
        self.addAsyncCleanup(client.close)
        timeout = asyncio.timeout

        async def slow(path):
            await asyncio.sleep(.10)
            return [{"path": path, "severity": "error"}]

        # Scale the normal deadlines down to keep this cold-start regression fast.
        with patch("miao.lsp.asyncio.timeout", side_effect=lambda seconds: timeout(seconds / 70 if seconds else None)), \
                patch("miao.lsp.Session.sync", new_callable=AsyncMock), \
                patch("miao.lsp.Session.diagnostics", side_effect=slow):
            checked = []
            rows = await client.diagnostics(self.index, ["quota.py"], checked=checked)
        self.assertEqual(checked, ["quota.py"])
        self.assertEqual(rows[0]["severity"], "error")

    def test_project_settings_are_data_only(self):
        self.write("app.py", "x = 1")
        self.write("pkg/lib.py", "f = 1")
        self.write("pyrightconfig.json", json.dumps({"extraPaths": ["pkg", "D:/other", "../secret", "/outside"],
                   "stubPath": "D:/secret", "venvPath": "../venv", "extends": "../other.json"}))
        self.write("tsconfig.json", json.dumps({"extends": "../unsafe", "compilerOptions": {
            "paths": {"@safe/*": ["pkg/*"], "oops/*": ["//share/*", "../unsafe/*", "C:\\bad\\*"]},
            "plugins": [{"name": "unsafe"}], "typeRoots": ["D:/external"]}}))
        self.write("go.mod", "module example.org/safe\nreplace dangerous => ../outside\n")
        self.write(".ignore", "tsconfig.base.json\n")
        self.write("tsconfig.base.json", "ignored")
        manifests = {}
        docs = self.index.documents(["app.py"], manifests=manifests)["py"]
        self.assertNotIn("tsconfig.base.json", manifests)
        self.assertEqual(set(docs), {"app.py", "pkg/lib.py"})
        py = json.loads(project_files("py", docs, manifests)["pyrightconfig.json"])
        self.assertEqual(py, {"typeCheckingMode": "basic", "extraPaths": ["pkg"]})
        ts = json.loads(project_files("js", {}, manifests)["tsconfig.json"])["compilerOptions"]
        self.assertEqual(ts["paths"], {"@safe/*": ["pkg/*"]})
        self.assertNotIn("plugins", ts)
        self.assertNotIn("typeRoots", ts)
        go = project_files("go", {}, manifests)["go.mod"]
        self.assertIn("example.org/safe", go)
        self.assertNotIn("replace", go)

    async def test_fallback_and_scope(self):
        client = LanguageServices(commands={})
        self.addAsyncCleanup(client.close)
        self.write("api.py", "from lib import price\nprint(price(2))")
        self.write("lib.py", "def price(n): return n")
        self.write("foreign.js", "function price(n) { return n }")
        self.write("secrets.py", "private = 1")
        self.write("local.py", "private = 2")
        self.write(".gitignore", "local.py")
        for path in ("local.py", "secrets.py", "../api.py", str(self.root / "api.py")):
            with self.assertRaises(Conflict):
                await client.query(self.index, path)
        for line, col in ((0, 1), (1, 0), (3, 1), (1, 500)):
            with self.assertRaises(Conflict):
                await client.query(self.index, "api.py", line, col)
        info = await client.query(self.index, "api.py", 2, 7)
        self.assertFalse(info["available"])
        self.assertFalse(info["diagnostics_ready"])
        self.assertEqual([d["path"] for d in info["definitions"]], ["lib.py"])
        self.assertEqual(info["references"][-1]["path"], "api.py")
        checked = []
        self.assertFalse(await client.diagnostics(self.index, ["local.py", "lib.py"], checked=checked))
        self.assertFalse(checked)
        client.commands["py"] = [str(self.root / "missing.exe")]
        self.assertFalse((await client.query(self.index, "lib.py", 1, 5))["available"])
        self.assertFalse(client.sessions)

    def test_paths_and_environment(self):
        path = self.root / "额外#%20.py"
        self.assertEqual(uri_path(path.as_uri().replace(":", "%3A").replace("file%3A", "file:")), path)
        self.assertIsNone(uri_path("file://network/file.py"))
        self.assertIsNone(uri_path("https://host/x.py"))
        env = environment(["/bin/program"], self.root)
        self.assertNotIn("MIAO_DAEMON_TOKEN", env)
        self.assertNotIn("NODE_OPTIONS", env)
        self.assertNotIn("PYTHONPATH", env)
        self.assertEqual(env["HOME"], str(self.root))


class LiveLanguageTests(Workspace):
    def setUp(self):
        super().setUp()
        self.client = LanguageServices()
        self.addAsyncCleanup(self.client.close)
        if not {"py", "js"} <= self.client.commands.keys():
            if os.getenv("MIAO_REQUIRE_LSP"):
                self.fail("Install the bundled language servers and Node first")
            self.skipTest("optional language servers unavailable")

    async def check_cross_module(self, server, ext, library, use, fix, resolved):
        src = self.write("maths." + ext, library)
        caller = self.write("api." + ext, use)
        self.write("credentials." + ext, "SHOULD_NOT_BE_READ = 1")
        col = use.splitlines()[1].index("price") + 1
        here = await self.client.query(self.index, caller.name, 2, col)
        self.assertTrue(here["available"], here)
        self.assertEqual(here["server"], server)
        self.assertEqual(here["definitions"][0]["path"], src.name)
        self.assertIn("price", here["hover"])
        self.assertTrue(here["diagnostics_ready"])
        self.assertTrue(any(d["severity"] == "error" and d["line"] == 2 for d in here["diagnostics"]), here)
        session = next(iter(self.client.sessions.values()))
        self.assertFalse((session.root / ("credentials." + ext)).exists())
        there = await self.client.query(self.index, src.name, 1, library.index("price") + 1)
        self.assertIn((caller.name, 2, col, col + 5),
                      [(p["path"], p["line"], p["column"], p["end_column"]) for p in there["references"]])
        self.write(src.name, fix)
        checked = []
        rows = await self.client.diagnostics(self.index, [src.name, caller.name, src.name, "absent"], checked=checked)
        self.assertEqual(checked, [src.name, caller.name])
        self.assertFalse([r for r in rows if r["severity"] == "error"], rows)
        updated = await self.client.query(self.index, caller.name, 2, col)
        self.assertIn(resolved, updated["hover"])
        self.assertIs(session, next(iter(self.client.sessions.values())))
        await self.client.close(self.root)
        self.assertIsNotNone(session.peer.proc.returncode)
        self.assertFalse(session.root.exists())

    async def test_python(self):
        await self.check_cross_module("pyright", "py",
            "def price(x: int) -> int:\n    return x\n",
            "from maths import price\nlabel = '😀'; result: str = price(2)\n",
            "def price(x: int) -> str:\n    return str(x)\n", "-> str")

    async def test_python_import_roots_and_external_stubs(self):
        self.write("pyproject.toml", '[tool.pyright]\nextraPaths=["packages/core/lib"]\nstubPath="stubs"')
        self.write("packages/core/lib/shop/calc.py", "def price() -> int: return 2")
        self.write("packages/utils/src/util.py", "def cost() -> int: return 4")
        self.write("stubs/vendor.pyi", "def amount() -> int: ...")
        body = ("from shop.calc import price\nfrom vendor import amount\nfrom util import cost\n"
                "x: str = price() + amount() + cost()")
        file = "apps/ui/app.py"
        self.write(file, body)
        for word, path in [("price", "packages/core/lib/shop/calc.py"), ("amount", "stubs/vendor.pyi"),
                           ("cost", "packages/utils/src/util.py")]:
            result = await self.client.query(self.index, file, 4, body.splitlines()[3].index(word) + 1)
            self.assertEqual(result["definitions"][0]["path"], path)
            self.assertIn("-> int", result["hover"])
            self.assertEqual([r["code"] for r in result["diagnostics"] if r["severity"] == "error"],
                             ["reportAssignmentType"])

    async def test_ts_alias_and_ambient_types(self):
        self.write("tsconfig.base.json", '{"compilerOptions":{"paths":{"@core/*":["packages/core/*"]}}}')
        self.write("tsconfig.json", '{"extends":"./tsconfig.base.json"}')
        self.write("packages/core/calc.ts", "export function price(): number {return 2}")
        self.write("typings/vendor.d.ts", 'declare module "vendor" {export function amount(): number;}')
        file = "apps/ui/app.ts"
        body = ("import {price} from '@core/calc'\nimport {amount} from 'vendor'\n"
                "const x: string = price() + amount()")
        self.write(file, body)
        for word, path in [("price", "packages/core/calc.ts"), ("amount", "typings/vendor.d.ts")]:
            result = await self.client.query(self.index, file, 3, body.splitlines()[2].index(word) + 1)
            self.assertEqual(result["definitions"][0]["path"], path)
            self.assertIn("number", result["hover"])
            self.assertEqual([r["code"] for r in result["diagnostics"] if r["severity"] == "error"], [2322])
        self.write("tsconfig.json", "{}")
        result = await self.client.query(self.index, file, 3, body.splitlines()[2].index("price") + 1)
        self.assertTrue(any(r["code"] == 2307 for r in result["diagnostics"]), result)

    async def test_typescript(self):
        await self.check_cross_module("typescript-language-server", "ts",
            "export function price(x: number): number { return x }\n",
            "import {price} from './maths'\nconst label = '😀'; const result: string = price(2)\n",
            "export function price(x: number): string { return String(x) }\n", "): string")

    async def test_javascript(self):
        await self.check_cross_module("typescript-language-server", "js",
            "export function price() { return 12 }\n",
            "import {price} from './maths'\nconst label = '😀'; const result = price().toUpperCase()\n",
            "export function price() { return 'text' }\n", "): string")

    async def test_syntax_and_ignored_files(self):
        f = self.write("中文 #号.py", "def broken(")
        checked = []
        rows = await self.client.diagnostics(self.index, [f.name], checked=checked)
        self.assertEqual(checked, [f.name])
        self.assertTrue(any(r["severity"] == "error" for r in rows), rows)
        self.write(f.name, "x = 1\n")
        other = self.write("b.py", "b = 1\n")
        checked = []
        self.assertFalse(await self.client.diagnostics(self.index, [f.name, other.name], checked=checked))
        self.assertEqual(checked, [f.name, other.name])
        self.write(".gitignore", "b.py\n")
        await self.client.query(self.index, f.name, 1, 1)
        session = next(iter(self.client.sessions.values()))
        self.assertFalse((session.root / other.name).exists())
        with self.assertRaises(Conflict):
            await self.client.query(self.index, other.name)

    async def test_independent_worktrees(self):
        self.write("same.py", "x: int = 'bad'\n")
        second = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (second / "same.py").write_text("x: str = 'good'\n", "utf-8")
        a, b = await asyncio.gather(self.client.query(self.index, "same.py"),
                                    self.client.query(ProjectIndex(second), "same.py"))
        self.assertTrue(a["diagnostics"])
        self.assertTrue(b["diagnostics_ready"])
        self.assertFalse(b["diagnostics"])
        await self.client.close(second)
        self.assertEqual(len(self.client.sessions), 1)


class NativeLanguageTests(Workspace):
    async def verify(self, group, library, initial, fixed, caller, body, symbol, expected):
        client = LanguageServices()
        self.addAsyncCleanup(client.close)
        if group not in client.commands:
            if os.getenv("MIAO_REQUIRE_NATIVE_LSP"):
                self.fail("set MIAO_GOPLS and MIAO_RUST_ANALYZER to real executable paths")
            self.skipTest("optional language server unavailable")
        self.write(library, initial)
        self.write(caller, body)
        line = len(body.splitlines())
        col = body.splitlines()[-1].index(symbol) + 1
        result = await client.query(self.index, caller, line, col)
        self.assertTrue(result["available"], result)
        self.assertEqual(result["definitions"][0]["path"], library)
        self.assertIn(symbol, result["hover"])
        self.assertTrue(any(d["severity"] == "error" and d["line"] == line for d in result["diagnostics"]), result)
        self.write(library, fixed)
        checked = []
        rows = await client.diagnostics(self.index, [caller], checked=checked)
        self.assertEqual(checked, [caller])
        self.assertFalse([r for r in rows if r["severity"] == "error"], rows)
        info = await client.query(self.index, library, len(fixed.splitlines()), fixed.splitlines()[-1].index(symbol) + 1)
        self.assertIn(expected, info["hover"])
        self.assertIn((caller, line, col), [(r["path"], r["line"], r["column"]) for r in info["references"]])

    async def test_go(self):
        self.write("go.mod", "module example.org/shop\ngo 1.22\n")
        await self.verify("go", "maths/price.go", "package maths\nfunc Price() int { return 2 }\n",
                          'package maths\nfunc Price() string { return "2" }\n', "main.go",
                          'package main\nimport "example.org/shop/maths"\nvar expected string = maths.Price()\n',
                          "Price", "string")

    async def test_rust(self):
        self.write("build.rs", 'compile_error!("do not run");')
        self.write("Cargo.toml", '[package]\nname = "example"\nbuild = "build.rs"')
        await self.verify("rs", "src/maths.rs", "pub fn price() -> i32 { 2 }\n", "pub fn price() -> bool { true }\n",
                          "src/main.rs", "mod maths;\nfn main() { let expected: bool = maths::price(); }\n",
                          "price", "bool")
