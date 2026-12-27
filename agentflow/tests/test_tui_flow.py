"""Synthetic terminal owner flows. No IPC, native applications or real models."""
import json
import unittest

import httpx

from miao.tui import MiaoApp
from miao.tui_flow import FlowStatus, Material, NewFlow, receipt
from miao.tui_views import Details, Picker
from test_tui import click_ready, command, mounted_screen, response, until


class FlowTerminal(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.calls = []
        self.team = False
        self.run = {}
        self.app = MiaoApp("fixture", session="demo", transport=httpx.MockTransport(self.handle))

    def handle(self, req):
        path = req.url.path[4:]
        if path == "workspace":
            return response({"workspace": "E:/Samples/Private"})
        if path in ("sessions", "tools", "skills"):
            return response([])
        self.assertEqual((req.method, path), ("POST", "workflows"))
        body = json.loads(req.content)
        action = body["action"]
        if action == "list":
            return response(dict(runs=[self.run] if self.run else [], team=self.team,
                                 capabilities=["data", "browser", "visio"]))
        if action == "get":
            self.assertEqual(body, dict(action="get", id="demo"))
            return response(self.run)
        self.calls.append(body)
        if action == "start":
            self.run = dict(body, id="demo", status="running", created=1700000000, active="browser", input_names=list(body["inputs"]),
                            plan=["核对合成材料"], steps=[], files=[])
        elif action == "stop":
            self.run["status"] = "stopped"
        elif action == "resume":
            self.run["status"] = "running"
        else:
            self.fail(action)
        return response(self.run)

    async def enter(self, pilot):
        await until(lambda: self.app.workspace)
        await command(self.app, pilot, "跨应用任务")
        await until(lambda: isinstance(self.app.screen, Picker) and "跨应用" in self.app.screen.heading)
        await pilot.press("enter")
        await until(lambda: isinstance(self.app.screen, NewFlow))
        await pilot.pause()

    async def test_local_defaults_no_external_apps(self):
        async with self.app.run_test(size=(80, 24)) as p:
            await self.enter(p)
            form = self.app.screen
            self.assertTrue(form.query_one("#flow-team").disabled)
            self.assertTrue(form.query_one("#app-blender").disabled)
            form.query_one("#flow-goal").load_text("求和")
            form.query_one("#flow-limit").value = "25"
            await p.press("ctrl+s")
            self.assertIs(self.app.screen, form)
            form.query_one("#flow-limit").value = "4"
            await p.press("ctrl+s")
            await until(lambda: isinstance(self.app.screen, Details))
            self.assertIn("仅本机", str(self.app.screen.content))
            await p.click("#confirm")
            await until(lambda: isinstance(self.app.screen, FlowStatus))
            await p.pause()
            self.assertEqual(self.calls, [dict(action="start", goal="求和", inputs={}, apps=[],
                                              mode="local", allow_cloud=False, limit=4)])
            self.run.update(status="completed", files=[dict(name="结果.txt", bytes=12, sha256="a"*64, verified=True)],
                            summary="结果 [red] 字面值\x1b",
                            steps=[dict(tool="read", model="demo", status="verified", artifact="结果.txt")])
            await p.press("v")
            await until(lambda: self.app.screen.run["status"] == "completed")
            text = str(receipt(self.app.screen.run))
            for label in ("1 / 1 已核验", "结果.txt", "[red]", "核对合成材料", "a"*64):
                self.assertIn(label, text)
            self.assertNotIn("\x1b", text)
            self.assertFalse(self.app.screen.query_one("#flow-resume").display)
            await p.press("escape")
            await until(lambda: isinstance(self.app.screen, Picker))
            self.app.screen.query_one("#search").value = "求和"
            await p.pause()
            await p.press("enter")
            await until(lambda: isinstance(self.app.screen, FlowStatus))
            await p.pause()
            self.assertEqual(self.app.screen.run["id"], "demo")
            self.assertEqual(len(self.calls), 1)

    async def test_team_needs_fresh_consent_for_resume(self):
        self.team = True
        async with self.app.run_test(size=(108, 38)) as p:
            await self.enter(p)
            form = self.app.screen
            form.query_one("#flow-goal").load_text("生成合成网页")
            await p.click("#flow-add")
            await until(lambda: isinstance(self.app.screen, Material))
            self.app.screen.query_one("#flow-name").value = "../bad.txt"
            self.app.screen.query_one("#flow-text").load_text("id\n1")
            await p.press("ctrl+s")
            self.assertIsInstance(self.app.screen, Material)
            self.app.screen.query_one("#flow-name").value = "a.csv"
            await p.press("ctrl+s")
            await until(lambda: self.app.screen is form)
            await p.click("#app-browser")
            await p.click("#flow-team")
            for action in ("start", "resume"):
                owner = self.app.screen
                for accept in (False, True):
                    if action == "start":
                        await p.press("ctrl+s")
                    else:
                        await click_ready(self.app, p, owner, "#flow-resume")
                    dialog = await mounted_screen(self.app, Details)
                    body = str(dialog.content)
                    for name in ("Kimi", "OpenAI", "浏览器", "生成合成网页", "a.csv"):
                        self.assertIn(name, body)
                    self.assertEqual(len(self.calls), 0 if action == "start" else 2)
                    if accept:
                        await click_ready(self.app, p, dialog, "#confirm")
                    else:
                        await p.press("escape")
                        await until(lambda: self.app.screen is owner)
                        self.assertEqual(len(self.calls), 0 if action == "start" else 2)
                await until(lambda: isinstance(self.app.screen, FlowStatus) and self.app.screen.run["status"] == "running")
                await p.pause()
                if action == "start":
                    await p.click("#flow-stop")
                    await until(lambda: isinstance(self.app.screen, FlowStatus) and self.app.screen.run["status"] == "stopped")
                    await p.pause()
            self.assertEqual(self.calls, [
                dict(action="start", goal="生成合成网页", inputs={"a.csv": "id\n1"}, apps=["browser"],
                     mode="team", allow_cloud=True, limit=16),
                dict(action="stop", id="demo"), dict(action="resume", id="demo", allow_cloud=True)])
