"""Cross-run engineering summaries must keep denominators and public boundaries explicit."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from miao import quality

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / "scripts"), *sys.path]):
    from engineering_report import public_summary
    import engineering_trend as trend


def report(day, outcomes):
    samples = []
    for key, state in outcomes:
        approved = state in ("ok", "rejected")
        samples.append({
            "id": key, "title": "private-title", "category": "fix",
            "profile": "go" if key == "go_usage" else "python_unittest",
            "expected_candidates": 1, "ok": state == "ok", "elapsed_s": 1.25,
            "approval_mismatch": state == "mismatch",
            "phase": "complete" if state == "ok" else "review" if approved else "approval",
            "error": {"mismatch": "wrong_file_set", "rejected": "review_rejected"}.get(state),
            "candidates": [{"oracle_ok": True, "checks": [{"scope": "full"}], "full_passed": True,
                            "verdict": "pass" if state == "ok" else "changes_requested"}] if approved else [],
            "targets": [{"tag": "example"}], "seed": {"triggered": ["example"]}, "usage": quality.meter([]),
        })
    metrics = quality.score(samples) | {"planted": len(samples), "detected": len(samples)}
    return {"schema": "miao.quality.v1", "kind": "engineering.v1", "suite": "f" * 64, "mode": "strata",
            "created_at": f"2026-12-{day:02d}T12:00:00+00:00", "samples": samples, "metrics": metrics}


class EngineeringTrend(unittest.TestCase):
    def setUp(self):
        self.first = report(1, [("py_context", "ok"), ("go_usage", "mismatch")])
        self.last = report(2, [("py_context", "ok"), ("go_usage", "ok")])

    def test_stability_order_coverage_and_counts(self):
        result = trend.summarize([self.last, self.first])
        m = result["metrics"]
        self.assertEqual((m["passed"], m["samples"], m["pass_rate"]), (3, 4, .75))
        self.assertEqual((m["stable_passed"], m["cases"], m["stable_pass_rate"]), (1, 2, .5))
        self.assertEqual((m["all_passed_rounds"], m["approval_mismatches"], m["approval_mismatch_rate"]), (1, 1, .25))
        self.assertEqual((m["oracle_coverage"], m["test_coverage"], m["review_coverage"]), (.75, .75, .75))
        self.assertEqual([r["test_coverage"] for r in result["rounds"]], [.5, 1])
        self.assertEqual(m["elapsed_s"], 5.0)
        self.assertIsNone(m["cost_micros"])
        self.assertIsNone(m["token_coverage"])
        self.assertEqual(result["cases"][1]["rounds"][0][0]["reason"], "文件不符")
        self.assertIn("未计价", trend.render(result))

    def test_every_repetition_counts_and_review_rejection_is_not_mismatch(self):
        a = report(1, [("go_usage", "ok"), ("go_usage", "rejected")])
        b = report(2, [("go_usage", "ok")] * 2)
        result = trend.summarize([a, b])
        case, = result["cases"]
        self.assertEqual((case["passed"], case["attempts"], case["approval_mismatches"]), (3, 4, 0))
        self.assertFalse(case["stable"])
        self.assertEqual(result["metrics"]["stable_pass_rate"], 0)
        self.assertIn("复核驳回", trend.render(result))

    def test_known_partial_usage_and_zero_price_stay_distinct_from_missing(self):
        self.last["metrics"].update(model_calls=2, metered_calls=1, total_tokens=11, cost_micros=0, priced_calls=1)
        result = trend.summarize([self.first, self.last])
        self.assertIsNone(result["rounds"][0]["total_tokens"])
        self.assertEqual(result["metrics"]["total_tokens"], 11)
        self.assertEqual(result["metrics"]["cost_micros"], 0)
        self.assertEqual(result["metrics"]["token_coverage"], .5)

    def test_public_output_and_legacy_public_summaries(self):
        sample = self.first["samples"][1]
        sample.update(models=["private-alias"], failed_path="private-path", error="<script>unsafe()</script>")
        result = trend.summarize([self.first, self.last])
        for raw in (json.dumps(result), trend.render(result)):
            for forbidden in ("private-title", "private-path", "private-alias", "<script", "unsafe()"):
                self.assertNotIn(forbidden, raw)
        current = public_summary(self.first)
        self.assertEqual(trend.summarize([current, self.last])["cases"][1]["approval_mismatches"], 1)
        for s in current["samples"]:
            s.pop("approval_mismatch")
        legacy = trend.summarize([current, self.last])
        self.assertEqual(legacy["metrics"]["approval_mismatches"], 1)
        self.assertIsNone(legacy["cases"][1]["approval_mismatches"])

    def test_reject_mismatches_reused_runs_and_invalid_aggregates(self):
        for bad in (self.first, self.last | {"suite": "e" * 64}, self.last | {"kind": "other"},
                    self.last | {"mode": "offline"}, self.last | {"samples": self.last["samples"][::-1]},
                    self.last | {"metrics": self.last["metrics"] | {"approval_mismatches": 2}},
                    self.last | {"metrics": self.last["metrics"] | {"tested": 3}}):
            with self.assertRaises(ValueError):
                trend.summarize([self.first, bad])
        with self.assertRaises(ValueError):
            trend.summarize([self.first])

    def test_cli_rejects_overwriting_source_and_can_generate_html(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stderr(StringIO()), redirect_stdout(StringIO()):
            folder = Path(tmp)
            a, b, out, html = [folder / name for name in ("a.json", "b.json", "out.json", "out.html")]
            a.write_text(json.dumps(self.first), encoding="utf-8")
            b.write_text(json.dumps(self.last), encoding="utf-8")
            with self.assertRaises(SystemExit) as failure:
                trend.main([str(a), str(b), "--output", str(a)])
            self.assertEqual(failure.exception.code, 2)
            trend.main([str(a), str(b), "--output", str(out), "--html", str(html)])
            self.assertTrue(json.loads(out.read_text(encoding="utf-8"))["public"])
            self.assertIn("稳定通过率", html.read_text(encoding="utf-8"))
