"""Adaptive allocation never relaxes offline privacy, pricing, quota or transport."""
import unittest

from miao.adaptive_route import select
from miao.store import Conflict


SOL, TERRA, KIMI, LOCAL = "gpt-6.2-sol", "gpt-6.1-terra", "k3.2-flash", "qwen4"
CLOUD = {"via_proxy": True, "price": {"input_micros_per_million": 1000000, "output_micros_per_million": 2000000}}
CATALOG = {SOL: CLOUD, TERRA: CLOUD, KIMI: {"subscription": True}, LOCAL: {}}


def route(task, history=(), catalog=CATALOG, **options):
    config = {"synthetic": True, "remaining": 1200, "tokens": (800, 200)}
    return select(task, catalog, list(history), **(config | options))


def results(model, wins, total, cost=1200, lane="design"):
    return [{"model": model, "ok": i < wins, "cost_micros": cost, "lane": lane} for i in range(total)]


class AdaptiveRouteTests(unittest.TestCase):
    def test_real_source_always_stays_local_or_waits(self):
        task = {"lane": "design", "complexity": 1, "failures": 2}
        pick = route(task, results(SOL, 20, 20, lane="review"), synthetic=False)
        self.assertEqual((pick["model"], pick["lane"], pick["estimated_micros"]), (LOCAL, "review", 0))
        for meta in ({"via_proxy": True}, {"retry_at": 100}, {"window_tokens": 999}, {"local": False}):
            with self.assertRaises(Conflict):
                route(task, catalog={LOCAL: meta, SOL: CLOUD}, synthetic=False)
        with self.assertRaises(ValueError):
            route(task, synthetic="false")

    def test_cold_start_and_escalation(self):
        self.assertEqual(route({"lane": "read"})["model"], LOCAL)
        self.assertEqual(route({"lane": "read", "complexity": 0.9})["model"], SOL)
        self.assertEqual(route({"lane": "read", "depends_on": list("abcdef")})["lane"], "design")
        self.assertEqual(route({"lane": "examples"}, remaining=0)["model"], KIMI)
        self.assertEqual(route({"lane": "examples", "failures": 2})["model"], TERRA)
        self.assertEqual(route({"lane": "design"})["estimated_micros"], 1200)

    def test_history_changes_selection_within_lane_only(self):
        history = results(SOL, 1, 10) + results(TERRA, 9, 10) + results(SOL, 90, 90, lane="review")
        self.assertEqual(route({"lane": "design", "complexity": 0.8}, history)["model"], TERRA)
        history += results(TERRA, 100, 100, lane="review")
        self.assertEqual(route({"lane": "read"}, history)["model"], LOCAL)
        invalid = [{**r, "ok": 1} for r in history]
        self.assertEqual(route({"lane": "design"}, invalid)["model"], SOL)

    def test_higher_complexity_gives_more_weight_to_success(self):
        samples = results(SOL, 8, 10, 5000) + results(TERRA, 7, 10, 200)
        self.assertEqual(route({"lane": "design", "complexity": 0}, samples)["model"], TERRA)
        self.assertEqual(route({"lane": "design", "complexity": 1}, samples)["model"], SOL)

    def test_limits_override_even_perfect_history(self):
        task = {"lane": "design", "complexity": 1}
        hist = results(SOL, 8, 8)
        for meta in ({"via_proxy": False}, {"via_proxy": "true"}, {"window_tokens": 999},
                     {"retry_at": 123}, {"price": None}):
            self.assertEqual(route(task, hist, {SOL: CLOUD | meta, LOCAL: {}})["model"], LOCAL)
        self.assertEqual(route(task, hist, remaining=1199)["model"], LOCAL)
        with self.assertRaises(Conflict):
            route(task, hist, {SOL: CLOUD}, remaining=0)
        with self.assertRaises(ValueError):
            route(task, hist, remaining=-1)
        with self.assertRaises(ValueError):
            route(task, hist, tokens=(0, 1))
