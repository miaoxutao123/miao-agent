"""Guard the blind denominators and keep first model failures immutable."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / "scripts"), *sys.path]):
    import assessment18 as metrics
    from module_cases18 import suite


class GuardTests(unittest.TestCase):
    def test_fresh_measurements_do_not_require_historical_runs(self):
        fresh = metrics.rounds(fresh=True)
        archive = metrics.rounds(final=True)
        self.assertEqual(len(fresh), 6)
        self.assertLess(fresh.items(), archive.items())
        self.assertNotIn("before", fresh)
        self.assertEqual(list(archive.values()).count("audit"), 1)

    def test_predeclared_module_archive_and_private_probe(self):
        samples = suite()
        self.assertEqual(tuple(s.title for s in samples), metrics.GROUPS["modules"])
        self.assertEqual(len({s.origins[0] for s in samples}), 6)
        for sample in samples:
            initial = sample.seed()
            self.assertEqual({k for k in initial if initial[k] != sample.originals[k]}, sample.faults.keys())
            self.assertTrue(sample.origins[2] in initial)
            self.assertEqual(len(sample.probe(initial)), len(initial)+1)
            self.assertFalse(any(p.endswith("zz_miao_test.go") for p in initial))

    def test_only_invalid_preinference_control_may_be_replaced(self):
        original = dict(id="one", phase="seed", targets=[{"tag":"X"}], reference={"passed":True},
                        seed={"state":"failed", "triggered":[]}, usage={}, origins=["project"],
                        title="seed", profile="go")
        corrected = original | dict(seed={"state":"failed","triggered":["X"]},
                                    phase="approval", ok=False, models=["qwen4"], error="unapproved_variant")
        self.assertEqual(metrics.classify(original), "invalid_control")
        self.assertEqual(metrics.classify(corrected), "unapproved_variant")
        rows = {"one": original}
        metrics.recheck(rows, corrected)
        self.assertEqual(rows["one"], corrected)
        for prior in (corrected, original | dict(usage={"model_calls":1}), original | dict(origins=["other"])):
            with self.assertRaises(ValueError):
                metrics.recheck({"one":prior}, corrected)

    def test_unsupported_and_unsubmitted_are_not_dropped(self):
        rows = [dict(outcome=k, calls=1, tokens=20)
                for k in ("passed","unapproved_variant","no_proposal","invalid_control")]
        summary = metrics.tally(rows)
        self.assertEqual((summary["planned"],summary["eligible"],summary["passed"]),(4,3,1))
        self.assertEqual(summary["rate"], 1/3)
        self.assertIsNone(metrics.tally([])["rate"])
