"""Workspace study is an explicit, read-only snapshot, never a polling worker."""
import asyncio
import unittest

import httpx

from miao.delivery import validate as validate_delivery
from miao.tui import MiaoApp
from miao.tui_study import ProjectStudy
from miao.tui_views import Details
from test_tui import command, response, until


def study():
    return {
        "snapshot": "e0458438ea018132",
        "summary": dict(files=56, lines=4000, tasks=3, leaves=18, ready=1, completed=1, failed=1, cycles=0, depth=3),
        "tasks": [
            dict(id="M001", path="src/基础/core.c", lines=500, leaves=2, depends_on=[], status="completed",
                 model="qwen4", reason="完成基础转换"),
            dict(id="M002", path="extensions/table.c", lines=1500, leaves=6, depends_on=["M001"], status="failed",
                 model="worker-b", reason="需处理跨模块调用"),
            dict(id="M003", path="src/inlines.c", lines=2000, leaves=10, depends_on=["M001"], status="ready",
                 model="qwen4", reason="独立任务")
        ],
        "memory": dict(project=1, module=3, file=56, decision=2),
        "semantic": dict(suite="markdown", total=207, passed=206, failed=1, properties=15,
                         smallest="[bold]a\x1b[0m[/bold]")
    }


def delivery():
    return {
        "state": "failed", "revision": 2, "total": 3, "passed": 1, "attempts": 3, "repairs": 1,
        "checks": 28, "differences": 1, "target": "python-parser", "commit": "", "history": [],
        "tasks": [
            dict(id="source_lines", path="source_lines.py", status="passed", model="qwen4",
                 depends_on=[], attempts=1, checks=20, diagnostic="", sha256="a" * 64),
            dict(id="source_parser", path="source_parser.py", status="failed", model="qwen4",
                 depends_on=["source_lines"], attempts=2, checks=8, diagnostic="[bold]偏移[/bold]\x1b[0m\n期望 8，得到 6"),
            dict(id="source_ast", path="source_ast.py", status="pending", model="qwen4",
                 depends_on=["source_parser"], attempts=0, checks=0, diagnostic="")
        ]
    }


class StudyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.reads = 0
        self.gate = asyncio.Event()
        self.gate.set()
        self.snapshot = study()
        self.app = MiaoApp("offline", transport=httpx.MockTransport(self.handle))

    async def handle(self, req):
        self.assertEqual(req.method, "GET")
        path = req.url.path[4:]
        if path == "workspace":
            return response({"workspace": "/example"})
        if path in ("sessions", "skills", "tools"):
            return response([])
        self.assertEqual(path, "project/study")
        self.assertEqual(req.url.query, b"")
        self.assertEqual(req.extensions["timeout"]["read"], 180)
        self.reads += 1
        await self.gate.wait()
        if self.snapshot is None:
            return response({"error": "项目忙"}, 409)
        return response(self.snapshot)

    async def test_plain_error_does_not_terminate_workspace_worker(self):
        app = self.app
        async with app.run_test() as pilot:
            await until(lambda: app.connected)
            async with httpx.AsyncClient(base_url="http://test/", transport=httpx.MockTransport(
                    lambda req: httpx.Response(500, text="Internal Server Error"))) as client:
                old, app.http = app.http, client
                try:
                    self.assertIsNone(await app.request("workspace", quiet=True))
                finally:
                    app.http = old
            self.assertEqual((await app.request("workspace"))["workspace"], "/example")

    async def test_select_filter_and_evidence(self):
        app = self.app
        async with app.run_test(size=(80, 24)) as pilot:
            await until(lambda: app.connected)
            self.assertEqual(self.reads, 0)
            await command(app, pilot, "项目分析")
            await until(lambda: isinstance(app.screen, ProjectStudy) and app.screen.data)
            panel = app.screen
            self.assertTrue(panel.query_one("#study-body").has_class("narrow"))
            self.assertGreater(panel.query_one("#study-list").size.height, 0)
            self.assertGreater(panel.query_one("#study-detail").size.height, 0)
            self.assertIn("M002、M003", str(panel.query_one("#study-view").content))
            await pilot.press("down")
            self.assertEqual(panel.current, "M002")
            await pilot.press("enter")
            self.assertIsInstance(app.screen, Details)
            detail = str(app.screen.query_one("#details").content)
            for label in ("M002", "M001", "worker-b", "需处理跨模块调用", "extensions/table.c"):
                self.assertIn(label, detail)
            await pilot.press("escape", "alt+f")
            self.assertEqual([r["id"] for r in panel.rows], ["M003"])
            await pilot.press("alt+f")
            self.assertEqual([r["id"] for r in panel.rows], ["M002"])
            panel.query_one("#study-search").value = "unrelated"
            await until(lambda: not panel.rows)
            panel.query_one("#study-search").value = "TABLE"
            await until(lambda: panel.current == "M002")
            await pilot.resize_terminal(132, 40)
            await until(lambda: not panel.query_one("#study-body").has_class("narrow"))
            await pilot.press("alt+v")
            report = str(app.screen.query_one("#details").content)
            for fragment in ("项目 1  模块 3  文件 56  决策 2", "markdown", "通过 206/207", "属性 15", "[bold]a"):
                self.assertIn(fragment, report)
            self.assertNotIn("\x1b", report)
            await pilot.press("escape", "escape")
            self.assertIs(app.screen, app.home)
            self.assertEqual(self.reads, 1)

    async def test_refresh_keeps_previous_snapshot_and_allows_empty_results(self):
        app = self.app
        async with app.run_test() as pilot:
            await command(app, pilot, "项目分析")
            await until(lambda: isinstance(app.screen, ProjectStudy) and app.screen.data)
            panel = app.screen
            self.snapshot = None
            await pilot.press("f5")
            await until(lambda: "仍显示上次快照" in str(panel.query_one("#study-state").content))
            self.assertEqual(len(panel.rows), 3)
            self.snapshot = study() | {"tasks": [], "semantic": None}
            await pilot.press("f5")
            await until(lambda: panel.data["semantic"] is None)
            self.assertEqual(self.reads, 3)
            self.assertEqual(panel.rows, [])
            await pilot.press("alt+v")
            self.assertIn("暂无验证快照", str(app.screen.query_one("#details").content))

    async def test_delivery_filters_retries_and_merge(self):
        d = self.snapshot["delivery"] = delivery()
        validate_delivery(d)
        app = self.app
        async with app.run_test(size=(80, 24)) as pilot:
            await command(app, pilot, "项目分析")
            await until(lambda: isinstance(app.screen, ProjectStudy) and app.screen.data)
            panel = app.screen
            await pilot.press("alt+d")
            self.assertEqual(panel.current, "source_parser")
            self.assertIn("行为差异 1 项", str(panel.query_one("#study-info").content))
            svg = app.export_screenshot()
            for label in ("递归编码", "source_parser", "Alt+V", "Alt+D"):
                self.assertIn(label, svg)
            await pilot.press("enter")
            text = str(app.screen.query_one("#details").content)
            for label in ("source_lines", "source_ast", "尝试 2 次", "失败诊断", "[bold]偏移", "python-parser", "尚无提交"):
                self.assertIn(label, text)
            self.assertNotIn("\x1b", text)
            await pilot.press("escape", "alt+f", "alt+f")
            self.assertEqual(panel.mode, "retry")
            self.assertEqual([item["id"] for item in panel.rows], ["source_parser"])
            self.assertEqual(self.reads, 1)
            d.update(state="running", revision=3)
            await pilot.press("f5")
            self.assertIn("进行中", str(panel.query_one("#study-info").content))
            d.update(state="merged", revision=4, passed=3, attempts=5, checks=34, repairs=2, differences=0,
                     commit="c72aa75dd9f1b8fa15ac180f001fc50db4b78ab2")
            d["tasks"][1].update(attempts=3, status="passed", sha256="b" * 64)
            d["tasks"][2].update(attempts=1, status="passed", checks=6, sha256="c" * 64)
            validate_delivery(d)
            await pilot.resize_terminal(146, 42)
            await pilot.press("f5")
            self.assertIn("重试后通过", str(panel.query_one("#study-view").content))
            await pilot.press("alt+v")
            text = str(app.screen.query_one("#details").content)
            for label in ("已合并", "通过 3/3", "修复 2 次", "行为差异 0 项", d["commit"]):
                self.assertIn(label, text)
            await pilot.press("escape", "alt+d")
            self.assertEqual(panel.current, "M001")
            await pilot.press("alt+d")
            self.snapshot["delivery"] = None
            await pilot.press("f5")
            self.assertFalse(panel.coding)
            self.assertEqual(panel.current, "M001")
            self.assertTrue(panel.query_one("#toggle_delivery").disabled)
            self.assertEqual(self.reads, 4)

    async def test_slow_study_keeps_screen_renderable(self):
        # Let Textual finish a full paint while the server is still working.
        # Widget.loading creates a screen cover and must not be a request flag.
        self.gate.clear()
        app = self.app
        async with app.run_test(size=(146, 42)) as pilot:
            await command(app, pilot, "项目分析")
            await until(lambda: self.reads == 1)
            await pilot.pause(.2)
            self.assertIn("正在复查项目", app.export_screenshot())
            app.paint()  # Main-session polling may refresh the background while the study is open.
            await pilot.pause()
            self.gate.set()
            await until(lambda: app.screen.data)
            await pilot.pause()
            svg = app.export_screenshot(title="MiaoAgent 0.16 · Go")
            for label in ("项目分析", "M001", "qwen4", "extensions/table.c"):
                self.assertIn(label, svg)

    async def test_close_while_pending(self):
        self.gate.clear()
        app = self.app
        async with app.run_test() as pilot:
            await command(app, pilot, "项目分析")
            await until(lambda: self.reads == 1)
            await pilot.press("f5", "f5", "escape")
            self.gate.set()
            await pilot.pause()
            self.assertIs(app.screen, app.home)
            self.assertEqual(self.reads, 1)
