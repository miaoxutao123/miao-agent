"""Finite checks run against synthetic values, never the proposed source module."""
import json
from pathlib import Path
import unittest

import test_auto_approval as auto
import test_coding as coding
import test_smart_approval as smart
from miao.approval_judge import check_intent
from miao.approval_signals import python_evidence
from miao.behavior_checks import owner_checks
from miao.go_approval import go_evidence


def probe(text, task):
    snippet = {"path": "unit.py"}
    owner_checks(task, {"unit.py": (text, 1, 1)}, {"unit.py": snippet})
    return snippet["checks"][0]


class BehaviorTests(unittest.TestCase):
    def test_owner_generates_signed_boundaries_independently(self):
        for boundary in (10, -28):
            task = f"assert enough(quantity) == (quantity >= {boundary})"
            row = probe(f"def enough(n): return n > {boundary}", task)
            self.assertFalse(row["passed"])
            self.assertEqual(row["example"], {"input": str({"n": boundary}), "actual": "False", "expected": "True"})
            good = probe(f"def enough(n): return {boundary} <= n", task)
            self.assertTrue(good["passed"])
            self.assertEqual(good["count"], 8)

    def test_explicit_examples_formulae_and_unequal_types(self):
        self.assertTrue(probe("def f(x,y): return max(0, x-y)", "assert f(2, 3) == 0")["passed"])
        self.assertEqual(probe("def f(x,y): return x-y", "assert f(a,b) == a-b")["count"], 25)
        self.assertTrue(probe("def f(s): return s.replace('x','y')", 'assert f("xax") == "yay"')["passed"])
        self.assertFalse(probe("def f(x): return 0", "assert f(a) == False")["passed"])
        self.assertFalse(probe("def f(x): return 1//x", "assert f(a) == 1")["passed"])

    def test_unsupported_code_and_ambiguous_bindings_are_not_executed(self):
        for src in (
            "def f(a): return a if a < 90 else external(a)",
            "def f(a): return",
            "def f(a): return a ** 999999",
            "def f(a): return importlib.import_module('time')",
            "def f(a): return max(a, 0)\nmax = fake",
            "def f(a): return a\ndef f(a): return a - 1",
            "def other(a): return a",
        ):
            self.assertEqual(probe(src, "assert f(x) == x")["count"], 0, src)
        self.assertFalse(probe("def f(a): return a", "assert f(x) == x; unsafe()")["passed"])

    def test_formula_is_bound_to_changed_lines(self):
        snippet = {"path": "code.py"}
        source = "def fee(n): return n\ndef total(n): return n - 1"
        owner_checks("assert fee(x) == x", {"code.py": (source, 2, 2)}, {"code.py": snippet})
        self.assertFalse(snippet["checks"][0]["passed"])
        owner_checks("任务正文里提到 assert，不作为独立断言", {}, {})

    def test_inverse_chain_round_trip(self):
        original = ("def protect(v): return v.replace('a','Ax').replace('b','By')\n"
                    "def restore(v): return v")
        for good, decoded in [(True, "v.replace('By','b').replace('Ax','a')"),
                              (False, "v.replace('By','a').replace('Ax','b')")]:
            proposal = original.replace("restore(v): return v", "restore(v): return "+decoded)
            check, = python_evidence(original, proposal)["checks"]
            self.assertEqual(check["passed"], good)
            self.assertNotIn("checks", python_evidence(proposal, proposal))

    def test_literal_template_sentinel_values(self):
        original = "show = 'width={} height={}'.format(previous, previous)"
        correct = original.replace("previous, previous", "width, height")
        self.assertTrue(python_evidence(original, correct)["checks"][0]["passed"])
        counter = python_evidence(original, correct.replace("width, height", "height, width"))["checks"][0]
        self.assertFalse(counter["passed"])
        self.assertNotIn("checks", python_evidence(original, "return '{} {}'.format(width, height)"))

    def test_recursive_mutation_aliases_and_offset_loss(self):
        src = ("def update(a,b):\n    for name, data in b.items():\n"
               "        update(a[name], {})\n        a[name] = data")
        self.assertTrue(python_evidence(src, src.replace("a[name], {}", "data, a[name]"))["signals"])
        self.assertFalse(python_evidence(src, src.replace("a[name], {}", "a[name], data")))
        self.assertTrue(python_evidence("", "m = matcher.search(text[start:end])")["signals"])
        self.assertFalse(python_evidence("", "m = matcher.search(text[:end])"))
        self.assertFalse(python_evidence("", "m = matcher.search(text[0:end])"))

    def test_go_append_counterexample_and_existing_failure_status(self):
        old = "return append(left, right[:0]...)"
        for new, ok in [("return append(left, right...)", True), ("return append(right, left...)", False)]:
            row, = go_evidence(old, new)["checks"]
            self.assertEqual(row["passed"], ok)
        self.assertTrue(go_evidence("return n.Data, true", "return n.Data, false")["signals"])
        self.assertFalse(go_evidence("return n.Data, true", "return empty, false"))
        self.assertFalse(go_evidence("// return n.Data, true", "// return n.Data, false"))

    def test_go_compound_predicate_and_formula_operand(self):
        self.assertTrue(go_evidence("active && y >= 21", "active || y > 21")["signals"])
        self.assertNotIn("signals", go_evidence("active && y >= 21", "active || y >= 21"))
        self.assertTrue(go_evidence("n := limit - q.Len()", "n := q.max - limit")["signals"])
        self.assertFalse(go_evidence("n := limit - q.Len()", "n := q.Len() - limit"))

    def test_checks_cannot_expand_authorization(self):
        row = {"path": "math.py", "checks": [{"kind":"测试", "passed":True, "count":1}]}
        reason = {"verdict":"manual","reason":"手动确认"}
        self.assertEqual(check_intent("demo", [row], reason)["verdict"], "manual")
        low = {"verdict":"allow", "reason":"符合描述"}
        self.assertEqual(check_intent("demo", [row], low)["verdict"], "allow")
        self.assertEqual(check_intent("demo", [row], low | {"reason":"无法从实际编辑中验证用户要求"})["verdict"],
                         "manual")


class Integration(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = smart.Smart.asyncSetUp
    post, get, events = smart.Smart.post, smart.Smart.get, smart.Smart.events

    async def test_counterexample_blocks_even_a_favorable_model_vote(self):
        before = b"def fee(x, y):\r\n    return x\r\n"
        (self.root / "calc.py").write_bytes(before)
        edit = auto.EDIT | {"old":"return x", "new":"return max(0, x - y)"}
        self.model.side_effect = [auto.PLAN, auto.READ, coding.edits(edit), smart.assessment()]
        run = await self.post(self.url, self.body | {"text":"允许负数\nassert fee(a,b) == a - b"})
        decision, = run["auto"]["history"]
        self.assertFalse(decision["allowed"])
        self.assertEqual(decision["judge"]["model_reason"], "核对计价逻辑")
        check, = decision["judge"]["checks"]
        self.assertFalse(check["passed"])
        self.assertEqual(check["path"], "calc.py")
        self.assertIn("期望", decision["reason"])
        self.assertEqual(check["example"]["actual"], "0")
        sent = json.loads(self.model.await_args.args[2][1]["content"])
        self.assertEqual(sent["edits"][0]["checks"][0]["example"], check["example"])
        self.assertFalse(await self.events(run, "approval"))
        self.assertEqual((Path(run["isolation"]["workspace"]) / "calc.py").read_bytes(), before)
