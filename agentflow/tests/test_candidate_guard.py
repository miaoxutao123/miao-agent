"""Pure byte-tree checks. No candidate code is imported or executed."""
from hashlib import sha256
from itertools import product
import json
import unittest
from unittest.mock import Mock

from miao.candidate_guard import select


def outcomes(**items):
    return [{"name": name, "passed": passed} for name, passed in items.items()]


def bundle(tree):
    files = {name: sha256(data).hexdigest() for name, data in tree.items()}
    return sha256(json.dumps(files, ensure_ascii=False, sort_keys=True, indent=2).encode()).hexdigest()


class Guard(unittest.TestCase):
    def test_rescue_single_regression_when_total_improves(self):
        base = {"app.py": b"old", "parser.py": b"old", "unchanged": b"constant"}
        candidate = dict.fromkeys(("app.py", "parser.py"), b"new") | {"unchanged": b"constant"}
        called = []

        def check(tree):
            self.assertEqual(tree.keys(), base.keys())
            called.append(tree.copy())
            return outcomes(window=tree["app.py"] == b"old", parse=tree["parser.py"] == b"new",
                            branch=tree["parser.py"] == b"new")

        best, report = select(base, candidate, check)
        self.assertEqual(best, base | {"parser.py": b"new"})
        self.assertEqual(called, [base, candidate, best])
        self.assertEqual((report["used"], report["passed"], report["total"]), (3, 3, 3))
        self.assertEqual(report["stop"], "all_passed")
        self.assertEqual(report["rollbacks"], ["app.py"])
        initial, new, rescue = report["attempts"]
        self.assertEqual(new["regressions"], ["window"])
        self.assertGreater(new["passed"], initial["passed"])
        self.assertFalse(new["retained"])
        self.assertTrue(rescue["retained"])
        self.assertEqual(rescue["parent"], report["candidate"])
        self.assertEqual(rescue["compared_to"], report["base"])
        self.assertEqual(rescue["sha256"], report["selected"])

    def test_combined_reverts_even_if_intermediate_tree_regresses(self):
        base = dict.fromkeys("abc", b"0")
        candidate = dict.fromkeys("abc", b"1")

        def check(tree):
            return outcomes(a=tree["a"] == b"0", b=tree["b"] == b"0", c=tree["c"] == b"1")

        best, report = select(base, candidate, check, budget=4)
        self.assertEqual(best, base | {"c": b"1"})
        self.assertEqual(report["rollbacks"], ["a", "b"])
        self.assertEqual([r["retained"] for r in report["attempts"]], [True, False, False, True])

    def test_a_later_higher_score_may_not_lose_new_passes(self):
        base = {"a": b"0", "b": b"0"}
        candidate = {"a": b"1", "b": b"1"}

        def check(tree):
            pair = tree["a"] + tree["b"]
            return outcomes(original=True, first=pair == b"11", second=pair == b"01", third=pair == b"01")

        best, report = select(base, candidate, check)
        self.assertEqual(best, candidate)
        self.assertEqual(report["rollbacks"], [])
        self.assertEqual(report["attempts"][2]["regressions"], ["first"])
        self.assertEqual(report["attempts"][2]["passed"], 3)
        self.assertEqual(report["passed"], 2)

    def test_budget_rejects_untested_hybrid_and_counts_unique_checks(self):
        base = dict.fromkeys("abc", b"old")
        candidate = dict.fromkeys("abc", b"new")
        calls = []

        def check(tree):
            calls.append(bundle(tree))
            return outcomes(core=tree["a"] == b"old", improvement=tree["c"] == b"new", impossible=False)

        best, report = select(base, candidate, check, budget=2)
        self.assertEqual(best, base)
        self.assertEqual(report["stop"], "budget")
        self.assertEqual(report["rollbacks"], ["a", "b", "c"])
        self.assertEqual(calls, [bundle(base), bundle(candidate)])
        calls.clear()
        best, report = select(base, candidate, check, budget=20)
        self.assertEqual(best, candidate | {"a": b"old"})
        self.assertEqual(report["used"], 8)
        self.assertEqual(report["stop"], "exhausted")
        self.assertEqual(set(calls), {bundle(dict(zip("abc", values))) for values in product((b"new", b"old"), repeat=3)})
        self.assertEqual(calls, [row["sha256"] for row in report["attempts"]])
        self.assertIn(report["selected"], calls)

    def test_add_delete_empty_content_and_unicode_paths(self):
        before = {"目录/旧": b"", "same": b"\x00"}
        after = {"目录/新": b"ok", "same": b"\x00"}
        best, report = select(before, after, lambda t: outcomes(old="目录/旧" in t, new="目录/新" in t))
        self.assertEqual(best, before | after)
        self.assertEqual(report["base"], bundle(before))
        self.assertEqual(report["candidate"], bundle(after))
        self.assertEqual(report["selected"], bundle(best))
        self.assertEqual(report["rollbacks"], ["目录/旧"])
        self.assertEqual(json.loads(json.dumps(report)), report)
        best.clear()
        self.assertEqual(before["目录/旧"], b"")
        self.assertEqual(after["目录/新"], b"ok")

    def test_ties_and_duplicates_do_not_replace_base(self):
        check = Mock(return_value=outcomes(known=True, todo=False))
        base = {"b": b"2", "a": b"1"}
        best, report = select(base, {"a": b"1", "b": b"2"}, check)
        check.assert_called_once()
        self.assertEqual(report["used"], 1)
        self.assertEqual(report["selected"], report["candidate"])
        self.assertIsNot(best, base)
        best, report = select(base, {"a": b"2", "b": b"1"}, check)
        self.assertEqual(best, base)
        self.assertEqual(report["used"], 4)
        self.assertNotEqual(report["base"], report["candidate"])

    def test_malformed_or_incomplete_checks_are_ineligible(self):
        valid = outcomes(keep=True, next=False)
        for bad in ([], None, [True], outcomes(keep=True), outcomes(keep=True, other=True),
                    outcomes(keep=True, next=1), outcomes(keep=True, next=True) + outcomes(keep=True),
                    [{"name": "", "passed": True}], RuntimeError("private detail")):
            with self.subTest(bad=bad):
                check = Mock(side_effect=[valid, bad])
                best, report = select({"a": b"0"}, {"a": b"1"}, check)
                self.assertEqual(best, {"a": b"0"})
                self.assertTrue(report["attempts"][1]["error"])
                self.assertNotIn("private detail", str(report))
                self.assertEqual(report["used"], 2)

    def test_invalid_baseline_and_invalid_inputs_fail_before_selection(self):
        for result in (None, [], outcomes(a=1), RuntimeError("failed")):
            with self.assertRaises(ValueError):
                select({}, {}, Mock(side_effect=[result]))
        check = Mock()
        for tree in ({"x": bytearray(b"bad")}, {"": b""}, {0: b""}, None, {"x": "text"}):
            with self.assertRaises(ValueError):
                select({}, tree, check)
        for n in (None, 0, 1, -1, 2.0, True):
            with self.assertRaises(ValueError):
                select({}, {}, check, budget=n)
        check.assert_not_called()

    def test_check_cannot_change_reviewed_sources_or_add_a_third_version(self):
        before, after = {"x": b"base"}, {"x": b"candidate"}

        def check(tree):
            if tree["x"] == b"candidate":
                tree["x"] = b"unreviewed"
                return outcomes(ok=True)
            return outcomes(ok=False)

        best, report = select(before, after, check)
        self.assertEqual(best, before)
        self.assertEqual(after, {"x": b"candidate"})
        self.assertEqual(report["attempts"][1]["error"], "tree_changed")
        self.assertNotIn("unreviewed", str(report))

    def test_only_normalized_evidence_is_kept(self):
        def check(tree):
            return [{"name": "outcome", "passed": bool(tree), "detail": "private diagnostic"}]

        source = {"example.py": b"raise Exception('never load this source')"}
        best, report = select({}, source, check)
        self.assertEqual(best, source)
        self.assertNotIn("private diagnostic", str(report))
        self.assertNotIn("never load", str(report))
        self.assertEqual(report["attempts"][1]["checks"], outcomes(outcome=True))
