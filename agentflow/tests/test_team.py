"""Exercise the team coordinator with scripted model and tool receipts."""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock

from miao.clients import GatewayFailure
from miao.engine import Engine
from miao.store import Conflict, Store
from miao.team import run_team


def reply(text="", calls=()):
    return ({"role": "assistant", "content": text, "tool_calls": list(calls)}, "qwen4", {"total_tokens": 50})


def call(name, **arguments):
    return {"id": "c1", "name": name, "arguments": arguments}


def plan(*tasks):
    return reply(calls=[call("assign_tasks", tasks=list(tasks))])


class TeamTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = Store(":memory:", Path.cwd(), "test")
        self.addCleanup(self.store.db.close)
        self.gateway = AsyncMock()
        self.runner = AsyncMock()
        self.engine = Engine(self.store, self.gateway, self.runner, context_tokens=None)
        self.engine.generation_lock = asyncio.Semaphore(1)
        self.gateway.measure.return_value = {"count_method": "strata", "window_tokens": 262144,
                                             "input_tokens": 200, "max_output_tokens": 2048}
        rid, _ = self.store.create("team", "1", "read left and right", "role:code")
        self.run_row = self.store.run(rid)

    def events(self, name):
        return [e["body"] for e in self.store.events(self.run_row["id"]) if e["kind"] == "team_" + name]

    async def team(self):
        return await run_team(self.engine, self.run_row)

    async def test_parallel_reads_isolated_context_and_ordered_evidence(self):
        readings = set()
        both_started = asyncio.Event()
        histories = {}
        slot_counts = []
        active = 0

        async def generate(request, selector, messages, tools):
            nonlocal active
            active += 1
            slot_counts.append(active)
            await asyncio.sleep(0)
            active -= 1
            if tools[0]["name"] == "assign_tasks":
                return plan("left", "right")
            task = messages[1]["content"]
            if messages[-1]["role"] == "user":
                return reply(calls=[call("read_file", path=task)])
            histories[task] = messages
            return reply("report_" + task)

        async def execute(op, tool, approved):
            task = tool["arguments"]["path"]
            readings.add(task)
            if len(readings) == 2:
                both_started.set()
            await asyncio.wait_for(both_started.wait(), timeout=2)
            return {"status": "ok", "result": {"text": "private_" + task, "sha256": "sha_" + task}}

        self.gateway.generate.side_effect = generate
        self.runner.execute.side_effect = execute
        summary = await self.team()
        self.assertEqual(max(slot_counts), 1)
        self.assertEqual(len(histories), 2)
        for own, other in (("left", "right"), ("right", "left")):
            messages = histories[own]
            self.assertIn("private_" + own, messages[-1]["content"])
            self.assertNotIn(other, json.dumps(messages))
            self.assertEqual(messages[-1]["tool_call_id"], messages[-2]["tool_calls"][0]["id"])
            self.assertIn("sha_" + own, summary)
            self.assertNotIn("private_" + own, summary)
        self.assertLess(summary.index("report_left"), summary.index("report_right"))
        for args in self.runner.execute.await_args_list:
            self.assertIs(args.args[2], False)
        self.assertEqual(self.gateway.measure.await_count, 5)
        self.assertEqual(len({e["request_id"] for e in self.events("request")}), 5)
        self.assertEqual(len(self.events("model")), 5)
        self.assertEqual(len(self.events("tool")), 2)
        for query in self.gateway.generate.await_args_list[1:]:
            self.assertEqual(query.args[1], "role:code")
            self.assertEqual({t["name"] for t in query.kwargs["tools"]}, {"read_file", "glob", "grep"})

    async def test_reject_entire_batch_if_one_tool_is_not_read_only(self):
        self.gateway.generate.side_effect = [
            plan("inspect", "report"),
            reply(calls=[call("glob", pattern="*"), call("write_file", path="x", content="y")]),
            reply("evidence")]
        summary = await self.team()
        self.assertIn("invalid read-only call", summary)
        self.assertIn("evidence", summary)
        self.runner.execute.assert_not_called()
        self.assertEqual([e["agent"] for e in self.events("agent") if e["state"] == "failed"], ["A1"])
        self.assertFalse(self.store.pending(self.run_row["id"]))

    async def test_lost_receipt_does_not_replay_or_hide_other_worker(self):
        self.gateway.generate.side_effect = [
            plan("a", "b", "c"), GatewayFailure("transport_error"), reply("retained"),
            reply(calls=[call("read_file", path="x")])]
        self.runner.execute.side_effect = OSError("private diagnostic")
        summary = await self.team()
        self.assertIn("retained", summary)
        self.assertNotIn("private diagnostic", summary)
        unknown = [e for e in self.events("agent") if e["state"] == "unknown"]
        self.assertEqual([e["error"] for e in unknown], ["transport_error", "OSError"])
        self.assertEqual(self.gateway.generate.await_count, 4)
        self.assertEqual(self.runner.execute.await_count, 1)

    async def test_invalid_plan_never_creates_workers(self):
        for invalid in (plan("a"), plan("a", "a"), plan(*"abcde"), reply("no tasks"),
                        reply(calls=[call("exec_shell", profile="python_version")])):
            self.gateway.generate.return_value = invalid
            with self.assertRaises(Conflict):
                await self.team()
        self.assertEqual(self.events("agent"), [])
        self.runner.execute.assert_not_called()

    async def test_no_read_on_final_turn(self):
        self.runner.execute.return_value = {"status": "ok", "result": {}}
        self.gateway.generate.side_effect = [plan("a", "b")] + [reply(calls=[call("glob", pattern="*")])] * 6
        with self.assertRaisesRegex(Conflict, "no completed"):
            await self.team()
        self.assertEqual(self.runner.execute.await_count, 4)
        self.assertEqual(self.gateway.generate.await_count, 7)
        self.assertEqual(self.gateway.generate.await_args.kwargs["tools"], [])

    async def test_planner_measurement_failure_blocks_before_dispatch(self):
        self.gateway.measure.side_effect = GatewayFailure("token_counter_unavailable")
        result = await self.engine.submit("preflight", "m1", "investigate", mode="team")
        self.assertEqual(result["state"], "blocked")
        self.assertEqual(result["failure"]["reason"], "token counter unavailable")
        self.assertEqual(result["steps"], 0)
        self.gateway.generate.assert_not_called()
        self.assertNotIn("team_request", [e["kind"] for e in self.store.events(result["id"])])

    async def test_per_call_and_shared_budgets_before_dispatch(self):
        self.engine.context_tokens = 2247
        with self.assertRaisesRegex(Conflict, "context limit"):
            await self.team()
        self.gateway.generate.assert_not_called()
        self.engine.context_tokens = None
        self.gateway.measure.return_value["input_tokens"] = 30000
        self.gateway.generate.side_effect = [plan("left", "right"), reply("partial")]
        summary = await self.team()
        self.assertIn("team token budget exhausted", summary)
        self.assertIn("partial", summary)
        self.assertEqual(self.gateway.generate.await_count, 2)

    async def test_cancellation_propagates_to_all_active_agents(self):
        self.engine.generation_lock = asyncio.Semaphore(2)
        started = asyncio.Event()
        active = set()

        async def generate(request, selector, messages, tools):
            if tools[0]["name"] == "assign_tasks":
                return reply('{"tasks":["a","b"]}')
            active.add(request)
            try:
                if len(active) == 2:
                    started.set()
                await asyncio.Event().wait()
            finally:
                active.remove(request)

        self.gateway.generate.side_effect = generate
        task = asyncio.create_task(self.team())
        await asyncio.wait_for(started.wait(), timeout=2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(active)
        self.assertEqual(self.gateway.generate.await_count, 3)

    async def test_parent_write_approval_survives_restart_without_redelegating(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.gateway.generate.side_effect = [
                plan("left", "right"), reply("alpha_10"), reply("beta_12"),
                reply(calls=[call("write_file", path="report.txt", content="10,12")]),
                reply("saved"), reply("next")]
            self.runner.execute.return_value = {"status": "ok", "result": {"bytes": 5}}
            store = Store(root / "test.db", root, "test")
            try:
                first = Engine(store, self.gateway, self.runner)
                run = await first.submit("parent", "m1", "make report", mode="team")
                self.assertEqual(run["state"], "waiting")
                self.assertEqual(run["mode"], "team")
                self.assertEqual(run["steps"], 1)
                self.assertIn("alpha_10", self.gateway.generate.await_args.args[2][-1]["content"])
                self.runner.execute.assert_not_called()
            finally:
                store.db.close()
            store = Store(root / "test.db", root, "test")
            try:
                engine = Engine(store, self.gateway, self.runner)
                op = run["pending"]
                result = await engine.approve(run["id"], op["id"], op["fingerprint"], True)
                self.assertEqual(result["answer"], "saved")
                self.runner.execute.assert_awaited_once()
                self.assertIs(self.runner.execute.await_args.args[2], True)
                self.assertEqual(self.gateway.generate.await_count, 5)
                self.assertIn("beta_12", json.dumps(self.gateway.generate.await_args.args[2]))
                same = await engine.submit("parent", "m1", "make report", mode="team")
                self.assertEqual(same["answer"], "saved")
                with self.assertRaises(Conflict):
                    await engine.submit("parent", "m1", "make report", mode="single")
                await engine.submit("parent", "m2", "another task")
                self.assertNotIn("alpha_10", json.dumps(self.gateway.generate.await_args.args[2]))
                self.assertEqual(self.gateway.generate.await_count, 6)
            finally:
                store.db.close()

    async def test_interrupted_delegation_is_never_resubmitted(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = Store(root / "test.db", root, "test")
            rid, _ = store.create("parent", "m1", "investigate", "role:main", "team")
            with store.db:
                store.state(rid, "delegating")
                store.event(rid, "team_request", {"agent": "A1", "request_id": "unconfirmed"})
            store.db.close()
            store = Store(root / "test.db", root, "test")
            try:
                engine = Engine(store, self.gateway, self.runner)
                result = await engine.advance(rid)
                self.assertEqual(result["state"], "unknown")
                self.assertEqual(result["failure"]["reason"], "team_interrupted")
                self.gateway.generate.assert_not_called()
                self.runner.execute.assert_not_called()
            finally:
                store.db.close()
