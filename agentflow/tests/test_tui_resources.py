"""Offline TUI workflows against synthetic owner API responses."""
import json
import os
from pathlib import Path
import unittest

import httpx

from miao.tui import MiaoApp
from miao.tui_views import Details, Picker, approval_text
from miao.tui_resources import LibrarySearch
from test_tui import command, response, until


class Resources(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enabled = False
        self.app = MiaoApp("fixture", session="test", transport=httpx.MockTransport(self.handle))

    def handle(self, req):
        path = req.url.path[4:]
        if path == "workspace":
            return response({"workspace":"D:/Samples/CoastalLab"})
        if path in ("sessions", "tools", "skills"):
            return response([])
        if path == "variables/inspect":
            return response({"matches":[]})
        if path == "capabilities":
            if req.method == "POST":
                self.assertEqual(json.loads(req.content), {"action":"enable", "id":"skill:source-review"})
                self.enabled = True
            return response({"items":[dict(id="skill:source-review", kind="skill", name="来源核对",
                enabled=self.enabled, trusted=True, description="对照多份资料，区分共同事实、相互冲突和缺失证据。")],
                "services":[]})
        if path == "media":
            return response(dict(gpu=dict(available=True,name="示例 GPU",free_mib=4096,total_mib=8192),
                assets=[{"id":"a"}],jobs=[dict(id="job1",adapter="pattern.v1",state="completed", progress=100)],
                adapters=[dict(id="pattern.v1",label="程序绘图 · 远山",available=True)]))
        if path == "library":
            body = json.loads(req.content)
            if body["action"] == "search":
                self.assertEqual(body["q"],"盐雾")
                return response(dict(total=1,items=[dict(id="d",branch="branch2",branches=2,title="野外记录",
                    source="chatgpt", snippet="清理盐雾")]))
            self.assertEqual(body["branch"],"branch2")
            return response(dict(total=1,excerpts=[dict(index=1,role="assistant",text="大风后清理盐雾。")]))
        self.fail(path)

    def shot(self, name):
        if folder := os.environ.get("MIAO_TUI_SHOTS"):
            Path(folder, name+".svg").write_text(self.app.export_screenshot(title="Miao · AgentFlow"), "utf-8")

    async def test_owner_resources(self):
        app = self.app
        async with app.run_test(size=(112, 31)) as pilot:
            await until(lambda: app.workspace)
            await command(app, pilot, "能力管理")
            await until(lambda: isinstance(app.screen,Picker) and "能力管理" in app.screen.heading)
            await pilot.press("enter")
            await until(lambda: isinstance(app.screen,Details))
            await pilot.pause()
            self.shot("tui-capabilities")
            self.assertFalse(self.enabled)
            await pilot.click("#confirm")
            await until(lambda: self.enabled and isinstance(app.screen,Picker))
            await pilot.press("escape")
            await command(app, pilot, "媒体工作台")
            await until(lambda: isinstance(app.screen,Details))
            await pilot.pause()
            self.shot("tui-media")
            self.assertIn("4096 / 8192",str(app.screen.content))
            self.assertIn("远山",str(app.screen.content))
            await pilot.press("escape")
            await command(app, pilot, "会话知识库")
            await until(lambda: isinstance(app.screen,LibrarySearch))
            app.screen.query_one("#library-query").value="盐雾"
            await pilot.press("enter")
            await until(lambda: isinstance(app.screen,Picker))
            await pilot.press("enter")
            await until(lambda: isinstance(app.screen,Details))
            await pilot.pause()
            self.shot("tui-library")
            self.assertIn("大风后清理盐雾",str(app.screen.content))
            self.assertIn("branch2",str(app.screen.content))

    def test_media_permission(self):
        details = str(approval_text(dict(id="op",fingerprint="123",
            body=dict(name="create_landscape",arguments={"prompt":"日出与雾松"}))))
        for text in ("本机 Qwen4","仅批准本次生成","日出与雾松","媒体工作台"):
            self.assertIn(text,details)
