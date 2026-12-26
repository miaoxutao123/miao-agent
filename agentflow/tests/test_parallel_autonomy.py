"""Opt-in recovery with real Git/Rust jobs and a scripted planner and replacement worker."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, Mock, patch

import test_parallel as base
from miao.orchestration import _repair, graph
from miao.parallel import Parallel
from miao.store import Conflict


class PolicyTests(unittest.TestCase):
    def test_grant_requires_explicit_candidates_and_budget(self):
        group = {"auto_retry": True, "max_retries": 3, "retries_left": 1, "tasks": [{"id": "a", "model": "small"}]}
        policy = {"planner": "model:plan", "takeover": "large"}
        self.assertIsNone(Parallel.autonomy_policy(group, None))
        self.assertEqual(Parallel.autonomy_policy(group, policy),
                         {"planner": "plan", "takeover": "large", "decompose": False, "rewire": False})
        for denied in ({"auto_retry": False}, {"max_retries": 2}, {"retries_left": 0}, {"tasks": [{"id": "a"}]}):
            with self.assertRaises(Conflict):
                Parallel.autonomy_policy(group | denied, policy)
        for invalid in ({"planner": "plan"}, {"decompose": True}, policy | {"rewire": 1},
                        policy | {"takeover": "role:code"}, policy | {"unrestricted": True}):
            with self.assertRaises(ValueError):
                Parallel.autonomy_policy(group, invalid)

    def test_automatic_split_keeps_original_inputs_and_refuses_unauthorized_ones(self):
        item = {"id": "x", "run_id": "id", "text": "x", "depends_on": ["base"], "model": "fixed", "analysis": {}}
        group = {"tasks": [item], "revision": 2, "retries_left": 1, "decomposition_limit": 3, "retired_task_ids": []}
        payload = {"reason": "repair", "tasks": [{"id": "y", "text": "y", "model": "unauthorized"},
                                                  {"id": "z", "text": "z"}], "depends_on": ["extra"]}
        msg = {"content": json.dumps(payload)}
        plan = _repair(group, item, msg, decompose=True, inputs=["extra"])
        self.assertEqual(plan["depends_on"], ["base", "extra"])
        self.assertEqual({t["model"] for t in plan["tasks"]}, {"fixed"})
        with self.assertRaises(Conflict):
            _repair(group, item, msg, decompose=True, inputs=[])


class AutonomyTests(unittest.IsolatedAsyncioTestCase):
    parent = base.ParallelTests
    get, post, create, wait = parent.get, parent.post, parent.create, parent.wait

    async def asyncSetUp(self):
        await self.parent.asyncSetUp(self)
        self.groups = self.api._transport.app.state.parallel
        self.engine = self.groups.dispatch.engine
        self.engine.gateway.info = AsyncMock(return_value={"planner": {"tools": False}, "worker": {"tools": True},
                                                          "strong": {"tools": True}})
        self.body.update(deferred=True, max_retries=3, max_reworks=0, auto_retry=True, concurrency=1)
        for task in self.body["tasks"]:
            task["model"] = "worker"
        self.changes.update(two=("RIGHT = 0", "RIGHT = 0 # must inherit LEFT"),
                            x=("RIGHT = 0", "RIGHT = 2"), y=("LEFT = 1", "LEFT = 3"))
        self.plan = {"reason": "need left", "depends_on": ["one"], "model": "ungranted", "text": "right",
                     "tasks": [{"id": "x", "text": "right", "model": "ungranted"}, {"id": "y", "text": "left"}]}
        self.planned = 0
        self.entered, self.release = asyncio.Event(), asyncio.Event()
        self.release.set()
        self.group = await self.create()
        self.gid = self.group["id"]
        self.policy = {"planner": "planner", "decompose": True, "rewire": True, "takeover": "strong"}
        self.grant = {"action": "start", "revision": 0, "test_profile": "python_unittest",
                      "minutes": 20, "paths": ["pair.py"], "max_approvals": 12, "autonomy": self.policy}

    async def generate(self, request, selector, messages, tools=None, **options):
        if selector == "model:planner":
            self.planned += 1
            self.assertEqual(tools, [])
            self.assertEqual(json.loads(messages[-1]["content"])["approved_inputs"], ["one"])
            self.entered.set()
            await self.release.wait()
            msg = base.say(json.dumps(self.plan))[0]
            return msg, "planner", None
        answer = await self.parent.generate(self, request, selector, messages, tools, **options)
        return answer[0], selector.removeprefix("model:"), None

    async def until(self, state):
        async with asyncio.timeout(120):
            while True:
                group = await self.get(self.path)
                if group["watch"]["state"] == state:
                    return group
                self.assertEqual(group["watch"]["state"], "active", group["watch"]["reason"])
                await asyncio.sleep(.08)

    async def test_deferred_creation_and_revision_do_not_schedule(self):
        self.assertEqual(self.group["state"], "paused")
        self.assertFalse(self.groups.members(self.gid))
        self.assertTrue(graph(self.body)["deferred"])
        with self.assertRaises(ValueError):
            graph(self.body | {"deferred": 1})
        await self.post(self.path + "/revise", {"message_id": "later", "revision": 0, "dependencies": {"two": ["one"]}})
        self.groups.tick(self.gid)
        self.assertFalse(self.groups.members(self.gid))
        self.model.assert_not_awaited()
        with patch.object(self.groups.dispatch, "schedule") as schedule:
            await self.post(self.path + "/resume")
            schedule.assert_called_once()
        await self.post(self.path + "/cancel")

    async def test_automatic_split_rewire_takeover_preserves_success_and_receipt(self):
        for policy in ({"planner": "hidden"}, {"takeover": "planner"}):
            bad = self.grant | {"autonomy": self.policy | policy}
            self.assertEqual((await self.api.post(self.path + "/watch", json=bad)).status_code, 409)
        grant = await self.post(self.path + "/watch", self.grant)
        group = await self.until("finished")
        self.assertEqual((group["state"], group["revision"], group["retries_left"]), ("ready_to_merge", 3, 0))
        self.assertEqual((self.planned, group["watch"]["used"]), (1, 12))
        action, = group["automations"]
        old = group["decompositions"][0]["original"]
        self.assertEqual(action["watch_id"], grant["id"])
        self.assertEqual(action["job_id"], old["analysis"]["test"]["job_id"])
        self.assertEqual(self.store.last(old["run_id"], "autonomy"), action)
        self.assertEqual((action["before"], action["depends_on"], action["children"]), ([], ["one"], ["x", "y"]))
        self.assertEqual((action["kind"], action["model"], action["planner"]), ("decompose", "strong", "planner"))
        self.assertEqual(group["tasks"][0]["attempt"], 1)
        for task in group["tasks"][1:]:
            self.assertEqual((task["model"], task["depends_on"]), ("strong", ["one"]))
            self.assertEqual(self.store.run(task["run_id"])["selector"], "model:strong")
        self.assertEqual(Parallel(self.groups.dispatch).view(self.gid)["automations"], [action])
        self.assertFalse(await self.groups.adapt(self.gid, self.policy, grant["id"], lambda: True))
        await self.post(self.path + "/discard")

    async def test_revoked_while_planning_does_not_change_graph(self):
        self.release.clear()
        grant = await self.post(self.path + "/watch", self.grant)
        try:
            await asyncio.wait_for(self.entered.wait(), timeout=90)
            state = await self.get(self.path)
            self.assertEqual(state["revision"], 2)
            await self.post(self.path + "/watch", {"action": "stop", "id": grant["id"]})
        finally:
            self.release.set()
        async with asyncio.timeout(5):
            while grant["id"] in self.api._transport.app.state.watch.advancing:
                await asyncio.sleep(.02)
        group = await self.get(self.path)
        self.assertEqual((group["revision"], group["retries_left"], group["automations"]), (2, 1, []))
        self.assertEqual(group["watch"]["state"], "stopped")
        with self.assertRaises(Conflict):
            await self.groups.adapt(self.gid, self.policy, "different-grant", lambda: True)
        self.assertEqual(self.planned, 1)
        await self.post(self.path + "/discard")

    async def test_revocation_before_preflight_avoids_sending_failure_evidence(self):
        self.engine.context_tokens = 8192
        self.engine.gateway.measure = AsyncMock()
        task = self.group["tasks"][0] | {"run_id": "failure", "can_retry": True}
        current = Mock(side_effect=[self.group | {"tasks": [task]}, Conflict("revoked")])
        with self.assertRaisesRegex(Conflict, "revoked"):
            await self.groups.plan({"message_id": "stale", "task": "one", "run_id": "failure", "model": "planner"},
                                   gid=self.gid, read_group=current, inputs=[])
        self.engine.gateway.measure.assert_not_awaited()
        self.model.assert_not_awaited()

    async def test_rewire_without_split_ignores_model_suggested_by_planner(self):
        self.policy.update(decompose=False, takeover=None)
        await self.post(self.path + "/watch", self.grant)
        group = await self.until("finished")
        action, = group["automations"]
        self.assertEqual((action["kind"], action["model"], action["children"]), ("retry", "worker", []))
        self.assertEqual((group["watch"]["used"], group["revision"], group["retries_left"]), (10, 3, 0))
        first, repaired = group["tasks"]
        self.assertEqual(first["attempt"], 1)
        self.assertEqual((repaired["attempt"], repaired["depends_on"]), (4, ["one"]))
        self.assertEqual(self.store.run(repaired["run_id"])["selector"], "model:worker")
        self.assertEqual(repaired["strategy"]["mode"], "rewire")
        await self.post(self.path + "/discard")
