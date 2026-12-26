"""Token budgeting tests use deterministic counts and the HTTP gateway wire format."""
import json
from pathlib import Path
import unittest
from unittest.mock import AsyncMock

import httpx

from miao.clients import Gateway, TOOLS
from miao.engine import Engine
from miao.store import Store
from test_flow import stream


class TokenTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.store = Store(":memory:", Path.cwd(), "test")
        self.addCleanup(self.store.db.close)
        self.gateway = Gateway("http://fixture", "test", "test", tools=[])
        await self.gateway.http.aclose()
        self.gateway.http = httpx.AsyncClient(base_url="http://fixture", transport=httpx.MockTransport(self.handle))
        self.addAsyncCleanup(self.gateway.http.aclose)
        self.engine = Engine(self.store, self.gateway, AsyncMock(), context_tokens=None)
        self.passes = []
        self.sent = []
        self.window = 4096
        self.measure = lambda body: 2048
        self.response = {"role": "assistant", "content": "ok"}

    def handle(self, request):
        body = json.loads(request.content)
        if request.url.path == "/v1/context":
            self.passes.append(body)
            count = self.measure(body)
            if isinstance(count, httpx.Response):
                if count.status_code == 200:
                    self.selected = count.json()["model"]
                return count
            self.selected = "fixture"
            return httpx.Response(200, json={"model": "fixture", "count_method": "strata",
                                            "window_tokens": self.window, "input_tokens": count,
                                            "max_output_tokens": body["max_output_tokens"]})
        self.assertEqual(request.url.path, "/v1/inference")
        self.assertEqual(body, self.passes[-1] | {"role_or_model": "model:" + self.selected})
        self.sent.append(body)
        return stream(request, ("completed", self.response))

    def events(self, run, kind):
        return [e["body"] for e in self.store.events(run["id"]) if e["kind"] == kind]

    async def test_provider_cap_and_full_output_reservation(self):
        self.engine.context_tokens = 9000
        first = await self.engine.submit("a", "1", "fits exactly")
        self.assertEqual(len(self.sent), 1)
        budget, = self.events(first, "context_budget")
        self.assertEqual(budget["effective_tokens"], self.window)
        self.assertTrue(budget["fits"])
        self.measure = lambda body: 2049
        run = await self.engine.submit("b", "2", "oversized")
        self.assertEqual(run["steps"], 0)
        self.assertEqual(run["failure"]["reason"], "token budget exceeded")
        self.assertFalse(self.events(run, "context_budget")[0]["fits"])
        self.assertEqual(len(self.sent), 1)

    async def test_compact_and_recount_prior_to_dispatch(self):
        self.window = 262144
        self.engine.context_tokens = 4096
        await self.engine.submit("a", "1", "项目编号 abc。 " + "资料" * 700)
        self.measure = lambda body: 2400 if len(body["messages"]) > 3 else 1400
        second = await self.engine.submit("a", "2", "项目编号？")
        self.assertEqual(len(self.passes), 3)
        self.assertEqual(len(self.sent), 2)
        last = self.sent[-1]["messages"]
        self.assertEqual(last[1]["role"], "assistant")
        self.assertIn("项目编号 abc", last[1]["content"])
        self.assertEqual(last[-1]["content"], "项目编号？")
        budget, = self.events(second, "context_budget")
        self.assertEqual((budget["before_tokens"], budget["input_tokens"]), (2400, 1400))
        self.assertEqual(self.events(second, "checkpoint")[0]["trigger"], "tokens")

    async def test_rejected_candidate_does_not_replace_history(self):
        await self.engine.submit("a", "1", "保留原文" * 600)
        self.measure = lambda body: 9000
        blocked = await self.engine.submit("a", "2", "当前轮次不可裁剪")
        self.assertEqual(blocked["state"], "blocked")
        self.assertEqual(self.events(blocked, "checkpoint"), [])
        self.assertEqual(len(self.sent), 1)
        self.measure = lambda body: 800
        await self.engine.submit("a", "3", "继续")
        self.assertEqual(self.sent[-1]["messages"][1]["content"], "保留原文" * 600)

    async def test_short_history_can_be_folded_under_tight_token_limit(self):
        await self.engine.submit("a", "1", "编号 QT-6788 " + "abc" * 230)
        self.measure = lambda body: 2100 if len(body["messages"]) > 3 else 1700
        second = await self.engine.submit("a", "2", "复述编号")
        self.assertEqual(second["state"], "completed")
        self.assertIn("QT-6788", self.sent[-1]["messages"][1]["content"])

    async def test_active_tool_group_keeps_original_pairing(self):
        self.gateway.tools = [tool for tool in TOOLS if tool["name"] == "read_file"]
        self.response = {"role": "assistant", "content": "", "tool_calls": [
            {"id": "r1", "name": "read_file", "arguments": {"path": "a"}}]}
        self.engine.runner.execute.return_value = {"status": "ok", "result": {"text": "数据" * 2000}}

        def measure(body):
            msg = body["messages"][-1]
            if msg["role"] == "tool":
                self.response = {"role": "assistant", "content": "ok"}
                return 1500 if "truncated" in msg["content"] else 6000
            return 1000

        self.measure = measure
        run = await self.engine.submit("a", "1", "read")
        self.assertEqual(run["state"], "completed")
        call, reply = self.sent[-1]["messages"][-2:]
        self.assertEqual(call["tool_calls"][0]["id"], reply["tool_call_id"])
        self.assertTrue(json.loads(reply["content"])["truncated"])
        self.assertEqual(self.events(run, "checkpoint"), [])
        self.assertEqual(self.engine.runner.execute.await_count, 1)

    async def test_count_failure_and_unconfigured_byte_mode(self):
        self.measure = lambda body: httpx.Response(502, text="private")
        run = await self.engine.submit("a", "1", "metadata unavailable")
        self.assertEqual(run["failure"]["reason"], "token counter unavailable")
        self.assertEqual(self.sent, [])
        self.measure = lambda body: httpx.Response(200, json={"model": "test", "count_method": "bytes"})
        run = await self.engine.submit("a", "2", "byte fallback")
        self.assertEqual(run["state"], "completed")
        self.engine.context_tokens = 4096
        run = await self.engine.submit("a", "3", "explicit limit")
        self.assertEqual(run["failure"]["reason"], "model has no token counter")
        self.assertEqual(len(self.sent), 1)

    async def test_tool_catalog_stays_pinned_during_measurement(self):
        self.gateway.tools.append({"name": "old"})
        def reload(body):
            self.gateway.tools[:] = [{"name": "replacement"}]
            return 1900
        self.measure = reload
        await self.engine.submit("a", "1", "measure tools")
        self.assertEqual(self.sent[0]["tools"], [{"name": "old"}])
