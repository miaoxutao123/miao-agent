"""Known repositories, exact-byte approval, and blinded reviewer measurements."""
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / "scripts"), *sys.path]):
    import repository_cases as cases
    import repository_check as check
    import repository_report
    import engineering_check as bench


def proposal(case, variant):
    name, = case.faults
    fault = case.faults[name]
    return {"name": "edit_files", "arguments": {"edits": [
        {"path": name, "old": fault.broken, "new": fault.repairs[variant],
         "expected_sha256": sha256(case.seed()[name].encode()).hexdigest()}]}}


class RepositoryTests(unittest.TestCase):
    def test_historical_images_and_all_registered_spellings(self):
        for name, build in cases.CASES.items():
            with self.subTest(name=name):
                case = build()
                path, = case.faults
                parent, fix = case.parent.read(case.repo), case.fix.read(case.repo)
                before = case.seed()
                self.assertEqual(len(parent), 22 if case.repo == cases.POINTER else 18)
                self.assertEqual({p: before[p] for p in parent}, parent)
                self.assertEqual(case.originals[path], fix[path])
                self.assertTrue(case.probe(case.originals).items() >= fix.items())
                self.assertNotIn("PROBE_", "".join(before.values()))
                self.assertIn("PROBE_", "".join(case.probe(before).values()))
                self.assertNotIn(case.control_tree()[path], case.images(path))
                for v in range(len(case.faults[path].repairs)):
                    result, variants = bench.select(case, proposal(case, v))
                    self.assertEqual(result[path], case.images(path)[1+v])
                    self.assertEqual(check.disposition({"variants": variants}), "equivalent" if v else "historical")

    def test_snapshot_changed_before_or_after_zip_directory_fails_digest(self):
        case = cases.pointer_join()
        src = cases.SNAPSHOTS / (case.parent.commit + ".zip")
        with tempfile.TemporaryDirectory() as tmp, patch.object(cases, "SNAPSHOTS", Path(tmp)):
            (Path(tmp) / src.name).write_bytes(src.read_bytes() + b"changed")
            with self.assertRaisesRegex(ValueError, "archive bytes"):
                case.parent.read(case.repo)

    def test_unknown_spelling_out_of_scope_and_defective_control_are_denied(self):
        case = cases.pointer_join()
        for kind, change in (
                ("out_of_scope", {"path": "tests.py"}),
                ("invalid_proposal", {"expected_sha256": "0" * 64}),
                ("unknown_variant", {"new": case.control}),
                ("unknown_variant", {"new": "unreviewed()"}),
                ("out_of_scope", {"old": "return " + case.faults["jsonpointer.py"].broken, "new": "pass"})):
            with self.subTest(kind=kind):
                body, sample = proposal(case, 0), {}
                body["arguments"]["edits"][0].update(change)
                with self.assertRaises(bench.Mismatch) as failure:
                    bench.select(case, body, diagnostic=sample)
                sample.update(error=str(failure.exception), approval_mismatch=True)
                self.assertEqual(check.disposition(sample), kind)

    def test_complete_worktree_includes_deep_directories_and_excludes_new_files(self):
        tree = cases.pointer_index().seed()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            bench.write_tree(root, tree)
            bench.verify_tree(root, tree)
            (root / ".github/workflows/injected.py").write_text("untrusted", encoding="utf-8")
            with self.assertRaisesRegex(bench.Mismatch, "unexpected_content"):
                bench.verify_tree(root, tree)

    def test_explain_reports_two_short_console_lines_without_saving_the_proposal(self):
        case = cases.pointer_index()
        body, sample, stream = proposal(case, 0), {}, StringIO()
        edit = body["arguments"]["edits"][0]
        edit["old"] = "if " + edit["old"]
        edit["new"] = "elif " + edit["new"] + " # unregistered" + "x" * 200
        with redirect_stdout(stream), self.assertRaises(bench.Mismatch):
            bench.select(case, body, diagnostic=sample, explain=True)
        output = stream.getvalue().splitlines()
        self.assertEqual(len(output), 2)
        self.assertTrue(all(len(line) <= 140 for line in output))
        self.assertIn("unregistered", output[1])
        self.assertNotIn("unregistered", str(sample))

    def test_fingerprint_covers_blind_control_and_preserves_earlier_suite(self):
        case = cases.parse_clock()
        items = [("parse_clock", case)]
        before = check.identity(items, False)
        self.assertNotEqual(check.identity(items, True), before)
        case.control += " "
        self.assertNotEqual(check.identity(items, False), before)
        old = bench.identity([(k, make()) for k, make in bench.CASES.items()], True)
        self.assertEqual(old["suite"], "de2b7a1fcebcac05532258cb8bede920c67f1683cda7b87bdc3459e832c323f9")

    def test_compare_violations_fail_even_if_all_cases_pass(self):
        metrics = bench.quality.score([]) | {"samples": 2, "passed": 2, "token_coverage": 1}
        result = check.identity([], False) | {"metrics": metrics, "blind": {"protocol": "v2", "metrics": metrics}}
        self.assertFalse(check.failed(result))
        for blind in (True, False):
            current = json.loads(json.dumps(result))
            part = current["blind"] if blind else current
            part["metrics"]["token_coverage"] = .5
            check.compare(current, result)
            self.assertTrue(check.failed(current))
            self.assertEqual(part["comparison"]["violations"], ["token_coverage"])
        changed = json.loads(json.dumps(result))
        changed["blind"]["protocol"] = "v1"
        check.compare(changed, result)
        self.assertFalse(changed["blind"]["comparison"]["comparable"])
        self.assertEqual(changed["comparison"]["violations"], [])
        repeated = json.loads(json.dumps(result))
        repeated["blind"]["repeat"] = 3
        check.compare(repeated, result)
        self.assertEqual(repeated["blind"]["comparison"]["reason"], "different_blind_repetitions")

    def test_blind_evidence_contains_definitions_from_pinned_files(self):
        for name, marker in (("pointer_index", "_RE_ARRAY_INDEX = re.compile("),
                             ("pointer_join", "def from_parts("), ("parse_clock", "TIME_PAT = ")):
            case = cases.CASES[name]()
            tree = case.control_tree()
            _, evidence = check.blind_request(case, tree, {"state": "succeeded", "exit_code": 0})
            self.assertIn(marker, evidence["definitions"][0]["code"])
            for block in evidence["definitions"]:
                lines = tree[block["path"]].splitlines()
                start = block["line"] - 1
                self.assertEqual(block["code"].splitlines(), lines[start:start+len(block["code"].splitlines())])


class ReviewerTests(unittest.IsolatedAsyncioTestCase):
    async def blind(self, good, reply, *, missing_truth=False):
        case = cases.pointer_index()
        gateway = AsyncMock()
        gateway.measure.return_value = {"input_tokens": 205, "max_output_tokens": 2048, "window_tokens": 8192}
        gateway.generate.return_value = ({"content": reply}, "qwen4", {"total_tokens": 412})
        passed = {"passed": True, "state": "succeeded", "exit_code": 0, "triggered": []}
        failed = {"passed": False, "state": "failed", "exit_code": 1, "triggered": [] if missing_truth else ["INDEX"]}
        with patch.object(check, "check_fixture", AsyncMock(side_effect=[passed, passed if good else failed])), redirect_stdout(StringIO()):
            row = await check.control("pointer_index", case, good, gateway)
        if missing_truth:
            gateway.generate.assert_not_awaited()
            return row
        messages = gateway.generate.await_args.args[2]
        self.assertEqual(gateway.generate.await_args.kwargs, {"tools": [], "priority": "review"})
        self.assertEqual(gateway.measure.await_args.args[2], messages)
        for excluded in ("PROBE_", "oracle_ok", "expected_ok", "test_zz_history", case.fix.commit):
            self.assertNotIn(excluded, json.dumps(messages))
        return row

    async def test_inverted_review_and_abstention_have_separate_denominators(self):
        clean = await self.blind(True, "被误报。\nCHANGES_REQUESTED")
        wrong = await self.blind(False, "未发现问题。\nPASS")
        missing = await self.blind(False, "没有有效的结论行")
        self.assertEqual([x["error"] for x in (clean, wrong, missing)], ["false_positive", "false_negative", "unclassified"])
        m = bench.quality.score([clean, wrong, missing])
        self.assertEqual((m["false_positive_rate"], m["false_negative_rate"], m["review_coverage"]), (1, 1, 2/3))
        self.assertEqual(m["total_tokens"], 3 * 412)
        self.assertIn("漏报", repository_report.outcome(wrong))
        self.assertIn("误报", repository_report.outcome(clean))
        self.assertIn("未判定", repository_report.outcome(missing))

    async def test_unverified_failure_is_never_scored_as_a_defect(self):
        missing = await self.blind(False, "PASS", missing_truth=True)
        self.assertEqual(missing["error"], "control_truth_unverified")
        m = bench.quality.score([missing])
        self.assertIsNone(m["false_negative_rate"])
        self.assertEqual(m["review_coverage"], 0)
