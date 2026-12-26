"""Bounded adaptive search never treats a test label or AST fingerprint as permission."""
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from miao.candidates import python_fingerprint, recommend
from miao.store import Conflict

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / "scripts"), *sys.path]):
    import candidate_check as check
    import candidate_report as report


class PublicDecisions(unittest.TestCase):
    def test_exhaustion_preserves_a_verified_choice(self):
        row = {"id": "a", "files": {"a": "a" * 64}, "approved": True, "review": "pass", "test": "pass"}
        ok = recommend([row], limit=1, max_calls=1, used_calls=1, max_tokens=2, used_tokens=2)
        self.assertEqual((ok["reason"], ok["action"], ok["selected"]), ("verified", "stop", "a"))
        failed = [row | {"test": "fail", "truth": {"passed": True}}]
        self.assertEqual(recommend(failed)["action"], "append")
        for options, reason in [({"limit": 1}, "limit"), ({"max_tokens": 9, "used_tokens": 9}, "token_budget"),
                                ({"max_calls": 2, "used_calls": 2}, "call_budget"),
                                ({"max_tokens": 1, "used_tokens": None}, "unmetered")]:
            decision = recommend(failed, **options)
            self.assertEqual((decision["reason"], decision["action"], decision["selected"]), (reason, "stop", None))
        self.assertEqual(recommend([row | {"issue": "source_changed"}])["reason"], "incomplete")

    def test_repeated_refusals_try_counterexample_and_budget_for_review(self):
        rows = [{"id": name, "phase": "approval", "candidates": [], "error": "unapproved_variant",
                 "usage": {"model_calls": 6}} for name in ("baseline", "boundary")]
        self.assertEqual(check.next_plan(["caller", "counterexample"], rows[-1]), "counterexample")
        budget = check.Budget(max_calls=18, max_tokens=None)
        budget.calls = 12
        decision = check.decision(rows, budget, 4)
        self.assertEqual((decision["reason"], decision["estimated_calls"]), ("short_runway", 7))
        budget.max_calls += 1
        self.assertEqual(check.decision(rows, budget, 4)["action"], "append")

    def test_ast_fingerprint_is_only_a_hint(self):
        self.assertEqual(python_fingerprint("a=1\n"), python_fingerprint("a = (1) # color\n"))
        self.assertNotEqual(python_fingerprint("a=1"), python_fingerprint("a=2"))
        self.assertNotEqual(python_fingerprint("a=1"), python_fingerprint("a=1 # type: int"))
        self.assertIsNone(python_fingerprint("def broken !"))

    def test_extra_postimages_are_exact_and_opt_in(self):
        for key in check.CASES:
            case = check.fixture(key)
            path, old, variants = check.templates(case)
            digest = sha256(case.seed()[path].encode()).hexdigest()
            extra = check.extra_images(case)
            for new in variants:
                edit = {"path": path, "old": old, "new": new, "expected_sha256": digest}
                body = {"name": "edit_files", "arguments": {"edits": [edit]}}
                with self.assertRaisesRegex(check.bench.Mismatch, "unapproved_variant"):
                    check.bench.select(case, body)
                image, _ = check.bench.select(case, body, extra_images=extra)
                self.assertIn(image[path], extra[path])
                edit["new"] += " # comment"
                with self.assertRaisesRegex(check.bench.Mismatch, "unapproved_variant"):
                    check.bench.select(case, body, extra_images=extra)
            if key == "pointer_index":
                edit["new"] = r"re.compile(r'0|[1-9][0-9]*\Z')"
                with self.assertRaisesRegex(check.bench.Mismatch, "unapproved_variant"):
                    check.bench.select(case, body, extra_images=extra)


class Limits(unittest.IsolatedAsyncioTestCase):
    def gateway(self, budget, uses):
        async def measure(request, count):
            return {"input_tokens": count, "max_output_tokens": 8, "count_method": "strata"}

        self.generate = AsyncMock(side_effect=[({}, "qwen4", usage) for usage in uses])
        gateway = SimpleNamespace(measure=measure, generate=self.generate)
        budget.attach(gateway)
        return gateway

    async def test_final_context_count_and_unused_output_are_reconciled(self):
        budget = check.Budget(max_calls=4, max_tokens=30)
        gateway = self.gateway(budget, [{"input_tokens": 10, "output_tokens": 1}, {"total_tokens": 11}])
        await gateway.measure("a", 100)
        await gateway.measure("a", 10)
        await gateway.generate("a")
        await gateway.measure("b", 11)
        await gateway.generate("b")
        await gateway.measure("c", 1)
        with self.assertRaisesRegex(Conflict, "token_budget"):
            await gateway.generate("c")
        self.assertEqual((budget.calls, budget.tokens, budget.refused_reservation), (2, 22, 9))
        self.assertEqual(self.generate.await_count, 2)

    async def test_unmetered_generation_cannot_buy_more_work(self):
        budget = check.Budget(max_calls=3, max_tokens=100)
        gateway = self.gateway(budget, [None])
        await gateway.measure("a", 12)
        await gateway.generate("a")
        with self.assertRaisesRegex(Conflict, "unmetered"):
            await gateway.generate("b")
        self.assertEqual(self.generate.await_count, 1)

    async def test_no_fallback_to_preceding_request_measurement(self):
        budget = check.Budget(max_calls=3, max_tokens=100)
        gateway = self.gateway(budget, [])
        await gateway.measure("a", 12)
        with self.assertRaisesRegex(Conflict, "unmetered"):
            await gateway.generate("b")
        self.generate.assert_not_awaited()

    async def test_timeout_cannot_silently_reuse_the_reservation(self):
        budget = check.Budget(max_calls=3, max_tokens=100)
        gateway = self.gateway(budget, [])
        self.generate.side_effect = TimeoutError()
        await gateway.measure("a", 12)
        with self.assertRaises(TimeoutError):
            await gateway.generate("a")
        await gateway.measure("b", 10)
        with self.assertRaisesRegex(Conflict, "unmetered"):
            await gateway.generate("b")
        self.assertEqual((budget.calls, budget.tokens, self.generate.await_count), (1, 0, 1))

    async def test_call_limit_also_applies_to_review(self):
        budget = check.Budget(max_calls=1, max_tokens=None)
        gateway = self.gateway(budget, [None])
        await gateway.generate("a")
        with self.assertRaisesRegex(Conflict, "call_budget"):
            await gateway.generate("b", priority="review")
        self.assertEqual(self.generate.await_count, 1)


class DynamicRound(unittest.IsolatedAsyncioTestCase):
    async def simulate(self, *, first_refused=False, semantic_failure=False):
        case = check.fixture("pointer_index")
        sequence = []
        policy = {"max_calls": 10, "max_tokens": None, "total_calls": 2, "total_tokens": None}

        async def public(key, current, *args, contest):
            sequence.append(key)
            self.assertNotIn("jsonpointer.py", current.prompt)
            self.assertNotIn("PROBE_", current.prompt)
            contest.budget.calls += 1
            row = {"id": key, "candidates": [], "read_files": [], "usage": check.quality.meter([]),
                   "elapsed_s": 1, "phase": "complete", "ok": True}
            if first_refused and key == "baseline":
                return row | {"phase": "approval", "error": "unapproved_variant", "ok": False}
            self.assertTrue(contest.reserve(row, case.originals))
            row["candidates"] = [{"full_passed": True, "verdict": "pass", "checks": [{"scope": "full"}]}]
            return row

        async def oracle(runner, case, tree, job):
            sequence.append(job)
            failed = job == "semantic-seed" or semantic_failure and job == "semantic-baseline"
            return {"passed": not failed, "triggered": ["INDEX"] if failed else [],
                    "state": "failed" if failed else "succeeded"}

        with (tempfile.TemporaryDirectory() as tmp, patch.object(check.bench, "one", public),
              patch.object(check.bench, "verify_fixture", AsyncMock()), patch.object(check.bench, "probe", oracle)):
            output = Path(tmp) / "out.json"
            args = SimpleNamespace(strata=False, explain=False, output=output, html=Path(tmp) / "out.html")
            items = [("pointer_index", case)] * 2
            result = await check.run(items, check.STRATEGIES, args, None, policy)
            self.assertTrue(result["finished"])
            self.assertEqual(json.loads(output.read_text("utf-8"))["metrics"], result["metrics"])
            self.assertIn("差分", args.html.read_text("utf-8"))
            self.assertNotIn("PROBE_", args.html.read_text("utf-8"))
            self.assertNotEqual(result["suite"], check.identity(items, check.STRATEGIES, False,
                                                                  policy | {"total_calls": 3})["suite"])
        return result, sequence

    async def test_scoped_refusal_triggers_boundary_then_stops_before_oracle(self):
        result, sequence = await self.simulate(first_refused=True)
        self.assertEqual(sequence, ["baseline", "boundary", "truth-boundary", "semantic-reference",
                                    "semantic-seed", "semantic-boundary"])
        first, second = result["rounds"]
        self.assertEqual(first["attempts"][0]["decision"]["next"], "boundary")
        self.assertTrue(first["selected_passed"])
        self.assertEqual(first["stop"], "verified")
        self.assertEqual((second["phase"], second["stop"]), ("skipped", "suite_budget"))
        self.assertEqual(result["metrics"]["evaluated"], 1)

    async def test_failed_differential_does_not_reopen_search(self):
        result, sequence = await self.simulate(semantic_failure=True)
        self.assertEqual(sequence.count("baseline"), 2)
        self.assertNotIn("caller", sequence)
        self.assertEqual(result["metrics"]["selected_passed"], 0)
        self.assertEqual(result["metrics"]["semantic_checked"], 2)
        self.assertEqual(result["metrics"]["semantic_passed"], 0)
        self.assertTrue(result["rounds"][0]["truth"]["baseline"]["regression_passed"])
