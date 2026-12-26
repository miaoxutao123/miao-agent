"""Local configuration, synthetic secrets and loopback-free MCP activation checks."""
import asyncio
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

from miao.extensions import Extensions
from miao.extensions_config import SetupError
from miao import anysearch

ROOT = Path(__file__).resolve().parents[2]
with patch.object(sys, "path", [str(ROOT / "scripts"), *sys.path]):
    import extensions_setup as setup
    from anysearch_key import for_mcp

SECRET = "synthetic-header-value"
CATALOG = {"command": "{python}", "args": ["-I", "-B", str(ROOT / "agentflow/examples/catalog.py")],
           "env": {"LAB_TOKEN": "${MCP_FIXTURE_KEY}"}}
HTTP = {"type": "http", "url": "https://mcp.example.invalid/v1", "headers": {"Authorization": "Bearer ${MCP_FIXTURE_KEY}"}}


class Fixtures:
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.file = self.folder / "private" / "extensions.dat"
        self.work = self.folder / "sample"
        self.work.mkdir()
        self.args = SimpleNamespace(mcp=None, skills=None)
        self.enterContext(patch.dict(os.environ, MCP_FIXTURE_KEY=SECRET, ANYSEARCH_API_KEY="unused-credential"))

    def request(self, action, kind="mcp", **extras):
        return setup.handle(self.file, dict(action=action, kind=kind, **extras))

    @contextmanager
    def active(self):
        with setup.configured(self.args, self.work, self.file):
            env = {}
            if self.args.mcp:
                self.assertNotIn(SECRET, self.args.mcp.read_text("utf8"))
                self.assertEqual(for_mcp(self.args.mcp, self.work), {})
                env = setup.runtime_env(self.args.mcp)
            with patch.dict(os.environ, env):
                yield Extensions(root=self.work, mcp=self.args.mcp, skills=self.args.skills)


class Editor(Fixtures, unittest.TestCase):
    def cli(self, **payload):
        p = subprocess.run([sys.executable, "-B", ROOT / "scripts/extensions_setup.py", "--file", self.file],
                           input=json.dumps(payload).encode(), capture_output=True, check=True, timeout=35)
        self.assertNotIn(SECRET.encode(), p.stdout + p.stderr)
        return json.loads(p.stdout)

    def test_import_is_passive_and_tools_are_explicit(self):
        value = json.dumps({"mcpServers": {"lab": CATALOG, "http": HTTP}})
        with patch("miao.extensions.discover_tools") as connect:
            rows = self.request("preview", json=value)["preview"]
            self.assertEqual([r["name"] for r in rows], ["lab", "http"])
            self.assertNotIn("env", str(rows))
            self.assertNotIn("Authorization", str(rows))
            self.assertFalse(self.file.exists())
            self.request("save", name="lab", json=value)
            with self.assertRaises(SetupError):
                self.request("toggle", name="lab", enabled=True)
            with self.active() as ext:
                self.assertIsNone(ext.mcp_path)
            connect.assert_not_called()
        self.assertEqual(self.cli(action="test", kind="mcp", name="lab")["tools"], ["count", "lookup"])
        self.assertFalse(self.request("list")["mcp"][0]["enabled"])
        self.request("toggle", name="lab", enabled=True, tools=["lookup"])
        with self.active():
            self.assertEqual(json.loads(setup.runtime_env(self.args.mcp)["MIAO_EXT_REFS"]), {"MCP_FIXTURE_KEY": SECRET})
        self.request("toggle", name="lab", enabled=False)
        self.assertFalse(self.request("delete", name="lab")["mcp"])

    def test_no_literal_credentials_on_disk_or_in_cli_output(self):
        server = HTTP | {"headers": {"Authorization": "Bearer " + SECRET}}
        data = json.dumps({"mcpServers": {"remote": server}})
        reply = self.cli(action="save", kind="mcp", name="remote", json=data, tools=["lookup"], enabled=True)
        if os.name == "nt":
            self.assertTrue(reply["ok"])
            self.assertNotIn(SECRET.encode(), self.file.read_bytes())
            self.assertEqual(setup.load(self.file)["mcp"]["remote"]["server"], server | {"tools": ["lookup"]})
            with self.active():
                self.assertEqual(setup.runtime_env(self.args.mcp), {})
        else:
            self.assertFalse(reply["ok"])
            self.assertFalse(self.file.exists())
        self.assertFalse(self.cli(action="preview", kind="mcp", json=SECRET)["ok"])

    def test_transport_validation(self):
        for url in ("http://192.0.2.1/mcp", "http://localhost.invalid", "https://user@localhost", "https://x/?token=x"):
            with self.assertRaises(SetupError):
                setup.mcp_rows({"mcpServers": {"invalid": {"url": url}}})
        for url in ("http://127.0.0.1:8765/mcp", "http://[::1]/", "https://mcp.example.invalid"):
            self.assertIn("ok", setup.mcp_rows({"servers": {"ok": {"url": url}}}))
        for name in ("ANYSEARCH_API_KEY", "MIAO_DAEMON_TOKEN", "MIAO_GATEWAY_TOKEN"):
            with self.assertRaises(SetupError):
                setup.mcp_rows({"mcpServers": {"lab": CATALOG | {"env": {"X": "${" + name + "}"}}}})
        with self.assertRaises(SetupError):
            self.request("save", name="search", json={"mcpServers": {"search": {"url": anysearch.URL}}},
                         tools=["extract"], enabled=True)

    def test_skills_can_be_selected_individually_and_removed_without_deleting_sources(self):
        parent = self.folder / "skills"
        for name in ("one", "two"):
            folder = parent / name
            folder.mkdir(parents=True)
            (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Intro\n---\nRead this.", encoding="utf8")
        preview = self.request("preview", "skill", path=str(parent))["preview"]
        self.assertEqual([p["name"] for p in preview], ["one", "two"])
        self.assertNotIn("Read this", str(preview))
        self.request("save", "skill", path=str(parent / "two"), enabled=True)
        with self.active() as ext:
            self.assertEqual(set(ext.skills), {"two"})
            self.assertEqual(ext.skills["two"][1], "Read this.")
        self.assertIsNone(self.args.skills)
        self.request("toggle", "skill", name="two", enabled=False)
        with self.active() as ext:
            self.assertFalse(ext.skills)
        self.assertFalse(self.request("delete", "skill", name="two")["skills"])
        self.assertTrue((parent / "two/SKILL.md").is_file())


class Activation(Fixtures, unittest.IsolatedAsyncioTestCase):
    async def test_real_stdio_discovery_allowlist_and_owner_approval(self):
        self.request("save", name="lab", json={"mcpServers": {"lab": CATALOG}}, tools=["lookup"], enabled=True)
        with self.active() as ext:
            try:
                await ext.reload()
                call = {"name": "mcp__lab__lookup", "arguments": {"code": "A17"}}
                self.assertIsNotNone(ext.binding(call, ext.pool))
                self.assertFalse(ext.has("mcp__lab__count"))
                self.assertEqual((await ext.execute("1", call, False))["status"], "denied")
                self.assertEqual((await ext.execute("2", call, True))["result"]["slot"], "RACK-283")
            finally:
                await ext.close()

    async def test_standard_http_session_headers_and_response_filter(self):
        calls = []

        def dispatch(request):
            self.assertEqual(str(request.url), HTTP["url"])
            self.assertEqual(request.headers["Authorization"], "Bearer " + SECRET)
            body = json.loads(request.content)
            method = body["method"]
            calls.append(method)
            if method == "initialize":
                result = {"serverInfo":{"name":"mock","version":"1.0"}, "protocolVersion":body["params"]["protocolVersion"],
                          "capabilities":{"tools":{}}}
            elif method == "notifications/initialized":
                return httpx.Response(202)
            elif method == "tools/list":
                result = {"tools":[{"name": n, "inputSchema":{"type":"object"}} for n in ("lookup", "hidden")]}
            elif method == "tools/call":
                result = {"content":[{"type":"text","text":SECRET}]}
            else:
                raise AssertionError(method)
            return httpx.Response(200, json={"jsonrpc":"2.0","result":result,"id":body["id"]})

        class Client(httpx.AsyncClient):
            def __init__(self, **options):
                assert not options["follow_redirects"] and not options["trust_env"]
                super().__init__(transport=httpx.MockTransport(dispatch), **options)

        self.enterContext(patch("httpx.AsyncClient", Client))
        self.request("save", name="remote", json={"mcpServers": {"remote": HTTP}}, tools=["lookup"], enabled=True)
        reply = await asyncio.to_thread(self.request, "test", name="remote")
        self.assertEqual(reply["tools"], ["hidden", "lookup"])
        self.assertNotIn("tools/call", calls)
        with self.active() as ext:
            try:
                await ext.reload()
                call = {"name":"mcp__remote__lookup","arguments":{}}
                binding = ext.binding(call, ext.pool)
                self.assertEqual(binding["origin"], "https://mcp.example.invalid")
                self.assertNotIn(SECRET, str(binding) + str(ext.tools))
                self.assertFalse(ext.has("mcp__remote__hidden"))
                self.assertEqual((await ext.execute("2", call, True))["error"], "credential_in_response")
            finally:
                await ext.close()
