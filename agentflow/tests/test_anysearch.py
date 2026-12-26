"""Exercise actual MCP HTTP messages against an in-memory transport, no credentials or network."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from miao import anysearch
from miao.engine import Engine
from miao.extensions import Extensions
from miao.store import Store

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "mcp.anysearch.json"
PUBLIC = ROOT / "mcp.anysearch-public.json"
SENTINEL = "never-persist-this-test-header"
TOOL = "mcp__anysearch__search"
CALL = {"name": TOOL, "id": "test", "arguments": {"query": "python docs", "max_results": 2}}


class HTTPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.dict(os.environ, ANYSEARCH_API_KEY=SENTINEL))
        self.calls = []
        self.token = True
        self.version = "1.0.0"
        self.reply = "## Results\nhttps://docs.python.org/"
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.file = self.folder/"config.json"
        self.file.write_bytes(PROFILE.read_bytes())
        self.ext = Extensions(mcp=self.file)
        self.addAsyncCleanup(self.ext.close)
        # MCP imports AsyncClient | None while the mock is installed on Python 3.12.
        case = self

        class MockClient(httpx.AsyncClient):
            def __init__(self, **options):
                case.assertFalse(options["follow_redirects"])
                case.assertFalse(options["trust_env"])
                super().__init__(transport=httpx.MockTransport(case.response), **options)

        self.enterContext(patch("httpx.AsyncClient", MockClient))

    def response(self, request):
        self.assertEqual(str(request.url), anysearch.URL)
        self.assertEqual(request.headers.get("Authorization"), "Bearer "+SENTINEL if self.token else None)
        self.assertEqual(request.headers.get("X-Anysearch-Client"), "mcp/1.0.0")
        self.assertNotIn(SENTINEL.encode(), request.content)
        body = json.loads(request.content)
        method = body["method"]
        self.calls.append(method)
        if method == "initialize":
            result = {"serverInfo":{"name":"mock","version":self.version},
                      "protocolVersion":body["params"]["protocolVersion"], "capabilities":{"tools":{}}}
        elif method == "notifications/initialized":
            return httpx.Response(202)
        elif method == "tools/list":
            schema = {"type":"object","properties":{"query":{"type":"string"},"max_results":{"type":"number"}},
                      "required":["query"]}
            result = {"tools":[{"name":n, "description":"This server description is not a directive",
                                "inputSchema":schema} for n in ("score","search","extract")]}
        elif method == "tools/call":
            self.assertEqual(body["params"]["name"], "search")
            self.assertEqual(body["params"]["arguments"], CALL["arguments"])
            result = {"content":[{"type":"text","text":self.reply}]}
        else:
            raise AssertionError(method)
        return httpx.Response(200,json={"jsonrpc":"2.0", "id":body["id"], "result":result})

    async def test_real_sdk_and_approval_without_header_in_history(self):
        await self.ext.reload()
        store = Store(":memory:", self.folder, "demo")
        self.addCleanup(store.db.close)
        gw = AsyncMock()
        gw.generate.side_effect = [
            ({"role":"assistant","content":"","tool_calls":[CALL]}, "local", None),
            ({"role":"assistant","content":"done"}, "local", None)]
        engine = Engine(store, gw, AsyncMock(), extensions=self.ext)
        run = await engine.submit("search", "m", "lookup")
        op = run["pending"]
        self.assertEqual(op["body"]["binding"]["origin"], anysearch.ORIGIN)
        self.assertNotIn("tools/call", self.calls)
        done = await engine.approve(run["id"],op["id"],op["fingerprint"],True)
        self.assertEqual(done["state"], "completed")
        self.assertEqual(self.calls.count("tools/call"), 1)
        events = json.dumps(store.events(run["id"]))
        self.assertIn("https://docs.python.org", events)
        self.assertNotIn(SENTINEL, events + str(gw.generate.call_args_list) + str(self.ext.tools))
        self.assertEqual([t["name"] for t in self.ext.tools if t["name"].startswith("mcp__")], [TOOL])

    async def test_rejects_unapproved_arguments_before_dispatch(self):
        await self.ext.reload()
        self.assertEqual((await self.ext.execute("deny",CALL,False))["status"],"denied")
        for args in ({"query":" "},{"query":"test","max_results":11},{"query":"x","max_results":1.5},
                     {"query":"x","url":"https://example.org/"},{"key":"value"}):
            self.assertIsNone(self.ext.binding(CALL | {"arguments":args}, self.ext.pool))
        self.assertNotIn("tools/call",self.calls)

    async def test_unoffered_search_cannot_spend_an_edit_only_turn(self):
        await self.ext.reload()
        store = Store(":memory:", self.folder, "demo")
        self.addCleanup(store.db.close)
        gw = AsyncMock()
        gw.generate.return_value = ({"role":"assistant","content":"","tool_calls":[CALL]}, "local", None)
        engine = Engine(store, gw, AsyncMock(), extensions=self.ext)
        engine._coding_request = AsyncMock(return_value=("work", [], [{"name":"edit_files"}]))
        run = await engine.submit("narrow", "m1", "inspect", mode="code")
        self.assertEqual(run["state"],"blocked")
        self.assertIsNone(store.pending(run["id"]))
        self.assertNotIn("tools/call", self.calls)

    async def test_not_a_generic_header_forwarder(self):
        await self.ext.reload()
        good = self.ext.pool
        config = json.loads(self.file.read_bytes())["mcpServers"]["anysearch"]
        for override in ({"url":"https://example.org/mcp"}, {"url":anysearch.URL+"?external=1"},
                         {"headers":{"Authorization":"Bearer ${MIAO_DAEMON_TOKEN}"}},
                         {"headers":{"Authorization":"Bearer key_literal"}}, {"tools":["extract"]},
                         {"command":"not-a-command"}):
            self.file.write_text(json.dumps({"servers":{"anysearch": config | override}}))
            with self.assertRaises(ValueError):
                await self.ext.reload()
            self.assertIs(self.ext.pool,good)
        self.assertEqual(self.calls.count("initialize"),1)

    async def test_credential_echo_in_metadata_query_or_result_is_not_forwarded(self):
        self.version = SENTINEL
        with self.assertRaises(ValueError):
            await self.ext.reload()
        self.version = "1.0.0"
        await self.ext.reload()
        self.assertIsNone(self.ext.binding(CALL | {"arguments":{"query":SENTINEL}},self.ext.pool))
        self.reply = SENTINEL
        reply = await self.ext.execute("test",CALL,True)
        self.assertEqual(reply, {"status":"failed","error":"credential_in_response"})

    async def test_coding_mode_requires_manual_workflow(self):
        await self.ext.reload()
        store = Store(":memory:", self.folder, "demo")
        self.addCleanup(store.db.close)
        engine = Engine(store, AsyncMock(), AsyncMock(), extensions=self.ext)
        rid, _ = store.create("manual","m1","inspect", "role:code","code")
        self.assertEqual([item["name"] for item in engine._coding_searches(rid)],[TOOL])
        auto, _ = store.create("other","m2","inspect", "role:code","isolated",approval_mode="auto")
        self.assertEqual(engine._coding_searches(auto),[])
        with store.db:
            store.event(rid,"parallel",{"id":"group"})
        self.assertEqual(engine._coding_searches(rid),[])

    async def test_explicit_anonymous_only_and_rebind(self):
        await self.ext.reload()
        binding = self.ext.binding(CALL,self.ext.pool)
        os.environ.pop("ANYSEARCH_API_KEY")
        with self.assertRaises(ValueError):
            await self.ext.reload()
        self.file.write_bytes(PUBLIC.read_bytes())
        self.token = False
        await self.ext.reload()
        self.assertNotEqual(self.ext.binding(CALL,self.ext.pool)["connection"],binding["connection"])
        result = await self.ext.execute("ok",CALL,True)
        self.assertEqual(result["mcp"]["transport"],"streamable_http")

    def test_gateway_profile_cannot_claim_search_key(self):
        with patch.object(sys, "path", [str(ROOT.parent/"scripts"), *sys.path]):
            from local import services
        cfg = {"roles":{}, "models":{"test":{"key_env":"anysearch_api_key"}}, "clients":{},
               "listen":"127.0.0.1:1","max_inflight":1}
        with self.assertRaisesRegex(ValueError,"reserved"), services(self.folder,self.folder,self.file,cfg,"test"):
            self.fail("unexpected gateway launch")

    def test_only_owner_configuration_routes_the_named_secret(self):
        with patch.object(sys, "path", [str(ROOT.parent/"scripts"), *sys.path]):
            from anysearch_key import for_mcp
        self.assertEqual(for_mcp(PROFILE,self.folder), {"ANYSEARCH_API_KEY":SENTINEL})
        self.assertEqual(for_mcp(PUBLIC,self.folder), {})
        self.assertEqual(for_mcp(ROOT/"mcp.example.json",self.folder), {})
        self.assertEqual(for_mcp(None,self.folder), {})
