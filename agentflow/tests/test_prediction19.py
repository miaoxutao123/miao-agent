import unittest

from miao import approval_predict
from miao.behavior_checks import owner_checks


class BlindPrediction(unittest.TestCase):
    def test_single_edit_does_not_disclose_candidate(self):
        edit = {"old":"return a", "new":"return secret", "prefix":"def f(a): ", "suffix":"\n",
                "path":"f.py", "added_calls":["secret"]}
        packet = dict(task="fix",edits=[edit])
        self.assertNotIn("secret",str(approval_predict.question(packet)))
        self.assertIsNone(approval_predict.question(packet | dict(previous_files=[])))
        self.assertIsNone(approval_predict.question(packet | dict(edits=[edit,edit])))
        local = {"verdict":"allow", "reason":"initial result"}
        self.assertEqual(approval_predict.reconcile(local,edit,"return (secret)","request")["verdict"],"allow")
        self.assertEqual(approval_predict.reconcile(local,edit,"return a","request")["verdict"],"manual")
        for reply in ("?", "return secret\nprint()", "return secret\nexplanation"):
            self.assertFalse(approval_predict.agrees("f.py",edit["new"],reply))

    def test_call_and_unpack_order_predictions_are_blind(self):
        for path, old in [("x.go","f(v, v)"), ("x.py","a, _ = fields"), ("x.rs","a, a, b")]:
            edit = dict(path=path, old=old, new="LEAK", prefix="", suffix="")
            payload = approval_predict.question(dict(task="correct ordering", edits=[edit]))
            self.assertEqual(payload["old"], old)
            self.assertNotIn("LEAK", str(payload))
            self.assertIsNone(approval_predict.question(dict(task="fix", edits=[edit | {"old":"v"}])))

    def test_exact_counterexample_when_small_samples_agree(self):
        def proof(code):
            edit = {}
            owner_checks("assert f(x) == (x >= 8000000)",
                         {"f.py":(f"def f(a): return {code}",1,1)}, {"f.py":edit})
            return edit["checks"][0]
        self.assertEqual(proof("7999999 < a")["domain"], "integers")
        self.assertTrue(proof("7999999 < a")["passed"])
        self.assertFalse(proof("a > 8000000")["passed"])
        self.assertIn("8000000",proof("a > 8000000")["example"]["input"])

    def test_declared_integer_scope_and_no_calls(self):
        from miao.integer_forms import equivalent
        task = "两个输入均为整数"
        edit = dict(prefix="def f(a,b):\n    ",new="return (a+b)//2")
        self.assertTrue(equivalent(task, edit, "return (b+a)//2"))
        self.assertFalse(equivalent("float inputs", edit, "return (b+a)//2"))
        for left,right in [("a-b", "a+(-b)"), ("a>=b","b<=a"), ("2*(a-b)","a*2-b*2")]:
            self.assertTrue(equivalent(task, edit|{"new":"return "+left}, "return "+right))
        for expr in ("(a+b)//3", "(a+b)//2 + c-c", "f(a,b)", "(a+b)/2", "a//0"):
            self.assertFalse(equivalent(task,edit,"return "+expr))
        self.assertFalse(equivalent(task,edit|{"prefix":"def f(a,b):\n    a=float(a)\n    "},"return (b+a)//2"))

    def test_counterexample_over_reachable_branch(self):
        self.assertFalse(approval_predict.agrees("test.rs","if a < b {","if a <= b {"))
