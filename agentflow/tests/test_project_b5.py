"""Receipt-only checks. Never start a submitted program or a model."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import project_b5 as project
import project_b5_verify as verifier


g = project.g


class Project(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(g, "ROOT", folder))
        self.enterContext(redirect_stdout(StringIO()))
        self.child = self.enterContext(patch.object(verifier.subprocess, "run", side_effect=AssertionError()))
        self.base = g.setup("power", True, True)
        self.calls = []
        self.catalog = {m: dict(via_proxy=m != g.QWEN, local_strata=m == g.QWEN) for _, _, m in g.STAGES}

    def fake(self, route, body=None):
        if route == "models":
            return self.catalog
        self.assertEqual(route, "project/propose")
        stage, lane, model = g.STAGES[len(self.calls)]
        self.assertEqual(body["task"]["lane"], lane)
        self.assertIs(body["synthetic"], model != g.QWEN)
        self.assertEqual(project.DELTA in body["prompt"], stage in ("alerts.py", "delta_review"))
        self.calls.append(stage)
        text = (f"raise AssertionError('must never execute')\ndef {project.ENTRY[stage]}(): pass"
                if stage in project.ENTRY else "synthetic prose")
        return dict(request=stage, model=model, via_proxy=model != g.QWEN, text=text, usage={})

    def draft(self):
        answers, checkpoint = g.drive(self.base, self.fake)
        result = g.materialize(self.base, answers, checkpoint, write=True)
        self.assertFalse(result["executed"])
        self.assertEqual(len(self.calls), 8)
        return result["bundle_sha256"]

    def test_no_execution_even_with_review(self):
        pin = self.draft()
        files, _, count = verifier.checked(self.base, pin)
        self.assertEqual(set(files), set(project.ENTRY))
        self.assertEqual(count, 8)
        self.child.assert_not_called()

    def test_wrong_pin_and_mutation_rejected_before_child(self):
        pin = self.draft()
        with self.assertRaises(ValueError):
            verifier.verify(self.base, "0" * 64)
        (self.base / "repo" / "alerts.py").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            verifier.verify(self.base, pin)
        self.child.assert_not_called()

    def test_replay_rejects_changed_chain(self):
        pin = self.draft()
        (self.base / "events" / "01.request.json").write_bytes(b"{}")
        with self.assertRaises(ValueError):
            verifier.verify(self.base, pin)
        self.child.assert_not_called()

    def test_wrong_route_rejected_before_proposal(self):
        self.catalog[g.KIMI]["via_proxy"] = False
        with self.assertRaises(ValueError):
            g.drive(self.base, self.fake)
        self.assertEqual(self.calls, [])

    def test_separate_scores_no_float_or_bool_coercion(self):
        for cases in (list(verifier.core_cases()), list(verifier.delta_cases())):
            names = [c[0] for c in cases]
            self.assertEqual(len(set(names)), len(cases))
            expected = [dict(error="ValueError") if row[-1] is ValueError else dict(value=row[-1]) for row in cases]
            self.assertEqual(verifier.grade(cases, expected)["passed"], len(cases))
            expected[0] = {"error": "TypeError"}
            self.assertEqual(verifier.grade(cases, expected)["passed"], len(cases) - 1)
        for actual in (True, 1.0):
            self.assertEqual(verifier.grade([("n", "count", [], 1)], [{"value": actual}])["passed"], 0)
