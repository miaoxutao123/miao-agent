"""Exercise grant limits against real isolated runners with scripted model responses."""
import asyncio
import threading
import time
import unittest
from unittest.mock import patch

import test_parallel as cases
from miao.clients import Runner


class WatchTests(unittest.IsolatedAsyncioTestCase):
    parent = cases.ParallelTests
    get, post, vote, events = parent.get, parent.post, parent.vote, parent.events
    create, generate, wait, run_view = parent.create, parent.generate, parent.wait, parent.run_view

    async def asyncSetUp(self):
        await self.parent.asyncSetUp(self)
        self.service = self.api._transport.app.state.watch
        self.body.update(concurrency=1)
        self.group = await self.create()
        self.route = self.path + "/watch"
        self.start = {"action": "start", "minutes": 60, "revision": 0, "test_profile": "python_unittest",
                      "max_approvals": 4, "paths": ["pair.py"]}

    async def until(self, state):
        async with asyncio.timeout(35):
            while True:
                data = await self.get(self.route)
                if data["state"] == state:
                    return data
                self.assertEqual(data["state"], "active", data)
                await asyncio.sleep(.08)

    async def test_close_waits_for_an_inflight_check_without_authorizing(self):
        entered, release = asyncio.Event(), threading.Event()
        loop = asyncio.get_running_loop()

        def busy(*args):
            loop.call_soon_threadsafe(entered.set)
            release.wait(10)

        with patch.object(self.service, "verify", side_effect=busy):
            await self.post(self.route, self.start)
            await asyncio.wait_for(entered.wait(), 15)
            close = asyncio.create_task(self.service.close())
            try:
                await asyncio.sleep(.08)
                self.assertFalse(close.done())
            finally:
                release.set()
                await close
        self.assertEqual((await self.get(self.route))["used"], 0)
        self.assertEqual((await self.get(self.path))["state"], "waiting")

    async def test_one_grant_spans_all_members_only(self):
        await self.post(self.route, self.start)
        result = await self.until("finished")
        self.assertEqual(result["used"], 4)
        self.assertTrue(result["ended_at"] >= result["started_at"])
        self.assertEqual([e["result"] for e in result["receipts"] if e["kind"] == "test_result"], [0, 0])
        self.assertEqual({e["task"] for e in result["receipts"]}, {"one", "two"})
        self.assertEqual(result["receipts"], sorted(result["receipts"], key=lambda e: e["seq"], reverse=True))
        self.assertEqual([e["name"] for e in reversed(result["history"])], ["edit_files", "bg_start"] * 2)
        self.assertEqual(len({r["operation_id"] for r in result["history"]}), 4)
        for item in (await self.get(self.path))["tasks"]:
            run = await self.run_view(item)
            self.assertEqual([e["actor"] for e in await self.events(run, "approval")], ["watch", "watch"])
        self.assertEqual((await self.get(self.path))["state"], "ready_to_merge")
        self.assertEqual(self.source.read_bytes(), b"LEFT = 0\nRIGHT = 0\n")
        self.assertEqual((await self.api.post(self.route, json=self.start)).status_code, 409)

    async def test_wrong_scope_and_digest_leave_original_approval(self):
        group = await self.wait("waiting")
        before = await self.run_view(group["tasks"][0])
        for spec in ({"paths": ["test_pair.py"]}, {"outputs": {"pair.py": "0"*64}}):
            await self.post(self.route, self.start | spec)
            self.assertEqual((await self.until("attention"))["used"], 0)
            self.assertEqual((await self.run_view(group["tasks"][0]))["pending"], before["pending"])
        await self.post(self.path + "/cancel")

    async def test_budget_leaves_test_waiting_and_stop_preserves_receipts(self):
        await self.post(self.route, self.start | {"max_approvals": 1})
        state = await self.until("attention")
        self.assertEqual(state["used"], 1)
        self.assertEqual((await self.get(self.path))["tasks"][0]["pending"], "bg_start")
        watch = await self.post(self.route, self.start | {"delay_seconds": 60})
        self.assertEqual((await self.api.post(self.route, json={"action": "stop", "id": state["id"]})).status_code, 409)
        stopped = await self.post(self.route, {"action": "stop", "id": watch["id"]})
        self.assertEqual((stopped["state"], stopped["used"]), ("stopped", 0))
        self.assertEqual((await self.get(self.path))["tasks"][0]["pending"], "bg_start")
        await self.post(self.path + "/cancel")

    async def test_reject_stale_graph_unknown_paths_and_expiry(self):
        await self.wait("waiting")
        for updates in ({"paths": ["*.py"]}, {"revision": 5}, {"test_profile": "cargo"}):
            self.assertEqual((await self.api.post(self.route, json=self.start | updates)).status_code, 409)
        with self.store.db:
            self.assertFalse(self.service.active())
        watch = await self.post(self.route, self.start | {"delay_seconds": 60})
        self.assertEqual((await self.api.post(self.route, json=self.start)).status_code, 409)
        with self.store.db:
            self.store.db.execute("UPDATE parallel_watches SET expires_at=?", (int(time.time())-1,))
        self.service.changed.set()
        self.assertEqual((await self.until("expired"))["id"], watch["id"])
        self.assertEqual((await self.get(self.path))["tasks"][0]["pending"], "edit_files")
        await self.post(self.path + "/cancel")

    async def two_waiting(self):
        await self.wait("waiting")
        await self.post(self.path + "/cancel")
        self.body.update(message_id="concurrent", concurrency=2)
        self.group = await self.create()
        self.route = self.path + "/watch"
        group = await self.wait("waiting")
        self.assertEqual([t["pending"] for t in group["tasks"]], ["edit_files"] * 2)
        return group["tasks"]

    async def test_original_edits_precede_follow_up_tests_when_budget_is_shared(self):
        await self.two_waiting()
        await self.post(self.route, self.start | {"max_approvals": 2})
        state = await self.until("attention")
        self.assertEqual({e["task"] for e in state["history"]}, {"one", "two"})
        self.assertEqual([e["name"] for e in state["history"]], ["edit_files"] * 2)
        group = await self.wait("waiting")
        self.assertEqual([t["pending"] for t in group["tasks"]], ["bg_start"] * 2)
        await self.post(self.path + "/cancel")

    async def stop_before_dispatch(self, *, owner):
        member = (await self.wait("waiting"))["tasks"][0]
        before = await self.run_view(member)
        entered, release = asyncio.Event(), asyncio.Event()
        spaces = self.service.groups.spaces
        original = spaces.open

        async def hold(rid):
            entered.set()
            await release.wait()
            await original(rid)

        with patch.object(spaces, "open", side_effect=hold):
            watch = await self.post(self.route, self.start | {"delay_seconds": 60 if owner else 0})
            if owner:
                await self.vote(before, True, background=True)
            await asyncio.wait_for(entered.wait(), 10)
            try:
                self.assertEqual((await self.run_view(member))["pending"]["state"], "approved")
                await self.post(self.route, {"action": "stop", "id": watch["id"]})
            finally:
                release.set()
            await self.wait("waiting")
        current = await self.run_view(member)
        revoked = await self.events(before, "watch_revoked")
        if owner:
            self.assertFalse(revoked)
        else:
            self.assertEqual(current["pending"], before["pending"])
            self.assertEqual(revoked, [{"operation_id": before["pending"]["id"], "watch_id": watch["id"]}])
            self.assertFalse(await self.events(before, "isolated_change"))
            current = await self.vote(before, True)
        self.assertEqual(current["pending"]["body"]["name"], "bg_start")
        self.assertEqual(len(await self.events(before, "isolated_change")), 1)
        await self.post(self.path + "/cancel")

    async def test_stop_before_claim_preserves_original_approval(self):
        await self.stop_before_dispatch(owner=False)

    async def test_stop_does_not_revoke_owner_approval(self):
        await self.stop_before_dispatch(owner=True)

    async def test_stop_after_claim_does_not_repeat_or_lose_receipt(self):
        member = (await self.wait("waiting"))["tasks"][0]
        before = await self.run_view(member)
        entered, release = asyncio.Event(), asyncio.Event()
        original = Runner.execute

        async def hold(runner, oid, call, approved):
            if oid == before["pending"]["id"]:
                entered.set()
                await release.wait()
            return await original(runner, oid, call, approved)

        with patch.object(Runner, "execute", hold):
            watch = await self.post(self.route, self.start)
            await asyncio.wait_for(entered.wait(), 10)
            try:
                self.assertEqual((await self.run_view(member))["pending"]["state"], "dispatching")
                await self.post(self.route, {"action": "stop", "id": watch["id"]})
            finally:
                release.set()
            await self.wait("waiting")
        self.assertFalse(await self.events(before, "watch_revoked"))
        self.assertEqual(len(await self.events(before, "isolated_change")), 1)
        self.assertEqual((await self.run_view(member))["pending"]["body"]["name"], "bg_start")
        await self.post(self.path + "/cancel")

    async def test_stopped_snapshot_cannot_recover_or_start_queued_work(self):
        member = (await self.wait("waiting"))["tasks"][0]
        pending = (await self.run_view(member))["pending"]
        await self.service.close()
        watch = await self.post(self.route, self.start)
        row, = self.service.active()
        self.store.decide(member["run_id"], pending["id"], pending["fingerprint"], False)
        self.assertEqual((await self.get(self.path))["state"], "paused")
        await self.post(self.route, {"action": "stop", "id": watch["id"]})
        with patch.object(self.service.groups, "tick") as tick:
            await self.service.advance(row)
            tick.assert_not_called()
        self.assertFalse(self.service.dispatch.tasks)
        await self.post(self.path + "/cancel")

    async def restart_before_claim(self, *, expired):
        member = (await self.wait("waiting"))["tasks"][0]
        before = await self.run_view(member)
        await self.service.close()
        await self.post(self.route, self.start | {"max_approvals": 1})
        row, = self.service.active()

        # Persist the decision, then interrupt before the scheduled engine task can claim it.
        def decide_only(rid, approval):
            self.store.decide(rid, *approval)

        with patch.object(self.service.dispatch, "schedule", side_effect=decide_only):
            await self.service.advance(row)
        self.assertEqual(self.store.pending(before["id"])["state"], "approved")
        if expired:
            with self.store.db:
                self.store.db.execute("UPDATE parallel_watches SET expires_at=0 WHERE id=?", (row["id"],))
        app = cases.base.build_app(self.root, self.root.parent / "flow.db", cases.base.BINARY,
                                   "http://127.0.0.1", "test", "G" * 32, "A" * 32, context_tokens=0)
        async with app.router.lifespan_context(app):
            app.state.engine.gateway.generate = self.model
            state = await self.until("expired" if expired else "attention")
            self.assertEqual(state["used"], 1)
        current = await self.run_view(member)
        if expired:
            self.assertEqual(current["pending"], before["pending"])
            self.assertFalse(await self.events(before, "isolated_change"))
        else:
            self.assertEqual(current["pending"]["body"]["name"], "bg_start")
            self.assertEqual(len(await self.events(before, "isolated_change")), 1)
        await self.post(self.path + "/cancel")

    async def test_cold_expired_grant_returns_to_the_same_approval(self):
        await self.restart_before_claim(expired=True)

    async def test_cold_live_grant_dispatches_exactly_once(self):
        await self.restart_before_claim(expired=False)

    async def change_during_verification(self, action):
        if action == "cancel_sibling":
            await self.two_waiting()
        await self.wait("waiting")
        entered = asyncio.Event()
        release = asyncio.Event()
        loop = asyncio.get_running_loop()

        def delay(rid, *args):
            self.checking = rid
            loop.call_soon_threadsafe(entered.set)
            asyncio.run_coroutine_threadsafe(release.wait(), loop).result(10)

        with patch.object(self.service, "verify", side_effect=delay):
            watch = await self.post(self.route, self.start)
            await asyncio.wait_for(entered.wait(), 5)
            try:
                if action == "revise":
                    await self.post(self.path + "/revise", {"revision": 0, "message_id": "amend",
                                                            "dependencies": {"two": ["one"]}})
                elif action == "cancel_sibling":
                    sibling = next(t for t in (await self.get(self.path))["tasks"] if t["run_id"] != self.checking)
                    await self.post("runs/" + sibling["run_id"] + "/cancel")
                else:
                    await self.post(self.route, {"action": "stop", "id": watch["id"]})
            finally:
                release.set()
            if action != "stop":
                await self.until("attention")
            await asyncio.sleep(.1)
        self.assertEqual((await self.get(self.route))["used"], 0)
        self.assertEqual((await self.get("runs/" + self.checking))["pending"]["body"]["name"], "edit_files")
        await self.post(self.path + "/cancel")

    async def test_active_grant_does_not_resubmit_expired_operation(self):
        await self.wait("waiting")
        with self.store.db:
            self.store.db.execute("UPDATE operations SET expires=0 WHERE state='waiting'")
        await self.post(self.route, self.start)
        result = await self.until("attention")
        self.assertEqual(result["used"], 0)
        self.assertIn("原审批已过期", result["reason"])
        self.assertEqual((await self.get(self.path))["tasks"][0]["pending"], "edit_files")
        await self.post(self.path + "/cancel")

    async def test_stop_during_git_verification_revokes_claim(self):
        await self.change_during_verification("stop")

    async def test_revise_during_git_verification_invalidates_grant(self):
        await self.change_during_verification("revise")

    async def test_cancelled_sibling_during_git_verification_stops_approval(self):
        await self.change_during_verification("cancel_sibling")

    async def test_cancel_requested_while_dispatching_stops_sibling_before_receipt(self):
        first, other = await self.two_waiting()
        await self.service.close()
        run = await self.run_view(first)
        entered, release = asyncio.Event(), asyncio.Event()
        original = Runner.execute

        async def hold(runner, oid, call, approved):
            if oid == run["pending"]["id"]:
                entered.set()
                await release.wait()
            return await original(runner, oid, call, approved)

        with patch.object(Runner, "execute", hold):
            watch = await self.post(self.route, self.start)
            await self.vote(run, True, background=True)
            try:
                await asyncio.wait_for(entered.wait(), 10)
                await self.post("runs/" + first["run_id"] + "/cancel")
                self.assertEqual((await self.run_view(first))["pending"]["state"], "dispatching")
                self.assertFalse(self.service.can_dispatch(watch["id"]))
                self.assertEqual((await self.get(self.route))["state"], "attention")
                self.assertEqual((await self.run_view(other))["pending"]["state"], "waiting")
            finally:
                release.set()
        await self.post(self.path + "/cancel")
