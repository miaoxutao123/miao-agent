import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock

import httpx

from miao.clients import Gateway, Runner, known_call
from miao.engine import Engine
from miao.store import Conflict, Store


def call(name, **args):
    return {"id": "call_" + name, "name": name, "arguments": args}


def stream(request, *events):
    rid = json.loads(request.content)["request_id"]
    parts = [("started", {"model": "fixture"}), *events]
    return httpx.Response(200, text="".join(
        f"event: {kind}\ndata: " + json.dumps({"request_id": rid, "seq": i, "data": value}) + "\n\n"
        for i, (kind, value) in enumerate(parts, 1)))


class RuntimeTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.root = self.dir / "space"
        self.root.mkdir()
        self.db = self.dir / "state.db"
        self.store = Store(self.db, self.root, "demo")
        self.runner = AsyncMock()
        self.runner.execute.return_value = {"status": "ok"}
        self.gateway = AsyncMock()
        self.gateway.generate.side_effect = [
            ({"role": "assistant", "content": "", "tool_calls": [
                call("read_file", path="example"),
                call("write_file", path="new.txt", content="中文")]}, "fixture", None),
            ({"role": "assistant", "content": "ok"}, "fixture", None),
        ]
        self.engine = Engine(self.store, self.gateway, self.runner)

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    async def mock_gateway(self, handle):
        gateway = Gateway("http://fixture", "sample", "demo")
        await gateway.http.aclose()
        gateway.http = httpx.AsyncClient(base_url="http://fixture", transport=httpx.MockTransport(handle))
        self.addAsyncCleanup(gateway.http.aclose)
        self.engine.gateway = gateway

    async def test_gateway_refusals_release_session(self):
        def respond(req):
            if code == "offline":
                raise httpx.ConnectError("private data")
            if code == "rejected":
                return stream(req, ("error", "rejected"))
            return httpx.Response(code, text="private data")

        await self.mock_gateway(respond)
        for code in (401, 422, "offline", "rejected"):
            v = await self.engine.submit("s", str(code), "test")
            self.assertEqual(v["state"], "blocked")
            self.assertEqual(v["failure"]["request_id"], v["request_id"])
            if isinstance(code, int):
                self.assertEqual(v["failure"]["http_status"], code)
            self.assertNotIn("private data", json.dumps(self.store.events(v["id"])))
        self.runner.execute.assert_not_called()

    async def test_lost_final_event_is_not_a_new_inference(self):
        methods = []

        def respond(req):
            methods.append(req.method)
            if req.method == "GET":
                return httpx.Response(200, json={"state": "completed", "result_available": False})
            return stream(req, ("tool_delta", {"arguments": "partial"}))

        await self.mock_gateway(respond)
        v = await self.engine.submit("s", "a", "test")
        self.assertEqual(v["state"], "unknown")
        self.assertTrue(v["failure"]["received_delta"])
        after = await self.engine.advance(v["id"])
        self.assertEqual(after["state"], "unknown")
        self.assertEqual(after["failure"]["reason"], "result_unavailable")
        self.assertEqual(methods, ["POST", "GET"])
        self.runner.execute.assert_not_called()

    async def test_bad_calls_return_paired_failures_and_allow_correction(self):
        bad = [call("unregistered"), call("write_file", path="a", approved=True)]
        good = call("read_file", path="ok.txt")
        history = []

        def respond(req):
            history.append(json.loads(req.content)["messages"])
            msg = {"role": "assistant", "content": ""}
            if len(history) == 1:
                msg["tool_calls"] = bad + [good]
            else:
                msg["content"] = "corrected"
            return stream(req, ("completed", msg))

        await self.mock_gateway(respond)
        v = await self.engine.submit("s", "a", "test")
        self.assertEqual(v["state"], "completed")
        self.assertEqual(v["answer"], "corrected")
        replies = history[1][-3:]
        self.assertEqual([r["tool_call_id"] for r in replies], [c["id"] for c in bad + [good]])
        self.assertEqual([json.loads(r["content"])["error"] for r in replies[:2]],
                         ["unknown_tool", "invalid_arguments"])
        self.runner.execute.assert_awaited_once()
        self.assertEqual(self.runner.execute.await_args.args[1], good)

    async def test_ambiguous_tool_ids_never_reach_runner(self):
        read = call("read_file", path="x")
        msg = {"role": "assistant", "content": "", "tool_calls": [read, read]}
        await self.mock_gateway(lambda req: stream(req, ("completed", msg)))
        v = await self.engine.submit("s", "a", "test")
        self.assertEqual(v["state"], "blocked")
        self.runner.execute.assert_not_called()

    async def test_lost_write_receipt_after_file_creation(self):
        target = self.root / "new.txt"

        async def execute(op, invocation, approved):
            if approved:
                with target.open("x", encoding="utf8") as f:
                    f.write(invocation["arguments"]["content"])
                raise TimeoutError()
            return {"status": "ok"}

        self.runner.execute.side_effect = execute
        v = await self.engine.submit("s", "a", "test")
        op = v["pending"]
        v = await self.engine.approve(v["id"], op["id"], op["fingerprint"], True)
        self.assertEqual(v["state"], "unknown")
        self.assertEqual(v["failure"]["operation_id"], op["id"])
        self.assertEqual(target.read_text(encoding="utf8"), "中文")
        await self.engine.advance(v["id"])
        self.assertEqual(self.runner.execute.await_count, 2)

    async def test_expiry_is_a_denial(self):
        v = await self.engine.submit("s", "a", "test")
        op = v["pending"]
        with self.store.db:
            self.store.db.execute("UPDATE operations SET expires=0 WHERE id=?", (op["id"],))
        result = await self.engine.approve(v["id"], op["id"], op["fingerprint"], True)
        self.assertEqual(result["state"], "completed")
        self.assertEqual(self.runner.execute.await_count, 1)
        self.assertEqual(json.loads(self.store.context(result)[-2]["content"])["status"], "denied")

    async def test_lost_runner_ack_no_replay(self):
        self.runner.execute.side_effect = TimeoutError()
        v = await self.engine.submit("s", "a", "test")
        self.assertEqual(v["state"], "unknown")
        self.store.db.close()
        self.store = Store(self.db, self.root, "demo")
        engine = Engine(self.store, self.gateway, self.runner)
        self.assertEqual((await engine.advance(v["id"]))["state"], "unknown")
        self.assertEqual(self.runner.execute.await_count, 1)
        closed = self.store.close_unknown(v["id"], "verified externally")
        self.assertEqual(closed["state"], "blocked")
        self.assertIsNone(closed["pending"])

    async def test_restart_in_dispatch_window(self):
        v = await self.engine.submit("s", "a", "demo")
        with self.store.db:
            self.store.db.execute("UPDATE operations SET state='dispatching' WHERE state='waiting'")
            self.store.state(v["id"], "ready")
        self.store.db.close()
        self.store = Store(self.db, self.root, "demo")
        self.assertEqual(self.store.view(v["id"])["pending"]["state"], "unknown")
        self.assertEqual(self.store.view(v["id"])["state"], "unknown")

    async def test_gateway_failure_does_not_reissue(self):
        self.gateway.generate.side_effect = TimeoutError()
        self.gateway.status.return_value = "completed"
        v = await self.engine.submit("s", "m", "test")
        self.assertEqual((await self.engine.advance(v["id"]))["state"], "unknown")
        self.assertEqual(self.gateway.generate.await_count, 1)
        self.runner.execute.assert_not_called()

    async def test_budget_applies_after_tool_group(self):
        self.engine.max_steps = 1
        v = await self.engine.submit("x", "m", "test")
        op = v["pending"]
        result = await self.engine.approve(v["id"], op["id"], op["fingerprint"], False)
        self.assertEqual(result["state"], "blocked")
        self.assertEqual(self.gateway.generate.await_count, 1)

    async def test_argument_change_blocks_dispatch(self):
        v = await self.engine.submit("s", "m", "test")
        op = v["pending"]
        with self.store.db:
            self.store.db.execute("UPDATE operations SET body=? WHERE id=?",
                                  (json.dumps(call("write_file", path="other", content="x")), op["id"]))
        result = await self.engine.approve(v["id"], op["id"], op["fingerprint"], True)
        self.assertEqual(result["state"], "unknown")
        self.assertEqual(self.runner.execute.await_count, 1)

    async def test_missing_completion(self):
        gateway = Gateway("http://127.0.0.1:8721", "sample", "demo")
        await gateway.http.aclose()
        body = 'event: started\ndata: {"request_id":"x","seq":1,"data":{"model":"mock"}}\n\n'
        tr = httpx.MockTransport(lambda req: httpx.Response(200, text=body))
        async with httpx.AsyncClient(base_url="http://fixture", transport=tr) as client:
            gateway.http = client
            with self.assertRaisesRegex(ValueError, "missing completed"):
                await gateway.generate("x", "role:code", [])

    def test_malformed_arguments(self):
        self.assertFalse(known_call(call("exec_shell", profile="external")))
        self.assertFalse(known_call(call("read_file", path="a", offset=True)))
        self.assertFalse(known_call(call("write_file", path="a", content="x", approved=True)))
        self.assertFalse(known_call(call("unregistered")))

    async def test_actual_runner(self):
        binary = Path(__file__).resolve().parents[2]/"bin"/("miao-tools.exe" if os.name=="nt" else "miao-tools")
        r = Runner(binary, self.root)
        try:
            w = call("write_file", path="foo.txt", content="one")
            refused = await r.execute("op1", w, False)
            self.assertEqual(refused["error"], "approval_required")
            self.assertFalse((self.root/"foo.txt").exists())
            version = await r.execute("op2", call("exec_shell", profile="python_version"), True)
            self.assertEqual(version["result"]["exit_code"], 0)
            made = await r.execute("op3", w, True)
            patch = call("apply_patch", path="foo.txt", old="one", new="two",
                         expected_sha256=made["result"]["sha256"])
            self.assertEqual((await r.execute("op4", patch, True))["status"], "ok")
            self.assertEqual((self.root/"foo.txt").read_text(), "two")
        finally:
            await r.close()
