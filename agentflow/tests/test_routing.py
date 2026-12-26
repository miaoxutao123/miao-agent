"""Model catalog prices and history are fixtures. No gateway connections."""
from copy import deepcopy
import unittest

from miao.routing import route


def worker(rate=None, output=None, window=0):
    price = None if rate is None else {"input_micros_per_million": rate,
                                       "output_micros_per_million": rate if output is None else output}
    return {"tools": True, "price": price, "window_tokens": window}


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.models = {"low": worker(1_000_000), "high": worker(3_000_000),
                       "unknown": worker(), "pin": worker(2_000_000), "review": {"tools": False}}
        self.plan = {"message_id": "demo", "title": "work", "tasks": [
            {"id": "first", "text": "left"}, {"id": "second", "text": "right"},
            {"id": "join", "text": "both", "depends_on": ["first", "second"]}],
            "routing": {"models": ["low", "high"], "input_tokens": 8, "output_tokens": 2}}

    def allocate(self, history=(), **routing):
        body = self.plan | {"routing": self.plan["routing"] | routing}
        return route(body, self.models, history)

    def test_preview_obeys_gateway_cooldown_and_never_changes_a_pin(self):
        self.models["low"]["retry_at"] = 9_999_999_999
        result = self.allocate()
        self.assertEqual([t["model"] for t in result["tasks"]], ["high"] * 3)
        self.assertIn("excluded", result["allocation"]["models"]["low"])
        self.plan["tasks"][0]["model"] = "low"
        with self.assertRaisesRegex(ValueError, "固定模型"):
            self.allocate()
        del self.models["low"]["retry_at"]
        self.assertEqual(self.allocate()["tasks"][0]["model"], "low")

    def test_remaining_project_funds_include_unsettled_holds(self):
        self.plan["routing"]["respect_balance"] = True
        funds = {"budget_micros": 120, "spent_micros": 40, "reserved_micros": 50}
        preview = route(self.plan, self.models, [], funds)
        self.assertEqual(preview["allocation"]["available_micros"], 30)
        self.assertEqual([t["model"] for t in preview["tasks"]], ["low"] * 3)
        self.plan["routing"]["max_cost_micros"] = 29
        with self.assertRaisesRegex(ValueError, "费用上限"):
            route(self.plan, self.models, [], funds)
        with self.assertRaisesRegex(ValueError, "未配置"):
            route(self.plan, self.models, [], {"budget_micros": None})

    def test_simple_by_cost_complex_by_tier_without_mutation(self):
        original = deepcopy(self.plan)
        result = self.allocate(complex=["second"])
        self.assertEqual(self.plan, original)
        self.assertEqual([t["model"] for t in result["tasks"]], ["low", "high", "high"])
        self.assertEqual(result["message_id"], "demo")
        alloc = result["allocation"]
        self.assertEqual(alloc["estimated_cost_micros"], 70)
        self.assertEqual(alloc["models"]["high"]["assigned"], 2)
        self.assertEqual([d["complex"] for d in alloc["assignments"]], [False, True, True])
        self.assertIsNone(alloc["assignments"][0]["first_pass_rate"])
        self.assertEqual(alloc["models"]["low"]["smoothed_rate"], 0.5)
        result = self.allocate(models=["high", "low"])
        self.assertEqual(result["tasks"][0]["model"], "low")
        self.models["high"] = worker(1_000_000)
        self.assertEqual(self.allocate(models=["high", "low"])["tasks"][0]["model"], "high")

    def test_history_uses_smoothed_first_pass_only_on_complex_tasks(self):
        history = [{"model": "low", "first_passed": True}] * 3 + [
            {"model": "low", "first_passed": False}, {"model": "high", "first_passed": True},
            {"model": "high", "first_passed": None}, {"model": "another", "first_passed": True}]
        result = self.allocate(history)
        self.assertEqual(result["tasks"][-1]["model"], "high")  # 2/3 ties 4/6
        result = self.allocate(history + [{"model": "high", "first_passed": False}])
        self.assertEqual(result["tasks"][-1]["model"], "low")
        stats = result["allocation"]["models"]
        self.assertEqual(stats["low"]["first_pass_rate"], .75)
        self.assertEqual(stats["high"]["samples"], 2)
        self.assertNotIn("another", stats)

    def test_budget_reserves_later_pin_even_outside_candidates(self):
        self.plan["tasks"][-1]["model"] = "model:pin"
        opts = {"complex": ["first", "second"]}
        result = self.allocate(max_cost_micros=60, **opts)
        self.assertEqual([t["model"] for t in result["tasks"]], ["high", "low", "pin"])
        alloc = result["allocation"]
        self.assertEqual(alloc["estimated_cost_micros"], 60)
        self.assertTrue(alloc["assignments"][-1]["pinned"])
        self.assertIn("预留", alloc["assignments"][1]["reason"])
        self.assertEqual(self.allocate(max_cost_micros=59, **opts)["allocation"]["estimated_cost_micros"], 40)
        with self.assertRaises(ValueError):
            self.allocate(max_cost_micros=39, **opts)

    def test_quote_rounds_once_per_task_and_counts_zero_explicitly(self):
        self.models["low"] = worker(1, 2)
        self.assertEqual(self.allocate(models=["low"])["allocation"]["estimated_cost_micros"], 3)
        self.models["low"] = worker(500_000, 250_000)
        self.assertEqual(self.allocate(models=["low"])["allocation"]["estimated_cost_micros"], 15)
        self.models["free"] = worker(0)
        result = self.allocate(models=["unknown", "free", "high"], max_cost_micros=0)
        self.assertEqual(result["allocation"]["estimated_cost_micros"], 0)
        self.assertEqual({t["model"] for t in result["tasks"]}, {"free"})

    def test_unknown_price_never_reported_as_free_or_selected_with_cap(self):
        opts = {"models": ["unknown", "low"]}
        uncapped = self.allocate(**opts)
        self.assertEqual(uncapped["tasks"][0]["model"], "unknown")
        self.assertIsNone(uncapped["allocation"]["estimated_cost_micros"])
        capped = self.allocate(max_cost_micros=30, **opts)
        self.assertEqual(capped["allocation"]["estimated_cost_micros"], 30)
        self.assertIn("excluded", capped["allocation"]["models"]["unknown"])
        with self.assertRaises(ValueError):
            self.allocate(models=["unknown"], max_cost_micros=100)
        self.plan["tasks"][0]["model"] = "unknown"
        with self.assertRaises(ValueError):
            self.allocate(max_cost_micros=100)

    def test_known_window_and_fixed_alias(self):
        self.models["low"]["window_tokens"] = 9
        self.models["high"]["window_tokens"] = 10
        self.assertEqual({t["model"] for t in self.allocate()["tasks"]}, {"high"})
        self.plan["tasks"][1]["model"] = "low"
        with self.assertRaises(ValueError):
            self.allocate()
        for task in self.plan["tasks"]:
            task["model"] = "pin"
        self.assertEqual(self.allocate(models=["unknown"], max_cost_micros=60)["allocation"]["estimated_cost_micros"], 60)

    def test_rejects_hidden_or_tool_free_aliases_and_invalid_estimates(self):
        for options in ({"models": []}, {"models": ["low", "hidden"]}, {"models": ["review"]},
                        {"models": ["low", "model:low"]}, {"models": ["role:code"]}, {"complex": ["missing"]},
                        {"input_tokens": 0}, {"output_tokens": False}, {"max_cost_micros": -1},
                        {"max_cost_micros": 2.5}, {"max_cost": 10}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.allocate(**options)
        for name in ("hidden", "review"):
            self.plan["tasks"][0]["model"] = name
            with self.assertRaises(ValueError):
                self.allocate()
