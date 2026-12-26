"""Exercise a real stdio session and the approval boundary without a model."""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock

from jsonschema import Draft202012Validator

from miao.engine import Engine
from miao.extensions import Extensions
from miao.store import Store

ROOT = Path(__file__).resolve().parents[1]
CALL = {"id": "one", "name": "mcp__lab__lookup", "arguments": {"code": "A17"}}


class MCPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.conf = Path(tmp.name) / "mcp.json"
        settings = json.loads((ROOT / "mcp.example.json").read_text(encoding="utf-8"))
        settings["servers"]["lab"]["args"][-1] = str(ROOT / "examples/catalog.py")
        self.conf.write_text(json.dumps(settings), encoding="utf-8")
        self.ext = Extensions(mcp=self.conf)
        self.addAsyncCleanup(self.ext.close)
        await self.ext.reload()

    async def test_discovery_arguments_call_error_and_failed_reload(self):
        self.assertFalse(self.ext.has("mcp__lab__count"))
        self.assertIsNone(self.ext.binding(CALL | {"arguments": {"code": 10}}, self.ext.pool))
        self.assertEqual((await self.ext.execute("1", CALL, False))["status"], "denied")
        self.conf.write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError):
            await self.ext.reload()
        result = await self.ext.execute("2", CALL, True)
        self.assertEqual(result["result"]["slot"], "RACK-283")
        error = await self.ext.execute("3", CALL | {"arguments": {"code": "missing"}}, True)
        self.assertEqual(error["status"], "failed")
        pool = self.ext.pool
        spec, binding, _, session = pool.entries[CALL["name"]]
        invalid = Draft202012Validator({"$ref": "#/$defs/missing"})
        pool.entries[CALL["name"]] = spec, binding, invalid, session
        self.assertIsNone(self.ext.binding(CALL, pool))

    async def test_reload_drains_already_dispatched_call(self):
        old = self.ext.pool
        session = old.entries[CALL["name"]][-1]
        real_call = session.call_tool
        started, release = asyncio.Event(), asyncio.Event()

        async def deferred(*args, **kwargs):
            started.set()
            await release.wait()
            return await real_call(*args, **kwargs)

        session.call_tool = deferred
        result = asyncio.create_task(self.ext.execute("1", CALL, True))
        await started.wait()
        self.conf.write_text('{"servers":{}}', encoding="utf-8")
        reload_task = asyncio.create_task(self.ext.reload())
        async with asyncio.timeout(3):
            while self.ext.pool == old:
                await asyncio.sleep(0.01)
        try:
            self.assertFalse(old.stop.is_set())
        finally:
            release.set()
        self.assertEqual((await result)["result"]["slot"], "RACK-283")
        await reload_task
        self.assertTrue(old.stop.is_set())

    async def test_reload_while_generating_rejects_stale_proposal(self):
        store = Store(":memory:", ROOT, "demo")
        self.addCleanup(store.db.close)
        gateway = AsyncMock()

        async def generate(request, selector, messages):
            if messages[-1]["role"] == "user":
                await self.ext.reload()
                return {"role": "assistant", "content": "", "tool_calls": [CALL]}, "model", None
            return {"role": "assistant", "content": "stale"}, "model", None

        gateway.generate.side_effect = generate
        engine = Engine(store, gateway, AsyncMock(), extensions=self.ext)
        run = await engine.submit("demo", "m", "lookup")
        self.assertEqual(run["state"], "completed")
        self.assertIn("tool_changed", json.dumps(store.events(run["id"])))

    async def test_hot_reload_invalidates_old_approval(self):
        store = Store(":memory:", ROOT, "demo")
        self.addCleanup(store.db.close)
        gateway, runner = AsyncMock(), AsyncMock()
        gateway.generate.side_effect = [
            ({"role": "assistant", "content": "", "tool_calls": [CALL]}, "model", None),
            ({"role": "assistant", "content": "reloaded"}, "model", None)]
        engine = Engine(store, gateway, runner, extensions=self.ext)
        run = await engine.submit("demo", "m", "lookup")
        op = run["pending"]
        self.assertEqual(op["body"]["binding"]["tool"], "lookup")
        await asyncio.create_task(self.ext.reload())
        result = await engine.approve(run["id"], op["id"], op["fingerprint"], True)
        self.assertEqual(result["state"], "completed")
        events = store.events(run["id"])
        self.assertNotIn("dispatched", [e["kind"] for e in events])
        self.assertIn("tool_changed", json.dumps(events))
        self.assertNotIn("binding", json.dumps(gateway.generate.call_args.args))
