"""Model previews must not spend tokens or attribute a reviewer to a change."""
import unittest
from unittest.mock import AsyncMock

from miao.store import uid
import test_coding as cases


class Preview(unittest.IsolatedAsyncioTestCase):
    get, post = cases.CodingTests.get, cases.CodingTests.post

    async def asyncSetUp(self):
        await cases.CodingTests.asyncSetUp(self)
        catalog = {k: {"tools": k != "text"} for k in ("one", "two", "text")}
        self.api._transport.app.state.engine.gateway.info = AsyncMock(return_value=catalog)
        self.body = {"title": "sample", "message_id": "demo", "tasks": [
            {"id": "sum", "text": "C", "depends_on": ["a", "b"]},
            {"id": "a", "text": "A"}, {"id": "b", "text": "B"}],
            "routing": {"models": ["one", "two"]}}

    def record(self, workers, profile="python_unittest", state="completed"):
        rid, _ = self.store.create(uid(), "task", "fixture", "role:code", mode="isolated", test_profile=profile)
        with self.store.db:
            for worker in workers:
                self.store.event(rid, "model", {"model": worker})
            self.store.event(rid, "isolated_change", {})
            self.store.event(rid, "test_result", {"scope": "full", "state": "succeeded", "exit_code": 0})
            self.store.event(rid, "model", {"model": "two", "phase": "review"})
            self.store.event(rid, "review", {"verdict": "pass"})
            self.store.state(rid, state)

    async def test_same_profile_and_sole_worker_only(self):
        route = "parallel/route"
        cold = await self.post(route, self.body)
        self.assertEqual([t["model"] for t in cold["tasks"]], ["one", "one", "two"])
        self.record(["one", "one"])
        self.record(["two"], "go")
        self.record(["one", "two"])
        self.record(["two"], state="cancelled")
        result = await self.post(route, self.body)
        models = result["allocation"]["models"]
        self.assertEqual([models[name]["samples"] for name in ("one", "two")], [1, 0])
        self.assertEqual([t["model"] for t in result["tasks"]], ["one"] * 3)
        self.assertEqual(await self.get("parallel"), [])
        self.model.assert_not_called()

    async def test_reject_unavailable_alias_or_missing_price_for_budget(self):
        for overrides in ({"models": ["text"]}, {"models": ["absent"]},
                          {"models": ["one"], "max_cost_micros": 30}):
            response = await self.api.post("parallel/route", json=self.body | {"routing": overrides})
            self.assertEqual(response.status_code, 400)
        self.model.assert_not_called()
