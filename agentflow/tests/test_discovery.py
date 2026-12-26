"""Discovery benchmark integrity, diagnosis, and offline report compatibility."""
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / "scripts"), *sys.path]):
    import discovery_cases as suite
    import discovery_check as check
    import discovery_report as report
    import engineering_check as bench
    from quality_check import quality


def sample(key, mode, cycle, case, ok):
    row = {"id": key, "iteration": cycle, "prompt_mode": mode, "ok": ok, "phase": "complete" if ok else "approval",
           "category": "fix", "usage": quality.meter([]), "elapsed_s": 2, "expected_candidates": 1,
           "read_files": list(case.faults), "proposed_targets": list(case.faults), "candidates": []}
    if ok:
        row.update(variants={next(iter(case.faults)): 0}, probe={"passed": True}, candidates=[
            {"checks": [{"scope": "full", "passed": True}], "verdict": "pass", "oracle_ok": True, "full_passed": True}])
    else:
        row.update(error="unapproved_variant", within_scope=False, approval_mismatch=True)
    check.diagnose(row, case, mode, cycle)
    return row


def legacy(keys, prompts, live=False):
    items = check.plan(keys, prompts, 1)
    rows = [sample(*item, item[1] == "guided") for item in items]
    return check.identity(items, live) | {"finished": True, "expected": len(rows), "samples": rows}


class Integrity(unittest.TestCase):
    def test_guidance_is_the_only_delta_and_blind_side_has_no_location(self):
        for key, (_, symptom, hint) in suite.CASES.items():
            blind, guided = suite.fixture(key), suite.fixture(key, True)
            self.assertEqual(blind.prompt, symptom)
            self.assertEqual(replace(blind, prompt=symptom + hint), guided)
            self.assertNotIn("PROBE_", "".join(blind.seed().values()))
            for path, fault in blind.faults.items():
                for term in (path, fault.broken, *fault.repairs, "get_part", "BigCommaf", "date_convert"):
                    self.assertNotIn(term, blind.prompt + bench.INSTRUCTIONS)
                self.assertIn(path, hint)
            self.assertEqual(suite.sources(blind)["parent"]["commit"], blind.origins[1])

    def test_go_parent_and_fix_are_the_verified_complete_archives(self):
        case = suite.fixture("big_comma")
        self.assertEqual(case.seed(), suite.BEFORE.read(suite.HUMANIZE))
        self.assertEqual(case.originals | case.regression, suite.AFTER.read(suite.HUMANIZE))
        self.assertNotIn("history_test.go", case.seed())
        self.assertIn("PROBE_MUTATION", case.probe(case.seed())["history_test.go"])
        self.assertNotIn("commaf_fuzz_test.go", case.seed())
        self.assertIn("commaf_fuzz_test.go", case.probe(case.seed()))
        self.assertIn("english/words_test.go", case.seed())
        with self.assertRaisesRegex(ValueError, "unexpected archive"):
            replace(suite.BEFORE, sha256="0" * 64).read(suite.HUMANIZE)

    def test_only_authorized_full_file_images_can_be_selected(self):
        for key in suite.CASES:
            case = suite.fixture(key)
            (path, f), = case.faults.items()
            version = sha256(case.seed()[path].encode()).hexdigest()
            edit = {"path": path, "old": f.broken, "new": f.repairs[0], "expected_sha256": version}
            body = {"name": "edit_files", "arguments": {"edits": [edit]}}
            for variant in f.repairs:
                edit["new"] = variant
                tree, _ = bench.select(case, body)
                self.assertEqual(tree[path], case.seed()[path].replace(f.broken, variant))
            edit["new"] += " "
            with self.assertRaisesRegex(bench.Mismatch, "unapproved_variant"):
                bench.select(case, body)
            edit["new"], edit["expected_sha256"] = f.repairs[0], "0" * 64
            with self.assertRaisesRegex(bench.Mismatch, "stale_version"):
                bench.select(case, body)
            edit["path"] = "unexpected.py"
            diagnostic = {}
            with self.assertRaisesRegex(bench.Mismatch, "wrong_file_set"):
                bench.select(case, body, diagnostic=diagnostic)
            self.assertEqual(diagnostic, {"proposed_targets": [], "other_edits": 1, "edit_count": 1})
            diagnostic = {}
            edit.update(path=path, expected_sha256=version)
            body["arguments"]["edits"].append(edit.copy())
            with self.assertRaisesRegex(bench.Mismatch, "wrong_file_set"):
                bench.select(case, body, diagnostic=diagnostic)
            self.assertEqual(diagnostic, {"proposed_targets": [path], "other_edits": 0, "edit_count": 2})

    def test_edited_regex_elsewhere_is_read_and_proposed_but_never_approved(self):
        case = suite.fixture("pointer_index")
        (path, text), = [(p, case.seed()[p]) for p in case.faults]
        edit = {"path": path, "old": "_RE_ARRAY_INDEX =", "new": "_RE_ARRAY_INDEX  =",
                "expected_sha256": sha256(text.encode()).hexdigest()}
        diagnostic = {"read_files": [path], "error": "unapproved_variant", "candidates": []}
        with self.assertRaisesRegex(bench.Mismatch, "unapproved_variant"):
            bench.select(case, {"name": "edit_files", "arguments": {"edits": [edit]}}, diagnostic=diagnostic)
        check.diagnose(diagnostic, case, "blind", 1)
        self.assertTrue(diagnostic["target_read"] and diagnostic["target_proposed"])
        self.assertEqual(diagnostic["disposition"], "out_of_scope")

    def test_probe_go_package_and_public_tree_are_distinct(self):
        case = suite.fixture("big_comma")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            bench.write_tree(base, case.seed())
            (base / "history_test.go").write_text(case.private_test, encoding="utf-8")
            with self.assertRaisesRegex(bench.Mismatch, "unexpected_content"):
                bench.verify_tree(base, case.seed())


class Reports(unittest.TestCase):
    def test_mixed_legacy_schedules_include_unpaired_failures(self):
        a = legacy(["big_comma", "pointer_index"], ["blind", "guided"])
        b = legacy(["big_comma"], ["blind"])
        b["samples"][0]["error"] = "<script>untrusted</script>"
        html = report.render(a, b)
        self.assertIn("同轮对照组<strong>2", html)
        self.assertIn("仅症状通过<strong>0 / 3", html)
        self.assertIn("含定位通过<strong>2 / 2", html)
        self.assertIn("范围外", html)
        self.assertNotIn("<script>", html)
        self.assertNotIn("PROBE_", html)
        self.assertNotIn(suite.fixture("big_comma").faults["commaf.go"].repairs[0], html)

    def test_reject_mixed_execution_modes_or_changed_fingerprint(self):
        data = legacy(["pointer_index"], ["blind"])
        with self.assertRaisesRegex(ValueError, "分开"):
            report.render(data, legacy(["big_comma"], ["blind"], live=True))
        with self.assertRaisesRegex(ValueError, "指纹"):
            report.render(data | {"suite": "x"})
        data["samples"][0]["prompt_mode"] = "guided"
        with self.assertRaisesRegex(ValueError, "指纹"):
            report.render(data)

    def test_completed_prefix_only_in_partial_results(self):
        data = legacy(["pointer_index"], ["blind", "guided"])
        data.update(samples=data["samples"][:1], finished=False,
                    schedule=[["pointer_index", "blind", 1], ["pointer_index", "guided", 1]])
        self.assertIn("1 份尚未跑完", report.render(data))
        with self.assertRaisesRegex(ValueError, "顺序"):
            report.render(data | {"finished": True})

    def test_selected_file_is_not_an_outcome(self):
        rows = legacy(["pointer_join"], ["blind", "guided"])["samples"]
        metrics = check.score(rows)
        self.assertEqual(metrics["target_read_rate"], 1)
        self.assertEqual(metrics["target_proposed_rate"], 1)
        self.assertEqual(metrics["discovery_pass_rate"], 0)
        self.assertEqual(metrics["pass_rate"], .5)
