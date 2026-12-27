"""Owner-only gateway settings, with a synthetic local transport."""
import asyncio
import json
import os
import unittest
from unittest.mock import patch

import httpx
from textual.widgets import Checkbox, Static
from miao.tui import MiaoApp
from miao.tui_setup import ModelSetup, setup
from miao.tui_views import Picker, Details


from test_tui import click_ready, mounted_screen, until


PROFILE = dict(alias="local", base_url="https://example.invalid/v1", protocol="openai_chat",
               model="example-chat", tools=True, vision=False, proxy="", window_tokens=65536,
               max_inflight=1, has_key=True)


class SetupTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls = []
        self.writes = []
        self.gate = asyncio.Event()
        self.active = "local"
        self.saved = {"local": PROFILE}

        async def daemon(req):
            if req.method != "GET":
                self.writes.append(req.url.path)
            if req.url.path.endswith("/workspace"):
                return httpx.Response(200, json={"workspace": "demo", "demo": True, "demo_reason": "explicit"})
            return httpx.Response(200, json=[])

        async def gateway(req):
            self.calls.append(json.loads(json.dumps(req)))
            action = req["action"]
            added = []
            if action == "list":
                await self.gate.wait()
            elif action in ("save", "add_models"):
                p = req["profile"].copy()
                if action == "add_models":
                    self.assertEqual(req["models"], [p["model"]])
                    p["alias"] = p["model"]
                    added.append(p["alias"])
                p["has_key"] = bool(p.pop("api_key", self.saved.get(p["alias"], {}).get("has_key")))
                self.saved[p["alias"]] = p
                if req.get("activate"):
                    self.active = p["alias"]
            elif action == "activate":
                self.active = req["alias"]
            elif action == "disable":
                self.active = ""
            elif action == "delete":
                self.saved.pop(req["alias"])
            return dict(ok=True, message="成功", active=self.active, profiles=list(self.saved.values()),
                        added=added, models=["found"], protocol="openai_responses")

        self.app = MiaoApp("local", transport=httpx.MockTransport(daemon))
        self.mock = patch("miao.tui_setup.setup", gateway)

    async def open(self, pilot):
        await until(lambda: self.app.workspace)
        self.assertIn("模型与 API", str(self.app.home.query_one("#content", Static).content))
        self.app.prompt.text = "保留草稿"
        await pilot.press("ctrl+p")
        await until(lambda: isinstance(self.app.screen, Picker))
        self.app.screen.query_one("#search").value = "模型与 API"
        await pilot.pause()
        await pilot.press("enter")
        await until(lambda: isinstance(self.app.screen, ModelSetup) and self.calls)
        return self.app.screen

    async def test_slow_list_preserves_input_and_does_not_touch_chat(self):
        with self.mock:
            async with self.app.run_test(size=(80, 24)) as pilot:
                screen = await self.open(pilot)
                self.assertTrue(screen.field("api-key").password)
                screen.field("model").value = "draft"
                self.assertTrue(screen.query_one("#default").disabled)
                self.gate.set()
                await until(lambda: screen.ready)
                self.assertEqual(screen.field("model").value, "draft")
                await pilot.press("escape")
                self.assertEqual(self.app.prompt.text, "保留草稿")
                self.assertFalse(self.writes)
                self.assertEqual(self.calls, [{"action": "list"}])

    async def test_auto_models_save_reuse_and_clear(self):
        self.gate.set()
        with self.mock:
            async with self.app.run_test(size=(98, 37)) as pilot:
                screen = await self.open(pilot)
                await until(lambda: screen.ready)
                await pilot.click("#new")
                self.assertEqual(screen.profile()["protocol"], "auto")
                for field in ("base-url", "proxy", "api-key", "model"):
                    self.assertEqual(screen.field(field).value, "")
                screen.field("base-url").value = "https://service.invalid/v1"
                screen.field("proxy").value = "http://127.0.0.1:10808"
                screen.field("api-key").value = "synthetic"
                await pilot.click("#models")
                await until(lambda: isinstance(self.app.screen, Picker))
                await pilot.press("enter")
                await pilot.pause()
                self.assertEqual(screen.field("model").value, "found")
                self.assertEqual(screen.profile()["protocol"], "openai_responses")
                self.assertEqual(screen.profile()["proxy"], "http://127.0.0.1:10808")
                await pilot.click("#test")
                self.assertEqual(self.calls[-1]["action"], "test")
                await pilot.click("#default")
                await until(lambda: screen.editing == "found")
                self.assertEqual(self.active, "found")
                self.assertEqual(self.calls[-1]["action"], "add_models")
                self.assertTrue(self.calls[-1]["activate"])
                self.assertEqual(self.calls[-1]["profile"]["api_key"], "synthetic")
                self.assertEqual(screen.field("api-key").value, "")
                self.assertNotIn("api_key", screen.profile())
                screen.field("base-url").value = "https://other.invalid/v1"
                with self.assertRaisesRegex(ValueError, "重新输入"):
                    screen.profile()
                screen.query_one("#clear-key", Checkbox).value = True
                self.assertEqual(screen.profile()["api_key"], "")
                self.assertFalse(self.writes)

    async def test_choose_disable_activate_and_confirm_removal(self):
        self.gate.set()
        with self.mock:
            async with self.app.run_test(size=(90, 29)) as pilot:
                screen = await self.open(pilot)
                await until(lambda: screen.ready)
                await pilot.click("#choose")
                await pilot.press("enter")
                await until(lambda: screen.editing == "local")
                await pilot.click("#disable")
                await until(lambda: isinstance(self.app.screen, Details))
                await pilot.click("#confirm")
                await until(lambda: not self.active)
                await pilot.click("#activate")
                await until(lambda: self.active == "local")
                await click_ready(self.app, pilot, screen, "#delete")
                await mounted_screen(self.app, Details, "确认变更")
                await pilot.press("escape")
                await until(lambda: self.app.screen is screen)
                self.assertTrue(self.saved)
                await click_ready(self.app, pilot, screen, "#delete")
                dialog = await mounted_screen(self.app, Details, "确认变更")
                self.assertTrue(self.saved)
                await click_ready(self.app, pilot, dialog, "#confirm")
                await until(lambda: not self.saved)
                self.assertFalse(self.writes)

    async def test_saved_destination_changes_cannot_silently_reuse_a_key(self):
        self.gate.set()
        with self.mock:
            async with self.app.run_test(size=(80, 24)) as pilot:
                screen = await self.open(pilot)
                await until(lambda: screen.editing == "local")
                self.assertEqual(screen.field("api-key").value, "")
                self.assertNotIn("api_key", screen.profile())
                screen.field("proxy").value = "http://127.0.0.1:10808"
                await pilot.click("#test")
                await pilot.pause()
                self.assertEqual(len(self.calls), 1)
                self.assertIn("重新输入", str(screen.query_one("#setup-message").content))
                screen.field("proxy").value = ""
                screen.set_protocol("ollama_chat")
                with self.assertRaisesRegex(ValueError, "重新输入"):
                    screen.profile()
                screen.new_connection()
                self.assertEqual(screen.field("base-url").value, "")
                self.assertNotIn("api_key", screen.profile())

    async def test_protocol_picker_and_manual_entry(self):
        self.active = ""
        self.saved.clear()
        self.gate.set()
        with self.mock:
            async with self.app.run_test(size=(80, 24)) as pilot:
                screen = await self.open(pilot)
                await until(lambda: screen.ready)
                self.assertEqual(screen.protocol, "auto")
                await pilot.click("#protocol")
                await until(lambda: isinstance(self.app.screen, Picker))
                picker = self.app.screen
                self.assertEqual([value for _, value in picker.rows], [
                    "auto", "openai_chat", "openai_responses", "anthropic_messages", "gemini_generate", "ollama_chat"])
                picker.query_one("#search").value = "Messages"
                await pilot.pause()
                await pilot.press("enter")
                await until(lambda: screen.protocol == "anthropic_messages")
                screen.field("base-url").value = "https://example.invalid/v1"
                screen.field("model").value = "manual"
                await pilot.click("#save")
                await until(lambda: screen.editing == "manual")
                self.assertEqual(self.calls[-1]["profile"]["protocol"], "anthropic_messages")
                self.assertEqual(self.active, "")
                self.assertFalse(self.writes)

    async def test_custom_template_roundtrip(self):
        bridge = dict(path="/text", body='{"text":"$prompt"}', result_path="output")
        self.saved["local"] = PROFILE | dict(protocol="custom", tools=False, bridge=bridge)
        self.gate.set()
        with self.mock:
            async with self.app.run_test(size=(90, 29)) as pilot:
                screen = await self.open(pilot)
                await until(lambda: screen.editing == "local")
                self.assertTrue(screen.query_one("#tools").disabled)
                self.assertTrue(screen.query_one("#vision").disabled)
                self.assertEqual(screen.profile()["bridge"], bridge)
                await pilot.click("#save")
                await until(lambda: len(self.calls) == 2)
                self.assertEqual(self.calls[-1]["action"], "save")
                self.assertEqual(self.calls[-1]["profile"]["bridge"], bridge)
                self.assertNotIn("api_key", self.calls[-1]["profile"])

    async def test_transport_secret_only_in_stdin(self):
        req = {"action":"test", "profile":{"api_key":"synthetic-value"}}
        env = dict(MIAO_SETUP_EXE="gateway", MIAO_SETUP_FILE="profile", MIAO_DAEMON_TOKEN="private")
        with patch.dict(os.environ, env), patch("asyncio.create_subprocess_exec") as start:
            proc = start.return_value
            proc.returncode = 0
            proc.communicate.return_value = (b'{"ok":true}', None)
            self.assertTrue((await setup(req))["ok"])
            self.assertEqual(start.call_args.args, ("gateway", "-profiles", "profile", "-setup"))
            self.assertNotIn("synthetic-value", str(start.call_args))
            self.assertNotIn("MIAO_DAEMON_TOKEN", start.call_args.kwargs["env"])
            self.assertEqual(json.loads(proc.communicate.call_args.args[0]), req)
            proc.communicate.return_value = (b"synthetic-value", None)
            self.assertNotIn("synthetic-value", str(await setup(req)))
