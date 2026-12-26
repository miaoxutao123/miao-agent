"""Role routing uses the project catalog. Only the owner chooses worker aliases."""
from pathlib import Path
import unittest
from unittest.mock import AsyncMock

from miao.clients import GatewayFailure
from miao.engine import Engine
from miao.store import Conflict, Store


class MultiModel(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = Store(":memory:", Path.cwd(), "test")
        self.addCleanup(self.store.db.close)
        self.gateway = AsyncMock()
        self.gateway.tools = [{"name": "glob"}]
        self.gateway.catalog.return_value = {"primary": {"tools": True}, "small": {"tools": False}}
        self.gateway.measure.return_value = dict(window_tokens=8192, max_output_tokens=2048,
                                                 input_tokens=566, count_method="byte_estimate")
        self.engine = Engine(self.store, self.gateway, AsyncMock(), context_tokens=None, generations=2)

    async def test_mixed_worker_roles_and_replay(self):
        def create(workers):
            return self.store.create("t", "one", "read and count", "model:primary", "team",
                                     team_models={"planner": "primary", "workers": workers})

        async def generate(request_id, selector, messages, tools):
            if tools and tools[0]["name"] == "assign_tasks":
                return ({"content": '{"tasks":["first","second","third"]}'}, "primary", None)
            return ({"role": "assistant", "content": "done"}, selector[6:], None)

        self.gateway.generate.side_effect = generate
        aliases = ["primary", "small"]
        rid, fresh = create(aliases)
        self.assertTrue(fresh)
        run = await self.engine.advance(rid)
        self.assertEqual(run["state"], "completed")
        self.assertEqual(run["team_models"]["workers"], aliases)
        self.assertEqual(create(aliases), (rid, False))
        with self.assertRaises(Conflict):
            create(list(reversed(aliases)))
        events = self.store.events(rid)
        self.assertEqual({e["body"]["agent"]: e["body"]["model"] for e in events if e["kind"] == "team_model"},
                         {"planner": "primary", "A1": "primary", "A2": "small", "A3": "primary"})
        self.assertEqual(self.gateway.generate.await_count, 5)
        for call in self.gateway.generate.await_args_list:
            self.assertEqual(bool(call.kwargs["tools"]), call.args[1] == "model:primary")

    async def test_text_only_cannot_dispatch(self):
        self.gateway.generate.return_value = ({"role": "assistant", "content": "", "tool_calls": [
            {"name": "read_file", "arguments": {"path": "a"}, "id": "id"}]}, "small", None)
        run = await self.engine.submit("t", "id", "test", "model:small")
        self.assertEqual(run["state"], "blocked")
        self.assertEqual(self.gateway.measure.await_args.args[3], [])
        self.assertEqual(self.gateway.generate.await_args.kwargs["tools"], [])
        self.engine.runner.execute.assert_not_called()

    async def test_workers_can_inherit_text_only_parent_with_explicit_planner(self):
        rid, _ = self.store.create("inherit", "one", "count", "model:small", "team",
                                   team_models={"planner": "primary"})
        msg = {"role": "assistant", "content": "done"}
        plan = ({"content": '{"tasks":["one","two"]}'}, "primary", None)
        self.gateway.generate.side_effect = [plan] + [(msg, "small", None)] * 3
        self.assertEqual((await self.engine.advance(rid))["state"], "completed")
        calls = self.gateway.generate.await_args_list
        self.assertEqual([c.args[1] for c in calls], ["model:primary"] + ["model:small"] * 3)
        self.assertTrue(all(c.kwargs["tools"] == [] for c in calls[1:]))

    async def test_bad_route_rejected_before_planning(self):
        for mid, route in enumerate([{"planner": "small"}, {"workers": ["foreign"]}]):
            rid, _ = self.store.create(str(mid), "t", "test", "role:main", "team", team_models=route)
            self.assertEqual((await self.engine.advance(rid))["state"], "blocked")
        self.gateway.generate.assert_not_called()
        with self.assertRaises(ValueError):
            self.store.create("s", "m", "g", "role:main", "single", team_models={"planner": "primary"})
        with self.assertRaises(ValueError):
            self.store.create("s", "m", "g", "role:main", "team", team_models={"workers": "small"})

    async def test_catalog_failure_recorded(self):
        self.gateway.catalog.side_effect = GatewayFailure("not_connected")
        view = await self.engine.submit("t", "id", "test", "model:primary")
        self.assertEqual(view["failure"]["reason"], "not_connected")
        self.assertEqual(view["state"], "blocked")
        self.gateway.generate.assert_not_called()
