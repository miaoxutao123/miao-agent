"""Offline integration through the real isolated worker and disposable Git worktrees."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from miao.delivery import validate
from miao.recursive_code import CodingLoop, git, graph, ok, verify


# Declare the consumer first to make accidental dictionary-order execution visible.
TASKS = {"word": ["clean"], "clean": []}
CASES = {"clean": [["  猫  ", "猫"], ["", ""]],
         "word": [[" 猫 ", True], ["123", False], ["  ", False]]}


class RecursiveCodingTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "port"

    def test_shared_dependency_and_rejected_plans(self):
        deps = {"final": ["left", "right"], "right": ["base"], "left": ["base"], "base": []}
        self.assertEqual(list(graph(["final"], deps)), ["base", "left", "right", "final"])
        for invalid in ({"a": ["b"], "b": ["a"]}, {"a": ["b", "b"], "b": []}, {"not valid": []}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                graph(invalid, invalid)
        for cases in ({"word": CASES["word"]}, CASES | {"clean": []}):
            with self.assertRaisesRegex(ValueError, "coverage"):
                CodingLoop(self.root, TASKS, cases)
            self.assertFalse(self.root.exists())

    def test_worker_rejects_invalid_proposals_before_checks(self):
        self.root.mkdir()
        path = self.root / "word.py"
        for body, reason in (
            ("def other(text): return True", "requested function name"),
            ("def word(text): return True\ndef extra(text): return False", "exactly one function"),
            ("def word(text): return text.upper()", "unsupported attribute"),
            ("def word(text): return (", "never closed"),
        ):
            with self.subTest(body=body):
                path.write_text(body, encoding="utf8")
                report = verify(self.root, {"word": []}, {"word": CASES["word"]})
                self.assertFalse(report["compiled"])
                self.assertEqual(report["checks"], 0)
                self.assertIn(reason, report["diagnostic"])
                self.assertFalse(ok(report))

        # Even an equivalent implementation must use the requested dependency.
        (self.root / "clean.py").write_text("def clean(text): return text.strip()\n", encoding="utf8")
        path.write_text("from .clean import clean\n\n\ndef word(text): return text.strip().isalpha()\n", encoding="utf8")
        report = verify(self.root, graph(TASKS, TASKS), CASES)
        self.assertFalse(report["compiled"])
        self.assertIn("call dependencies: clean", report["diagnostic"])

    def test_feedback_repair_and_verified_merges(self):
        loop = CodingLoop(self.root, TASKS, CASES)
        bad = "def word(text):\n    return bool(clean(text))\n"
        calls, outcomes, receipts = [], [], []

        def propose(name, deps, previous, diagnostic, attempt):
            calls.append((name, attempt))
            self.assertEqual(deps, TASKS[name])
            if attempt == 1:
                self.assertEqual((previous, diagnostic), ("", ""))
            if name == "clean":
                return dict(model="fixture", text="```python\ndef clean(text): return text.strip()\n```")
            self.assertTrue((self.root / "clean.py").is_file())
            self.assertFalse((self.root / "word.py").exists())
            if attempt == 1:
                return dict(model="fixture", text=bad)
            self.assertEqual(previous, bad)
            self.assertIn("word('123') got True, wanted False", diagnostic)
            return dict(model="repair", text="def word(text): return clean(text).isalpha()")

        success = loop.run(propose, lambda p, passed: outcomes.append((p["model"], passed)),
                           lambda state: receipts.append(loop.receipt(state, [])), attempts=2)
        self.assertTrue(success)
        self.assertEqual(calls, [("clean", 1), ("word", 1), ("word", 2)])
        self.assertEqual(outcomes, [("fixture", True), ("fixture", False), ("repair", True)])
        self.assertEqual([r["tasks"][1]["status"] for r in receipts], ["pending", "failed", "passed"])
        self.assertEqual([r["differences"] for r in receipts], [0, 1, 0])
        self.assertEqual([r["revision"] for r in receipts], [1, 2, 3])
        final = loop.receipt("merged", [])
        for receipt in [*receipts, final]:
            validate(receipt)
        self.assertEqual((final["passed"], final["attempts"], final["repairs"], final["checks"]), (2, 3, 1, 5))
        self.assertEqual(final["tasks"][1]["model"], "repair")
        self.assertEqual([m["regression"] for m in loop.merges], [2, 5])
        head = loop.base
        for task, merge in zip(final["tasks"], loop.merges):
            self.assertEqual((merge["id"], merge["before"]), (task["id"], head))
            parents = git(self.root, "show", "-s", "--format=%P", merge["commit"]).split()
            self.assertEqual(parents, [head, merge["branch"]])
            self.assertEqual(task["sha256"], sha256((self.root / task["path"]).read_bytes()).hexdigest())
            head = merge["commit"]
        self.assertEqual(final["commit"], head)
        self.assertEqual(git(self.root, "status", "--porcelain"), "")
        hidden = {"word": [["  Aé\t", True], [" a-b ", False]]}
        self.assertTrue(ok(verify(self.root, loop.plan, hidden)))

    def test_failed_task_splits_then_revisits_parent_without_replaying_siblings(self):
        cases = {"ready":[["a",1]], "word":CASES["word"], "clean":CASES["clean"]}
        loop = CodingLoop(self.root, {"ready":[],"word":[]}, cases)
        names, snapshots = [], []
        def propose(name,deps,previous,diagnostic,attempt):
            names.append(name)
            code = {"ready":"def ready(s): return len(s)", "clean":"def clean(s): return s.strip()",
                    "word":"def word(s): return s.isalpha()"}[name]
            if deps:
                self.assertEqual(deps, ["clean"])
                self.assertIn("got False", diagnostic)
                code = "def word(s): return clean(s).isalpha()"
            return dict(model="qwen4",text=code)
        self.assertTrue(loop.run(propose,lambda *args:None,lambda state:snapshots.append(loop.receipt(state,[])),
                                 split=lambda task, failure:"clean"))
        self.assertEqual(names,["ready","word","clean","word"])
        self.assertEqual([s["total"] for s in snapshots],[2,2,3,3])
        self.assertEqual([s["passed"] for s in snapshots],[1,1,2,3])
        for snapshot in snapshots:
            validate(snapshot)
        receipt=loop.receipt("merged",[])
        self.assertEqual((receipt["attempts"],receipt["repairs"]),(4,1))
        self.assertTrue(ok(verify(self.root,loop.plan,{"word":[["  snow ",True]]})))

    def test_attempt_limit_blocks_dependents_and_preserves_base(self):
        loop = CodingLoop(self.root, TASKS, CASES)
        calls, outcomes, receipts = [], [], []

        def fail(name, deps, previous, diagnostic, attempt):
            calls.append((name, attempt))
            if attempt == 2:
                self.assertIn("never closed", diagnostic)
                self.assertTrue(previous.endswith("(\n"))
            code = "(" if attempt == 1 else "text.rstrip()"
            return dict(model="fixture", text="def clean(text): return " + code)

        success = loop.run(fail, lambda _, passed: outcomes.append(passed),
                           lambda state: receipts.append(loop.receipt(state, [])), attempts=2)
        self.assertFalse(success)
        self.assertEqual(calls, [("clean", 1), ("clean", 2)])
        self.assertEqual(outcomes, [False, False])
        self.assertEqual([step["compiled"] for step in loop.steps], [False, True])
        self.assertEqual([r["checks"] for r in receipts], [0, 2])
        final = loop.receipt("failed", [])
        validate(final)
        self.assertEqual([task["status"] for task in final["tasks"]], ["failed", "pending"])
        self.assertEqual((final["passed"], final["repairs"], final["differences"]), (0, 1, 1))
        self.assertEqual(loop.merges, [])
        self.assertEqual(git(self.root, "rev-parse", "HEAD"), loop.base)
        self.assertEqual(git(self.root, "status", "--porcelain"), "")
        self.assertFalse((self.root.parent / "candidate-word").exists())
