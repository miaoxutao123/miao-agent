"""Local fakes only. Never launch the draft, a verifier subprocess or a gateway."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import project_b5_repair as r
import project_b5_verify as verifier


class Repair(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(redirect_stdout(StringIO()))
        self.child = self.enterContext(patch.object(verifier.subprocess, "run", side_effect=AssertionError()))
        self.answers = {k: f"# original {k}\n" for k in r.ENTRY}
        self.answers.update(review="FIX\n- **meter.py**：A\n- **billing.py**：B\n- **report.py**：do not quote",
                            delta_review="FIX\n- **meter.py**：C\n- **billing.py**：D\n- **alerts.py**：E",
                            plan="omit plan", cases="omit suggestions")
        self.chain = "7" * 64
        self.work = r.start(self.base, "first", self.answers, self.chain, list(r.PARAMS))
        self.names, self.requests = iter(r.PARAMS), []

    def fake(self, path, body=None):
        if path == "models":
            return {"qwen4": {"local_strata": True, "via_proxy": False}}
        self.assertEqual(path, "project/propose")
        self.requests.append(body)
        name = next(self.names)
        return dict(request=name, usage={}, model="qwen4", via_proxy=False,
                    text=f"raise RuntimeError('never load')\ndef {r.ENTRY[name]}({','.join(r.PARAMS[name])}): pass")

    def state(self):
        return r.replay(self.work, self.answers, self.chain)[1]

    def generate(self, api=None):
        return r.drive(self.work, self.answers, self.chain, api or self.fake, self.state())

    def test_local_only_per_file_prompt_and_snapshots(self):
        result = self.generate()
        self.assertEqual(result, self.state())
        self.assertFalse(result["pending"])
        self.assertEqual(len(self.requests), 3)
        for i, (name, req) in enumerate(zip(r.PARAMS, self.requests, strict=True), 1):
            self.assertFalse(req["synthetic"])
            self.assertEqual(req["task"], {"lane": "read"})
            self.assertIn(self.answers[name].strip(), req["prompt"])
            for other in r.ENTRY:
                if other != name:
                    self.assertNotIn(self.answers[other].strip(), req["prompt"])
            for line in ("omit plan", "omit suggestions", "do not quote"):
                self.assertNotIn(line, req["prompt"])
            step = self.work / "steps" / f"{i:02}"
            self.assertEqual({p.name for p in (step / "repo").iterdir()}, set(r.ENTRY))
            self.assertEqual(r.g.digest((step / "checkpoint.json").read_bytes()),
                             result["history"][i - 1]["checkpoint"])
        self.assertIn("**meter.py**：A", self.requests[0]["prompt"])
        self.assertIn("**meter.py**：C", self.requests[0]["prompt"])
        self.assertNotIn("**billing.py**：B", self.requests[0]["prompt"])
        self.assertEqual((self.work / "repo/report.py").read_text(), self.answers["report.py"])
        self.child.assert_not_called()

    def test_nonlocal_model_never_receives_source(self):
        for meta in ({"local_strata": False}, {"local_strata": True, "via_proxy": True}):
            with self.assertRaises(ValueError):
                self.generate(lambda path: {"qwen4": meta})
        self.assertFalse(list((self.work / "steps").iterdir()))

    def test_compilable_changed_signature_preserved_and_retry_appended(self):
        def invalid(path, body=None):
            if body is None:
                return self.fake(path)
            return dict(request="m", model="qwen4", via_proxy=False, usage={}, text="def parse(x): pass")

        with self.assertRaises(ValueError):
            self.generate(invalid)
        original = self.state()
        self.assertEqual(original["issue"], "signature_mismatch")
        self.assertTrue((self.work / "steps/01/repo/meter.py").is_file())
        self.assertFalse((self.work / "repo").exists())
        final = self.generate()
        self.assertEqual(final["history"][0], original["history"][0])
        self.assertEqual(len(final["history"]), 4)

    def test_unknown_outcome_does_not_trigger_an_automatic_retry(self):
        def uncertain(path, body=None):
            if body is None:
                return self.fake(path)
            raise OSError("should not log this")

        with self.assertRaises(ValueError):
            self.generate(uncertain)
        self.assertEqual(self.state()["issue"], "unconfirmed")
        reply = json.loads((self.work / "steps/01/response.json").read_bytes())
        self.assertEqual(reply["error"], "OSError")
        self.assertNotIn("should not log this", str(reply))
        self.assertEqual(len(self.state()["history"]), 1)

    def test_pin_and_intermediate_mutation_rejected_before_execution(self):
        result = self.generate()
        with self.assertRaises(ValueError):
            r.verify(self.work, self.answers, self.chain, "0" * 64, True)
        (self.work / "steps/02/repo/meter.py").write_text("changed", encoding="utf8")
        with self.assertRaises(ValueError):
            r.verify(self.work, self.answers, self.chain, result["bundle_sha256"], True)
        self.child.assert_not_called()

    def test_guard_uses_identical_case_sets_with_whole_trees(self):
        result = self.generate()
        files = []

        def fake_run(base, tree, cases):
            files.append((set(tree), len(cases)))
            expected = [dict(error="ValueError") if c[-1] is ValueError else dict(value=c[-1]) for c in cases]
            if "alerts.py" not in tree:
                if tree["meter.py"].startswith(b"raise"):
                    expected[0] = {"error": "regression"}
                if not tree["billing.py"].startswith(b"raise"):
                    expected[1] = {"error": "old defect"}
            return expected

        with patch.object(verifier, "run", side_effect=fake_run):
            report, receipt = r.verify(self.work, self.answers, self.chain, result["bundle_sha256"], True)
        self.assertEqual(report["guard"]["rollbacks"], ["meter.py"])
        self.assertEqual(report["core"]["passed"], 25)
        self.assertEqual(report["selected"]["core"]["passed"], 26)
        self.assertEqual(report["selected"]["increment"]["passed"], 10)
        self.assertEqual(report["guard"]["used"], 5)  # original, repair, alerts, billing, meter
        self.assertEqual(files, [(set(r.CORE), 26), (set(r.ENTRY), 10)] * report["guard"]["used"])
        self.assertTrue(receipt.is_file())
        self.child.assert_not_called()
