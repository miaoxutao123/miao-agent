"""Compare simple decision trees across integer intervals without running proposed code."""
import unittest

from miao.behavior_checks import owner_checks
from miao.approval_judge import check_intent


def probe(source, expected):
    edit = {}
    owner_checks("assert cost(x) == (" + expected + ")", {"fee.py": (source, 1, 1)}, {"fee.py": edit})
    return edit["checks"][0]


PLAN = """def cost(n):
    if n <= -1:
        return 0
    elif n < 50:
        return n * 2
    return 100
"""
RULE = "0 if x < 0 else 2*x if x <= 49 else 100"


class DecisionTests(unittest.TestCase):
    def test_equivalent_including_guards_and_if_expressions(self):
        self.assertEqual(probe(PLAN, RULE)["domain"], "piecewise_integers")
        self.assertTrue(probe(PLAN, RULE)["passed"])
        self.assertTrue(probe(PLAN.replace("n < 50", "0 <= n < 50"), RULE)["passed"])
        self.assertTrue(probe(PLAN.replace("n < 50", "not (n < 0 or n >= 50)"), RULE)["passed"])

    def test_detect_a_candidate_only_cut_and_the_slope_after_the_last_cut(self):
        for wrong in [PLAN.replace("n < 50", "n != 32 and n < 50"),
                      PLAN.replace("return 100", "return n - 900 if n > 999 else 100")]:
            counter = probe(wrong, RULE)
            self.assertEqual(counter["domain"], "piecewise_integers")
            self.assertFalse(counter["passed"])
            self.assertIn("example", counter)

    def test_never_certify_non_affine_or_unreachable_side_effects(self):
        finite = probe("def cost(n): return n % 2 if n > 0 else 0", "x % 2 if x > 0 else 0")
        self.assertTrue(finite["passed"])
        self.assertNotIn("domain", finite)
        for replacement in ["external(n) if n == 3000 else 100", "100\n    f()", "1 if x else 0"]:
            self.assertFalse(probe(PLAN.replace("return 100","return "+replacement), RULE)["passed"])

    def test_model_dissent_stays_manual_even_when_contract_passes(self):
        edit = {"path":"fee.py", "checks":[probe(PLAN, RULE)]}
        vote = check_intent("verify", [edit], {"reason":"边界可能错误", "verdict":"manual"})
        self.assertEqual(vote["verdict"], "manual")
        self.assertIn("断言通过", vote["reason"])
        self.assertEqual(vote["model_reason"], "边界可能错误")

    def test_incomplete_paths_are_manual(self):
        self.assertEqual(probe(PLAN.split("    return 100")[0], RULE)["count"], 0)
        self.assertFalse(probe("def cost(n): return True if n >= 0 else False", "1 if x >= 0 else 0")["passed"])
