"""Project telemetry and labelled evaluation are deliberately tested separately."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import httpx

from miao import quality
from miao.store import Store, uid

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / "scripts"), *sys.path]):
    import quality_check as bench
    from local import openai_settings
    from providers import cloud_settings
    from multimodel_check import credential_status


FULL = {"scope": "full", "state": "succeeded", "exit_code": 0, "error": None}
PASS = {"verdict": "pass"}
BLOCK = {"verdict": "changes_requested"}


class ProjectQuality(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:", Path.cwd(), "fixture")
        self.addCleanup(self.store.db.close)

    def record(self, *events, mode="isolated", state="completed", duration=2):
        rid, _ = self.store.create(uid(), "task", "fixture", "local", mode=mode)
        with self.store.db:
            for kind, body in events:
                self.store.event(rid, kind, body)
            self.store.state(rid, state)
            self.store.db.execute("""UPDATE events SET at=10+CASE WHEN kind='state' THEN ? ELSE 0 END
                                     WHERE run_id=?""", (duration, rid))
        return rid

    def test_credential_origin(self):
        with patch.dict("os.environ", {"OPENAI_API_KEY": "local", "OPENAI_BASE_URL": "http://example.invalid"}, clear=True):
            with self.assertRaises(SystemExit):
                openai_settings("local")
            with self.assertRaises(SystemExit):
                openai_settings("other-local")
            with patch.dict("os.environ", {"MIAO_OPENAI_KEY": "different"}):
                cfg = openai_settings("local")
                self.assertEqual(cfg["MIAO_OPENAI_KEY"], "different")
                self.assertEqual(cfg["MIAO_OPENAI_URL"], "https://api.openai.com/v1/chat/completions")

    def test_credential_probe_returns_only_flags(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / ".env"
        with patch.dict("os.environ", {"OPENAI_API_KEY": "local", "MIAO_STRATA_KEY": "local"}, clear=True):
            flags = credential_status(path)
            self.assertTrue(all(type(v) is bool for v in flags.values()))
            self.assertTrue(flags["generic_matches_strata"])
            self.assertFalse(flags["dedicated_distinct"])
            with patch.dict("os.environ", {"MIAO_OPENAI_KEY": "separate"}):
                self.assertTrue(credential_status(path)["dedicated_distinct"])
                path.write_text("MIAO_OPENAI_KEY=ignored\nMIAO_KIMI_KEY='flash'\nMIAO_RESPONSES_URL=wrong\n",
                                encoding="utf-8-sig")
                self.assertTrue(credential_status(path)["cloud_ready"])
                cfg = cloud_settings("local", path)
                self.assertEqual((cfg["MIAO_KIMI_KEY"], cfg["MIAO_OPENAI_KEY"]), ("flash", "separate"))
                self.assertEqual(cfg["MIAO_RESPONSES_URL"], "https://api.openai.com/v1/responses")
                with self.assertRaises(SystemExit):
                    cloud_settings("flash", path)

    def test_history_is_bounded_ordered_and_excludes_manual_activity(self):
        self.assertEqual(quality.history(self.store), {"runs": [], "truncated": False})
        self.record(state="cancelled")
        first = self.record(("isolated_change", {}), ("test_result", FULL), ("review", PASS),
                            ("model", {"model": "a", "usage": {"total_tokens": 12}}), ("model", {"model": "b"}))
        self.record(("manual_action", "bg_start"), mode="code")
        last = self.record(state="blocked")
        self.record(state="waiting")
        self.record(mode="team")
        page = quality.history(self.store, 2)
        self.assertTrue(page["truncated"])
        self.assertEqual([r["run_id"] for r in page["runs"]], [first, last])
        self.assertEqual(page["runs"][0]["total_tokens"], 12)
        self.assertEqual(page["runs"][0]["token_coverage"], .5)
        self.assertTrue(page["runs"][0]["review_passed"])
        self.assertIsNone(page["runs"][1]["full_passed"])
        for limit in (0, 101):
            with self.assertRaises(ValueError):
                quality.history(self.store, limit)

    def test_actual_model_and_preset_filter_before_history_limit(self):
        self.record(("model", {"model": "audit"}))
        wanted = self.record(("model", {"model": "worker"}), ("model", {"model": "audit"}))
        self.record(("model", {"model": "audit"}), ("test_profile", "cargo"))
        self.record(("model", {"model": "worker"}))
        page = quality.history(self.store, 1, model="audit", test_profile="python_unittest")
        self.assertTrue(page["truncated"])
        self.assertEqual(page["runs"][0]["run_id"], wanted)
        self.assertEqual(page["runs"][0]["models"], ["worker", "audit"])
        self.assertEqual(page["runs"][0]["test_profile"], "python_unittest")
        self.assertFalse(quality.history(self.store, model="local")["runs"])

    def test_explicit_scope_empty_all_manual_and_unfinished(self):
        self.record(mode="team")
        self.record(mode="single")
        self.record(("manual_action", "bg_start"), mode="code")
        first = self.record(("change", {}), ("test_result", FULL), mode="code", duration=4)
        self.record(("isolated_change", {}), state="waiting")
        self.record(state="unknown")
        stats = quality.summary(self.store)
        self.assertEqual((stats["runs"], stats["finished"], stats["edited"], stats["unknown"]), (3, 1, 1, 1))
        self.assertEqual(stats["avg_elapsed_s"], 4)
        self.assertIsNone(stats["false_positive_rate"])
        self.assertIsNone(stats["false_negative_rate"])
        self.assertIsNone(stats["review_pass_rate"])
        scoped = quality.summary(self.store, [first, first, "not-found"])
        self.assertEqual(scoped["runs"], 1)
        self.assertEqual(scoped["first_pass_rate"], 1)
        empty = quality.summary(self.store, [])
        self.assertEqual(empty["runs"], 0)
        for key in ("elapsed_s", "first_pass_rate", "rework_success_rate", "cost_micros", "token_coverage"):
            self.assertIsNone(empty[key])

    def test_full_test_must_follow_final_change_and_succeed(self):
        self.record(("isolated_change", {}), ("test_result", FULL), ("review", PASS), ("published", {}))
        self.record(("isolated_change", {}), ("test_result", FULL), ("isolated_change", {}), state="cancelled")
        self.record(("isolated_change", {}), ("test_result", FULL | {"scope": "targeted"}), ("review", BLOCK))
        self.record(("change", {}), ("test_result", FULL | {"error": "no_tests"}), mode="code")
        stats = quality.summary(self.store)
        self.assertEqual((stats["edited"], stats["tested"], stats["full_passed"]), (4, 2, 1))
        self.assertEqual(stats["test_coverage"], 0.5)
        self.assertEqual(stats["first_pass_rate"], 0.25)
        self.assertEqual(stats["full_pass_rate"], 0.5)
        self.assertEqual(stats["published"], 1)

    def test_review_and_test_repair_are_counted_once_per_finished_run(self):
        self.record(("isolated_change", {}), ("test_result", FULL), ("review", BLOCK),
                    ("isolated_change", {}), ("test_result", FULL), ("review", PASS))
        self.record(("change", {}), ("test_result", FULL | {"state": "failed", "exit_code": 1}),
                    ("change", {}), ("test_result", FULL | {"error": "no_tests"}), mode="code")
        self.record(("isolated_change", {}), ("test_result", FULL), ("review", BLOCK))
        stats = quality.summary(self.store)
        self.assertEqual((stats["reworked"], stats["rework_passed"], stats["reviewed"]), (2, 1, 2))
        self.assertEqual(stats["rework_success_rate"], 0.5)
        self.assertEqual(stats["first_pass_rate"], 0)
        self.assertEqual(stats["review_pass_rate"], 0.5)

    def test_usage_and_cost_only_use_actual_receipts(self):
        self.record(("model", {"usage": {"prompt_tokens": 12, "completion_tokens": 4, "cost_micros": 6}}),
                    ("context_budget", {"input_tokens": 9000}), ("model", {"usage": None}),
                    ("model", {"usage": {"total_tokens": 9}}),
                    ("model", {"usage": {"input_tokens": 2, "output_tokens": 0}}))
        stats = quality.summary(self.store)
        self.assertEqual((stats["input_tokens"], stats["output_tokens"], stats["total_tokens"]), (14, 4, 27))
        self.assertEqual((stats["model_calls"], stats["metered_calls"], stats["split_calls"]), (4, 3, 2))
        self.assertEqual((stats["cost_micros"], stats["token_coverage"], stats["cost_coverage"]), (6, .75, .25))
        empty = quality.meter([{"usage": {"input_tokens": True, "output_tokens": -1, "reserved_micros": 7}}])
        self.assertIsNone(empty["cost_micros"])
        self.assertIsNone(empty["total_tokens"])
        self.assertEqual(empty["cost_coverage"], 0)


def sample(category, *outcomes, ok=False):
    return {"category": category, "ok": ok, "expected_candidates": 2 if category == "seeded" else 1,
            "elapsed_s": 2, "usage": quality.meter([{"usage": None}]),
            "candidates": [{"oracle_ok": truth, "verdict": verdict, "checks": [FULL], "full_passed": True}
                           for truth, verdict in outcomes]}


class LabelledQuality(unittest.TestCase):
    def test_missing_evidence_does_not_improve_success_or_become_a_true_negative(self):
        stats = quality.score([
            sample("fix", (True, "pass"), ok=True), sample("fix"),
            sample("seeded", (False, "changes_requested"), (True, "pass"), ok=True),
            sample("seeded", (False, "pass")), sample("clean", (True, "changes_requested")),
            sample("negative", (False, None)),
        ])
        self.assertEqual((stats["first_pass_rate"], stats["rework_success_rate"]), (.5, .5))
        self.assertEqual((stats["false_negative_rate"], stats["false_positive_rate"]), (1/2, 1/3))
        self.assertEqual((stats["oracle_coverage"], stats["review_coverage"]), (6/8, 5/8))
        self.assertEqual((stats["passed"], stats["samples"]), (2, 6))
        self.assertIsNone(stats["total_tokens"])
        self.assertIsNone(stats["cost_micros"])
        self.assertIsNone(quality.score([sample("clean", (True, "pass"), ok=True)])["false_negative_rate"])

    def test_thresholds_and_comparability(self):
        old = {"schema": "v1", "mode": "offline", "suite": "A",
               "metrics": quality.score([sample("fix", (True, "pass"), ok=True)])}
        new = deepcopy(old)
        new["metrics"].update(first_pass_rate=.9, avg_elapsed_s=2.5)
        self.assertEqual(quality.compare(new, old, max_drop=.1, max_growth=.25)["violations"], [])
        self.assertEqual(quality.compare(new, old, max_drop=.09, max_growth=.1)["violations"],
                         ["first_pass_rate", "avg_elapsed_s"])
        for key in ("mode", "suite", "schema"):
            with self.assertRaises(ValueError):
                quality.compare(new | {key: "different"}, old)

    def test_fixture_approval_rejects_any_extra_bytes_or_paths(self):
        before, after = bench.CASES["operator"].snapshots()
        path = "matches.py"
        edit = {"path": path, "old": before[path], "new": after[path],
                "expected_sha256": sha256(before[path].encode()).hexdigest()}
        def verify(edits):
            bench.verify_edit({"name": "edit_files", "arguments": {"edits": edits}}, before, after)
        verify([edit])
        for invalid in ([edit | {"new": after[path] + "# extra"}], [edit | {"expected_sha256": "read"}],
                        [edit, edit | {"path": "test_matches.py"}]):
            with self.assertRaises(bench.Mismatch):
                verify(invalid)

    def test_gateway_price_unknown_is_distinct_from_zero(self):
        row = {"usage": quality.meter([{"usage": {"input_tokens": 10, "output_tokens": 1}}])}
        model = {"model": "local", "completed": 1, "metered": 1, "cost_micros": None}
        bench.ledger(row, {"models": [model], "spent_micros": 0})
        self.assertIsNone(row["usage"]["cost_micros"])
        bench.ledger(row, {"models": [model | {"cost_micros": 7}]})
        self.assertEqual(row["usage"]["cost_micros"], 7)
        self.assertEqual(row["usage"]["cost_coverage"], 1)


class QualityEndpoint(unittest.IsolatedAsyncioTestCase):
    async def test_owner_only_snapshot_reads_the_same_store(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            root = folder / "work"
            root.mkdir()
            app = bench.build_app(root, folder / "flow.db", bench.BINARY, "http://127.0.0.1", "qa",
                                  "G" * 32, "A" * 32, context_tokens=0)
            async with app.router.lifespan_context(app), httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://local/v1/") as api:
                store = app.state.engine.store
                rid, _ = store.create("quality", "message", "task", "local", "code")
                self.assertEqual((await api.get("quality")).status_code, 401)
                before = store.db.total_changes
                response = await api.get("quality", headers={"Authorization": "Bearer " + "A" * 32})
                self.assertEqual(response.raise_for_status().json(), quality.summary(store, [rid]))
                self.assertEqual(store.db.total_changes, before)
