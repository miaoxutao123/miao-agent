"""Two independently necessary production edits, complete upstream tests and bounded approvals."""
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / "scripts"), *sys.path]):
    import multifile_cases as cases
    import multifile_check as check
    import repository_check
    import repository_cases
    import engineering_check as bench


def edit(case, version=0):
    parent = case.seed()
    return {"name": "edit_files", "arguments": {"edits": [
        {"path": p, "old": f.broken, "new": f.repairs[version],
         "expected_sha256": sha256(parent[p].encode()).hexdigest()}
        for p, f in case.faults.items()]}}


def result(count, failures=(), skips=0):
    return {"state": "failed" if failures else "succeeded", "exit_code": int(bool(failures)),
            "pytest": {"collected": count, "skipped": skips, "failed": len(failures), "errors": 0,
                       "xfailed": 0, "xpassed": 0, "failures": list(failures)}}


class Heritage(unittest.TestCase):
    def test_production_edits_are_exactly_the_two_historical_changes(self):
        for build in check.CASES.values():
            case, fixed = build()
            before = case.seed()
            self.assertNotIn("conftest.py", before)
            self.assertEqual({p for p in before if p.endswith(".py") and not p.startswith("tests/")
                              and before[p] != fixed[p]}, case.faults.keys())
            self.assertFalse(any("PROBE_" in v for v in before.values()))
            approved, spellings = bench.select(case, edit(case))
            self.assertEqual(approved, case.originals)
            self.assertEqual(set(spellings.values()), {0})
            alternate, _ = bench.select(case, edit(case, -1))
            self.assertNotEqual(approved, alternate)
            for path in case.faults:
                self.assertEqual(approved[path], fixed[path])
            self.assertEqual(set(case.probe(before)) - before.keys(), {"test_history.py"})

    def test_incomplete_extra_stale_and_unregistered_batches_never_qualify(self):
        for build in check.CASES.values():
            case, _ = build()
            for mutate, code in (
                (lambda edits: edits.pop(), "wrong_file_set"),
                (lambda edits: edits[1].update(path="tests/conftest.py"), "wrong_file_set"),
                (lambda edits: edits[0].update(expected_sha256="0" * 64), "stale_version"),
                (lambda edits: edits[0].update(new=edits[0]["old"]), "unapproved_variant"),
            ):
                body = edit(case)
                mutate(body["arguments"]["edits"])
                with self.assertRaisesRegex(bench.Mismatch, code):
                    bench.select(case, body)

    def test_non_utf8_negative_fixtures_round_trip_exactly(self):
        case, _ = cases.fixture()
        fixtures = {p: v for p, v in case.seed().items() if "/invalid/encoding/" in p}
        self.assertTrue(fixtures)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            bench.write_tree(root, fixtures)
            bench.verify_tree(root, fixtures)
            victim = root / next(iter(fixtures))
            victim.write_bytes(b"mutated")
            with self.assertRaisesRegex(bench.Mismatch, "unexpected_content"):
                bench.verify_tree(root, fixtures)

    def test_earlier_fingerprints_remain_separate(self):
        original = repository_check.identity([(k, build()) for k, build in repository_cases.CASES.items()], False)
        self.assertEqual(original["suite"], "4f631e9eb8c058b24efaab65863c8447a2919ac8a31da5866f5236d7d983d5fa")
        self.assertEqual(len({check.identity(build()[0], False)["suite"] for build in check.CASES.values()}), 2)

    def test_only_reproduced_compatible_failures_can_be_acknowledged(self):
        date = "tests/test_items.py::test_dates_behave_like_dates"
        pathlib = "tests/test_api.py::test_pathlib"
        self.assertEqual(check.baseline(result(836), result(837)), [])
        self.assertEqual(check.baseline(result(836, [date]), result(837, [date])), [date])
        self.assertEqual(check.baseline(result(23, [pathlib], 2), result(24, [pathlib], 2), True), [pathlib])
        for parent, fixed in ((result(836), result(837, [date])), (result(835), result(837)),
                              (result(836, [pathlib]), result(837, [pathlib])),
                              (result(836, ["unknown"]), result(837, ["unknown"]))):
            with self.assertRaises(bench.Mismatch):
                check.baseline(parent, fixed)
        self.assertEqual(cases.expectation_plugin([]), {})
        shim = cases.expectation_plugin([date])["conftest.py"]
        self.assertIn("strict=True", shim)
        self.assertIn("raises=error", shim)
        self.assertNotIn("skip(", shim)

    def test_candidate_must_execute_full_suite_with_no_new_or_missing_failures(self):
        proof = {"parent": result(836), "known": ["date", "time"]}
        valid = {"collected": 836, "skipped": 0, "failed": 0, "errors": 0, "xfailed": 2, "xpassed": 0}
        self.assertTrue(check.complete(valid, proof))
        for key, bad in (("collected", 835), ("failed", 1), ("errors", 1), ("xfailed", 1), ("xpassed", 1), ("skipped", 1)):
            self.assertFalse(check.complete(valid | {key: bad}, proof))

    def test_date_xfail_matches_the_interpreters_date_subclass_comparison(self):
        class LegacyDate(date):
            pass

        reaches_replace = LegacyDate(2018, 7, 23) == datetime(2018, 7, 23)
        self.assertEqual(cases.KNOWN["tests/test_items.py::test_dates_behave_like_dates"],
                         "TypeError" if reaches_replace else "AssertionError")
        self.assertEqual(cases.KNOWN["tests/test_items.py::test_times_behave_like_times"], "TypeError")
        self.assertEqual(cases.KNOWN["tests/test_api.py::test_pathlib"], "AssertionError")

    def test_green_requires_complete_execution_without_skips_or_unexpected_passes(self):
        for log, verified, green in (("23 passed", True, True),
                                     ("21 passed, 2 skipped", True, False),
                                     ("22 passed, 1 xpassed", False, False)):
            counts = bench.pytest_summary(log)
            proof = {"known": [], "parent": result(23, skips=counts["skipped"])}
            sample = {"project_tests": counts, "candidates": [{"full_passed": True}]}
            actual = check.suite_result(sample, proof)
            self.assertEqual((actual["verified"], actual["all_green"]), (verified, green))
            sample["candidates"][0]["full_passed"] = False
            self.assertFalse(check.suite_result(sample, proof)["verified"])
        bad = result(23)
        bad["pytest"]["xpassed"] = 1
        with self.assertRaisesRegex(bench.Mismatch, "incomplete_baseline"):
            check.baseline(bad, result(24), True)

    def test_failure_summary_carries_no_traceback_or_absolute_path(self):
        log = ('File "ignored/private/toml/encoder.py", line 176\n'
               'SyntaxError: Generator expression must be parenthesized\n2 errors in 0.5s\n')
        counts = bench.pytest_summary(log)
        self.assertTrue(counts["encoder_syntax"])
        self.assertNotIn("private", str(counts))
        self.assertEqual((counts["collected"], counts["errors"]), (0, 2))


class Necessity(unittest.IsolatedAsyncioTestCase):
    async def test_wrong_partial_marker_aborts_before_any_model_request(self):
        case, upstream = cases.codec()
        bad = result(2, ["test_one"]) | {"triggered": ["ENCODER"]}
        with patch.object(check, "check_fixture", AsyncMock(return_value=bad)), patch.object(bench, "one") as one:
            report = await check.run(case, upstream, False)
        one.assert_not_called()
        self.assertEqual(report["samples"][0]["error"], "partial_repair_not_discriminated")
        self.assertFalse(report["metrics"]["suite_verified"])
        self.assertNotIn("PROBE_", check.render(report))
