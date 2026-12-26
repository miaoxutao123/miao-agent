"""Advance the supervisor wall clock only. No system time changes."""
import asyncio
import time
from unittest.mock import patch, AsyncMock
import unittest

import test_parallel as cases


class Overnight(unittest.IsolatedAsyncioTestCase):
    parent = cases.ParallelTests
    get, post, vote = parent.get, parent.post, parent.vote
    create, generate, wait, run_view = parent.create, parent.generate, parent.wait, parent.run_view

    async def asyncSetUp(self):
        await self.parent.asyncSetUp(self)
        self.service = self.api._transport.app.state.watch
        await self.service.close()
        self.body.update(deferred=True, concurrency=1)
        self.group = await self.create()
        self.route = self.path + "/watch"
        self.start = {"action": "start", "minutes": 60, "revision": 0, "test_profile": "python_unittest",
                      "max_approvals": 4, "paths": ["pair.py"], "idle_minutes": 5}
        self.assertFalse(self.service.groups.members(self.group["id"]))

    async def test_eight_hour_delay_and_missed_deadline(self):
        start = int(time.time()) + 8 * 3600
        watch = await self.post(self.route, self.start | {"start_at": start})
        self.assertEqual(watch["next_start_at"], start)
        row, = self.service.active()
        with patch("miao.watch.time") as clock:
            clock.time.return_value = start - 1
            await self.service.advance(row)
            self.assertFalse(self.service.dispatch.tasks)
            self.assertEqual(self.service.view(self.group["id"])["idle_until"], start + 300)
            clock.time.return_value = start + 3601
            await self.service.advance(row)
        self.assertEqual((await self.get(self.route))["state"], "expired")
        self.assertFalse(self.service.groups.members(self.group["id"]))
        self.model.assert_not_called()

    async def test_activation_at_boundary_and_idle_cutoff_are_independent_of_polling(self):
        start = int(time.time()) + 8 * 3600
        await self.post(self.route, self.start | {"start_at": start})
        row, = self.service.active()
        with patch("miao.watch.time") as clock:
            clock.time.return_value = start
            await self.service.advance(row)
            self.assertEqual(len(self.service.dispatch.tasks), 1)
        await self.wait("waiting")
        with patch("miao.watch.time") as clock:
            clock.time.return_value = start + 301
            self.assertFalse(self.service.can_dispatch(row["id"]))
        self.assertEqual((await self.get(self.route))["state"], "attention")
        self.assertEqual((await self.get(self.route))["used"], 0)
        await self.post(self.path + "/cancel")

    async def test_slow_group_does_not_block_a_second_group(self):
        first = self.group["id"]
        second = await self.post("parallel", self.body | {"message_id": "other"})
        other = "parallel/" + second["id"]
        await self.post(self.route, self.start)
        await self.post(other + "/watch", self.start)
        blocked = asyncio.Event()
        entered = []
        original = self.service.advance

        async def slow(row):
            if row["group_id"] == first:
                entered.append(row["id"])
                await blocked.wait()
            else:
                await original(row)

        with patch.object(self.service, "advance", side_effect=slow):
            self.service.start()
            async with asyncio.timeout(35):
                while (await self.get(other + "/watch"))["used"] < 1:
                    await asyncio.sleep(.1)
            self.assertEqual(len(entered), 1)
            await self.service.close()
        await self.post(self.path + "/cancel")
        await self.post(other + "/cancel")

    async def test_policy_refuses_invisible_or_text_only_takeover(self):
        self.api._transport.app.state.engine.gateway.info = AsyncMock(
            return_value={"local": {"tools": True}, "text": {"tools": False}})
        self.body.update(message_id="ready", auto_retry=True, max_retries=3)
        for t in self.body["tasks"]:
            t["model"] = "local"
        group = await self.create()
        url = "parallel/" + group["id"] + "/watch"
        for worker in ("text", "absent"):
            res = await self.api.post(url, json=self.start | {"autonomy": {"planner": "local", "takeover": worker}})
            self.assertEqual(res.status_code, 409)
        self.assertFalse(self.service.active())
