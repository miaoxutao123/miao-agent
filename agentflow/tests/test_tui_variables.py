"""Offline owner API, synthetic placeholders only."""
import json
import os
import time
from pathlib import Path
import unittest

import httpx

from miao.tui import MiaoApp
from miao.tui_variables import SecretReview
from miao.tui_views import Details, Picker
from miao.tui_workspace import review_text
from test_tui import command, response, until


class SecretTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.draft = "AnySearch API key = fixture-placeholder-123456789"
        self.first = {"index": 0, "kind": "API Key", "name": "ANYSEARCH_API_KEY", "existing": []}
        self.second = {"index": 1, "kind": "Token", "name": "SERVICE_TOKEN", "existing": ["project"]}
        self.items = [{"name": "SERVICE_TOKEN", "scope": "project", "ref": "{{secret:project:SERVICE_TOKEN}}"}]
        self.matches = [self.first]
        self.inspections, self.posts, self.forgotten = [], [], []
        self.app = MiaoApp("offline", session="sample", transport=httpx.MockTransport(self.handle))

    def handle(self, req):
        path = req.url.path[4:]
        self.assertEqual(req.headers["Authorization"], "Bearer offline")
        if path == "workspace":
            return response({"workspace": "D:/Samples/Studio"})
        if path in ("sessions", "runs/r/events", "tools", "skills"):
            return response([])
        if path == "variables/inspect":
            self.assertEqual(req.url.params["session"], "sample")
            self.inspections.append(json.loads(req.content))
            if self.matches is None:
                return response({"error": self.draft}, 409)
            return response({"matches": self.matches})
        if path == "variables":
            self.assertEqual(req.url.params["session"], "sample")
            return response({"items": self.items})
        if path == "variables/forget":
            self.forgotten.append(json.loads(req.content))
            return response({"forgotten": True})
        if path == "sessions/sample/messages":
            self.posts.append(json.loads(req.content))
            if getattr(self, "lost_ack", False):
                self.lost_ack = False
                self.first["existing"] = ["project"]
                raise httpx.ReadError("lost receipt")
            return response({"id": "r", "state": "completed", "text": "已保存"}, 202)
        if path == "runs/r":
            return response({"id": "r", "state": "completed", "text": "已保存"})
        self.fail(path)

    def shot(self, name):
        svg = self.app.export_screenshot(title="Miao · AgentFlow")
        self.assertFalse("fixture-placeholder" in svg)
        if folder := os.environ.get("MIAO_TUI_SHOTS"):
            Path(folder, name+".svg").write_text(svg, "utf-8")

    async def start(self, pilot):
        await until(lambda: self.app.workspace)
        self.app.prompt.text = self.draft
        self.app.action_send()
        self.app.action_send()
        await until(lambda: isinstance(self.app.screen, SecretReview))
        await pilot.pause()

    async def test_cancel_direct_and_confirm(self):
        app = self.app
        async with app.run_test(size=(110, 31)) as pilot:
            await self.start(pilot)
            self.assertFalse(app.prompt.display)
            self.assertEqual(self.inspections, [{"text": self.draft}])
            self.shot("tui-variables-review")
            await pilot.press("escape")
            await until(lambda: not app.sending)
            self.assertTrue(app.prompt.text == self.draft)
            self.assertFalse(self.posts)
            for confirm in (False, True):
                await self.start(pilot)
                await pilot.click("#secret-direct")
                await pilot.press("f10")
                await until(lambda: isinstance(app.screen, Details))
                self.assertFalse(self.posts)
                await pilot.pause()
                self.shot("tui-variables-direct-warning")
                if confirm:
                    await pilot.click("#confirm")
                else:
                    await pilot.press("escape")
                await until(lambda: not app.sending)
            self.assertEqual(len(self.posts), 1)
            self.assertEqual(self.posts[0]["secret_choices"], [{"index": 0, "scope": "direct"}])
            self.assertTrue(self.posts[0]["direct_confirmed"])
            self.assertEqual(app.prompt.text, "")

    async def test_scopes_collision_and_rename(self):
        self.matches.append(self.second)
        app = self.app
        async with app.run_test(size=(100, 30)) as pilot:
            await self.start(pilot)
            app.screen.query_one("#secret-name").value = "service_token"
            await pilot.pause()
            self.assertTrue(app.screen.query_one("#secret-accept").disabled)
            await pilot.click("#secret-replace")
            await pilot.click("#secret-agent")
            app.screen.query_one("#secret-name").value = "search_key"
            await pilot.press("f10")
            await until(lambda: isinstance(app.screen, SecretReview) and app.screen.match["index"] == 1)
            await pilot.pause()
            self.assertTrue(app.screen.query_one("#secret-accept").disabled)
            await pilot.click("#secret-replace")
            await pilot.press("f10")
            await until(lambda: not app.sending)
            self.assertEqual(self.posts[0]["secret_choices"], [
                {"index": 0, "scope": "agent", "name": "SEARCH_KEY"},
                {"index": 1, "scope": "project", "name": "SERVICE_TOKEN", "replace": True}])
            self.assertNotIn("direct_confirmed", self.posts[0])

    async def test_failure_blocks_then_temporary(self):
        app = self.app
        async with app.run_test() as pilot:
            await until(lambda: app.workspace)
            app.prompt.text = self.draft
            for invalid in [None, {}, [{"kind": "API Key"}]]:
                self.matches = invalid
                await pilot.press("f10")
                await until(lambda: not app.sending)
                self.assertTrue(app.prompt.text == self.draft)
                self.assertFalse(self.posts)
            self.matches = [self.first]
            await self.start(pilot)
            await pilot.click("#secret-temporary")
            await pilot.press("f10")
            await until(lambda: not app.sending)
            self.assertEqual(self.posts[0]["secret_choices"], [
                {"index": 0, "scope": "temporary", "name": "ANYSEARCH_API_KEY"}])

    async def test_manage_requires_confirmation(self):
        app = self.app
        async with app.run_test() as pilot:
            await until(lambda: app.workspace)
            await command(app, pilot, "变量管理")
            await until(lambda: isinstance(app.screen, Picker) and "变量管理" in app.screen.heading)
            await pilot.press("enter")
            await until(lambda: isinstance(app.screen, Details))
            self.assertFalse(self.forgotten)
            await pilot.click("#confirm")
            await until(lambda: self.forgotten)
            self.assertEqual(self.forgotten, [{"scope": "project", "name": "SERVICE_TOKEN", "session": "sample"}])

    async def test_retry_after_store_reuses_message_id(self):
        self.lost_ack = True
        app = self.app
        async with app.run_test() as pilot:
            await self.start(pilot)
            await pilot.press("f10")
            await until(lambda: not app.sending)
            self.assertTrue(app.prompt.text == self.draft)
            await self.start(pilot)
            self.assertTrue(app.screen.query_one("#secret-accept").disabled)
            await pilot.click("#secret-replace")
            await pilot.press("f10")
            await until(lambda: not app.sending)
            self.assertEqual(len(self.posts), 2)
            self.assertEqual(self.posts[0]["message_id"], self.posts[1]["message_id"])
            self.assertNotIn("replace", self.posts[0]["secret_choices"][0])
            self.assertTrue(self.posts[1]["secret_choices"][0]["replace"])
            self.assertFalse(app.outbox)

    async def test_variable_approval(self):
        app = self.app
        ref = "{{secret:project:ANYSEARCH_API_KEY}}"
        origin = "https://api.anysearch.com/mcp"
        query = "Python 标准库 tomllib 使用示例"
        binding = dict(ref=ref, origin=origin, service="ANYSEARCH_API_KEY", revision="e41277ec98fe63b1",
                       headers={"Authorization": "private-fixture"}, value="private-fixture")
        body = dict(name="variable_request", arguments=dict(ref=ref, query=query), binding=binding)
        pending = dict(id="op1", fingerprint="abc123", expires=int(time.time())+300, body=body)
        async with app.run_test(size=(110, 30)) as pilot:
            await until(lambda: app.workspace)
            app.select_run(dict(id="r", state="waiting", pending=pending))
            app.paint()
            await pilot.pause()
            banner = str(app.home.query_one("#proposal").content)
            report = str(review_text(app.run_view, [], None))
            await pilot.press("f7")
            detail = str(app.screen.query_one("#details").content)
            for value in (origin, ref, query):
                for surface in (banner, report, detail):
                    self.assertIn(value, surface)
            self.assertIn("宿主将取出密钥", detail)
            self.assertIn("仅批准本次调用", detail)
            self.assertNotIn("private-fixture", detail+report+banner)
            self.shot("tui-variables-approval")
            await pilot.press("d")
            self.assertNotIn("private-fixture", str(app.screen.query_one("#details").content))
