"""Exercise the real ASGI routes, dispatch tasks and SQLite event log without a model."""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock

import httpx

from miao.server import build_app


ANSWER = ({"role": "assistant", "content": "收到"}, "fixture", None)


class DispatchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        root = tmp / "work"
        root.mkdir()
        app = build_app(root, tmp / "flow.db", tmp / "runner", "http://127.0.0.1",
                        "demo", "g" * 32, "t" * 32, context_tokens=0)
        await self.enterAsyncContext(app.router.lifespan_context(app))
        self.engine = engine = app.state.engine
        self.store = engine.store
        self.generate = engine.gateway.generate = AsyncMock(return_value=ANSWER)
        self.execute = engine.runner.execute = AsyncMock(return_value={"status": "ok"})
        self.started, self.release = asyncio.Event(), asyncio.Event()
        self.delta = asyncio.Event()

        async def observe(scope, receive, send):
            # ASGITransport buffers until EOF. Observe a live frame before disconnecting.
            async def forward(message):
                if b"event: text_delta\n" in message.get("body", b""):
                    self.delta.set()
                await send(message)
            await app(scope, receive, forward)

        self.api = await self.enterAsyncContext(httpx.AsyncClient(
            base_url="http://test/v1/", transport=httpx.ASGITransport(app=observe),
            headers={"Authorization": "Bearer " + "t" * 32}))

    async def delayed(self, *args, on_text):
        on_text("收")
        self.started.set()
        await self.release.wait()
        on_text("到")
        return ANSWER

    async def send(self, mid="m", session="s", *, mode="single", background=True):
        path = f"sessions/{session}/messages" + ("?async=1" if background else "")
        async with asyncio.timeout(3):
            return await self.api.post(path, json={"message_id": mid, "text": "任务" + mid, "mode": mode})

    async def read(self, path):
        result = await self.api.get(path)
        result.raise_for_status()
        return result.json()

    async def stream(self, rid, after=0, **kwargs):
        response = await asyncio.wait_for(self.api.get(f"runs/{rid}/stream?after={after}", **kwargs), 3)
        self.assertTrue(response.headers["content-type"].startswith("text/event-stream"))
        events = []
        for frame in response.text.split("\n\n"):
            if not frame or frame.startswith(":"):
                continue
            fields = dict(line.split(": ", 1) for line in frame.splitlines())
            item = json.loads(fields["data"])
            self.assertEqual((fields["id"], fields["event"]), (str(item["seq"]), item["kind"]))
            self.assertEqual(item["run_id"], rid)
            events.append(item)
        return events

    async def test_async_idempotency_and_session_lock(self):
        self.generate.side_effect = self.delayed
        async with asyncio.timeout(3):
            pair = await asyncio.gather(self.send(), self.send())
            await self.started.wait()
            accepted, duplicate = sorted(pair, key=lambda r: -r.status_code)
            self.assertEqual((accepted.status_code, duplicate.status_code), (202, 200))
            rid = accepted.json()["id"]
            self.assertEqual(accepted.headers["location"], "/v1/runs/" + rid)
            self.assertEqual(duplicate.json()["id"], rid)
            self.assertEqual((await self.send(mode="team")).status_code, 409)
            self.assertEqual((await self.send("other")).status_code, 409)
            self.assertEqual((await self.api.post(f"runs/{rid}/resume?async=1")).status_code, 409)
            self.release.set()
            await self.stream(rid)
        self.assertEqual((await self.send()).json()["answer"], "收到")
        self.generate.assert_awaited_once()

    async def test_two_clients_resume_one_persisted_ready_run(self):
        # The daemon stopped after recording the message, before inference began.
        rid, _ = self.store.create("s", "m", "恢复", "role:main")
        self.generate.side_effect = self.delayed
        path = f"runs/{rid}/resume"
        async with asyncio.timeout(3):
            results = await asyncio.gather(self.api.post(path, headers={"Prefer": "respond-async"}),
                                           self.api.post(path + "?async=1"))
            self.assertEqual(sorted(r.status_code for r in results), [202, 409])
            self.release.set()
            events = await self.stream(rid)
        self.assertEqual(events[-1]["body"], "completed")
        self.generate.assert_awaited_once()

    async def test_vote_during_runner_cleanup(self):
        call = {"id": "c", "name": "write_file", "arguments": {"path": "x", "content": "ok"}}
        self.generate.side_effect = [({"role": "assistant", "content": "", "tool_calls": [call]},
                                      "fixture", None), ANSWER]

        async def closing(rid):
            self.started.set()
            await self.release.wait()

        self.engine.spaces.close = closing
        rid = (await self.send()).json()["id"]
        async with asyncio.timeout(3):
            await self.started.wait()
            op = (await self.read("runs/" + rid))["pending"]
            path = f"runs/{rid}/approvals/{op['id']}"
            vote = {"fingerprint": op["fingerprint"], "allow": True}
            pending = asyncio.create_task(self.api.post(path, json=vote))
            await asyncio.sleep(0)
            self.release.set()
            self.assertEqual((await pending).status_code, 200)
            self.assertEqual((await self.api.post(path, json=vote)).status_code, 409)
        self.execute.assert_awaited_once()

    async def test_concurrent_approval_dispatches_once(self):
        call = {"id": "c", "name": "write_file", "arguments": {"path": "x", "content": "ok"}}
        self.generate.side_effect = [({"role": "assistant", "content": "", "tool_calls": [call]},
                                      "fixture", None), ANSWER]
        rid = (await self.send()).json()["id"]
        waiting = await self.stream(rid)
        self.assertEqual(waiting[-1]["body"], "waiting")
        self.execute.assert_not_awaited()
        op = (await self.read("runs/" + rid))["pending"]
        path = f"runs/{rid}/approvals/{op['id']}?async=1"
        vote = {"fingerprint": op["fingerprint"], "allow": True}
        results = await asyncio.gather(self.api.post(path, json=vote), self.api.post(path, json=vote))
        self.assertEqual(sorted(r.status_code for r in results), [202, 409])
        tail = await self.stream(rid, waiting[-1]["seq"])
        self.assertEqual(tail[-1]["body"], "completed")
        self.assertEqual(sum(e["kind"] == "dispatched" for e in tail), 1)
        self.execute.assert_awaited_once_with(op["id"], call, True)
        self.assertEqual((await self.api.post(path, json=vote)).status_code, 409)

    async def test_changed_ssh_binding_is_visible_after_async_resume(self):
        ssh = self.engine.extensions.ssh = Mock()
        ssh.describe_job.return_value = {"host": "original"}
        ssh.execute_job = AsyncMock(side_effect=TimeoutError)
        self.engine.extensions.external.add("ssh_job_start")
        call = {"id": "c", "name": "ssh_job_start", "arguments": {"target": "ssh:x", "profile": "test"}}
        self.generate.return_value = ({"role": "assistant", "content": "", "tool_calls": [call]}, "fixture", None)
        run = (await self.send(background=False)).json()
        rid, op = run["id"], run["pending"]
        vote = {"fingerprint": op["fingerprint"], "allow": True}
        lost = await self.api.post(f"runs/{rid}/approvals/{op['id']}", json=vote)
        self.assertEqual(lost.json()["state"], "unknown")
        cursor = self.store.events(rid)[-1]["seq"]
        ssh.describe_job.return_value = {"host": "changed"}
        path = f"runs/{rid}/resume"
        self.assertEqual((await self.api.post(path + "?async=1")).status_code, 202)
        events = await self.stream(rid, cursor)
        error = {"operation_id": op["id"], "reason": "job_target_changed"}
        self.assertIn(error, [e["body"] for e in events if e["kind"] == "uncertain"])
        snapshot = await self.read("runs/" + rid)
        self.assertEqual(snapshot["state"], "unknown")
        self.assertEqual(snapshot["failure"], error | {"request_id": run["request_id"]})
        self.assertEqual((await self.api.post(path)).status_code, 409)
        ssh.execute_job.assert_awaited_once()
        ssh.reconcile_job.assert_not_called()
        self.generate.assert_awaited_once()

    async def test_disconnect_and_last_event_id_replay(self):
        self.generate.side_effect = self.delayed
        rid = (await self.send()).json()["id"]
        subscriber = asyncio.create_task(self.api.get(f"runs/{rid}/stream"))
        await asyncio.wait_for(self.delta.wait(), 3)
        subscriber.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await subscriber
        prefix = await self.read(f"runs/{rid}/events")
        cursor = prefix[-1]["seq"]
        self.assertEqual(prefix[-1]["body"], "收")
        self.release.set()
        tail = await self.stream(rid, headers={"Last-Event-ID": str(cursor)})
        self.assertEqual(tail, await self.read(f"runs/{rid}/events?after={cursor}"))
        self.assertEqual(prefix + tail, await self.read(f"runs/{rid}/events"))
        self.assertEqual("".join(e["body"] for e in prefix + tail if e["kind"] == "text_delta"), "收到")
        self.assertEqual(tail[-1]["body"], "completed")
        self.assertEqual(await self.stream(rid, tail[-1]["seq"]), [])
        self.generate.assert_awaited_once()

    async def test_sync_request_cancellation_does_not_cancel_run(self):
        self.generate.side_effect = self.delayed
        client = asyncio.create_task(self.send(background=False))
        await asyncio.wait_for(self.started.wait(), 3)
        client.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await client
        rid = (await self.read("sessions/s/runs?message_id=m"))[0]["id"]
        self.release.set()
        await self.stream(rid)
        self.assertEqual((await self.read("runs/" + rid))["answer"], "收到")
        self.generate.assert_awaited_once()

    async def test_explicit_cancel_ends_live_sync_request_without_replay(self):
        self.generate.side_effect = self.delayed
        client = asyncio.create_task(self.send(background=False))
        await asyncio.wait_for(self.started.wait(), 3)
        rid, = (await self.read("activity"))["runs"]
        result = await self.api.post("runs/" + rid + "/cancel")
        self.assertEqual(result.json()["state"], "cancelled")
        self.assertEqual((await client).json()["state"], "cancelled")
        events = await self.stream(rid)
        self.assertEqual(events[-1]["body"], "cancelled")
        self.assertEqual((await self.read("activity"))["runs"], [])
        self.assertEqual((await self.send()).json()["state"], "cancelled")
        self.generate.assert_awaited_once()
        self.execute.assert_not_awaited()

    async def test_cancel_during_write_waits_for_receipt_and_skips_next_op(self):
        calls = [{"id": p, "name": "write_file", "arguments": {"path": p, "content": "1"}} for p in ("a", "b")]
        self.generate.return_value = ({"role": "assistant", "content": "", "tool_calls": calls}, "fixture", None)

        async def delayed_write(*args):
            self.started.set()
            await self.release.wait()
            return {"status": "ok"}

        self.execute.side_effect = delayed_write
        run = (await self.send(background=False)).json()
        op, rid = run["pending"], run["id"]
        await self.api.post(f"runs/{rid}/approvals/{op['id']}?async=1",
                            json={"allow": True, "fingerprint": op["fingerprint"]})
        await asyncio.wait_for(self.started.wait(), 3)
        pending = (await self.api.post(f"runs/{rid}/cancel")).json()
        self.assertTrue(pending["cancel_requested"])
        self.assertEqual(pending["pending"]["state"], "dispatching")
        self.release.set()
        events = await self.stream(rid)
        self.assertEqual([e["body"]["status"] for e in events if e["kind"] == "tool_result"], ["ok"])
        self.assertEqual(events[-1]["body"], "cancelled")
        self.assertIsNone((await self.read("runs/" + rid))["pending"])
        self.execute.assert_awaited_once()

    async def test_incomplete_compensation_stops_before_model_retry(self):
        call = {"id": "c", "name": "write_file", "arguments": {"path": "x", "content": "a"}}
        self.generate.return_value = ({"role": "assistant", "content": "", "tool_calls": [call]}, "fixture", None)
        self.execute.return_value = {"status": "failed", "error": "compensation_failed"}
        run = (await self.send(background=False)).json()
        op = run["pending"]
        path = "runs/" + run["id"]
        result = (await self.api.post(path + "/approvals/" + op["id"],
                                      json={"allow": True, "fingerprint": op["fingerprint"]})).json()
        self.assertEqual(result["state"], "unknown")
        self.assertEqual(result["failure"]["reason"], "compensation_failed")
        await self.api.post(path + "/resume")
        self.execute.assert_awaited_once()
        self.generate.assert_awaited_once()

    async def test_shutdown_does_not_consume_an_approval(self):
        run = (await self.api.post("tests")).json()
        rid = run["id"]
        await self.api.post("shutdown")
        self.assertEqual((await self.read("runs/" + rid))["pending"], run["pending"])
        self.assertEqual((await self.send()).status_code, 503)
        self.execute.assert_not_awaited()

    async def test_sessions_and_history_use_latest_activity(self):
        first = (await self.send("first", background=False)).json()
        await self.send("middle", "other", background=False)
        last = (await self.send("last", background=False)).json()
        recent, = await self.read("sessions?limit=1")
        self.assertEqual((recent["session"], recent["run_count"], recent["run_id"]), ("s", 2, last["id"]))
        self.assertEqual((await self.read("sessions?limit=1&offset=1"))[0]["session"], "other")
        path = "sessions/s/runs?"
        self.assertEqual((await self.read(path + "limit=1"))[0]["id"], last["id"])
        earlier = await self.read(path + "offset=1&limit=1")
        self.assertEqual(earlier[0]["id"], first["id"])
        self.assertEqual(earlier, await self.read(path + "message_id=first"))
        self.assertEqual(await self.read(path + "message_id=middle"), [])
        for path in ("sessions?limit=201", "sessions/s/runs?offset=-1"):
            self.assertEqual((await self.api.get(path)).status_code, 400)
