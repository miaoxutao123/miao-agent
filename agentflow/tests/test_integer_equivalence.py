"""Prove the integer-domain helper against small exhaustively enumerated reference sets."""
from hashlib import sha256
from itertools import product
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from miao.integer_equivalence import Comparison, IntegerDomain, TEST, branch_literals, counterexample

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / "scripts"), *sys.path]):
    import corpus19
    import corpus_verify19 as verifier


class DomainTests(unittest.TestCase):
    def test_all_six_relations_against_exhaustive_i8(self):
        domain = IntegerDomain(8)
        nums = sorted(range(-128, 128), key=lambda n: (abs(n), n))
        for a, b, left, right in product(TEST, TEST, (-128, -1, 0, 127), (-128, 0, 1, 127)):
            expected = next((n for n in nums if TEST[a](n, left) != TEST[b](right, n)), None)
            witness = counterexample(Comparison(a, left), Comparison(b, right, swapped=True), domain)
            self.assertEqual(witness["inputs"]["x"] if witness else None, expected)

    def test_dynamic_value_order_and_unsigned_boundaries(self):
        unsigned = IntegerDomain(8, signed=False)
        for a, b in product(TEST, repeat=2):
            witness = counterexample(Comparison(a), Comparison(b, swapped=True), unsigned)
            if witness is None:
                self.assertTrue(all(TEST[a](x, y) == TEST[b](y, x)
                                    for x, y in product(range(256), repeat=2)))
                continue
            x, y = witness["inputs"]["x"], witness["inputs"]["y"]
            self.assertTrue(0 <= x <= 255 and 0 <= y <= 255)
            self.assertEqual((witness["expected"], witness["actual"]), (TEST[a](x, y), TEST[b](y, x)))
            self.assertNotEqual(witness["expected"], witness["actual"])
            self.assertLessEqual(abs(x-y), 1)
        self.assertIsNone(counterexample(Comparison("<=", 0), Comparison("==", 0), unsigned))
        self.assertIsNotNone(counterexample(Comparison("<=", 0), Comparison("==", 0)))

    def test_no_machine_wraparound_or_mixed_domains(self):
        for domain in (IntegerDomain(8, False), IntegerDomain(16), IntegerDomain(64)):
            lo, hi = domain.bounds()
            for op, threshold in (("<", lo), (">=", lo), (">", hi), ("<=", hi)):
                self.assertIsNone(Comparison(op, threshold).shifted(domain))
            for n in (lo-1, hi+1, False, 0.25):
                with self.assertRaises(ValueError):
                    counterexample(Comparison("<", n), Comparison("<", 0), domain)
            ref = Comparison(">=", hi)
            self.assertEqual(ref.shifted(domain), Comparison(">", hi-1))
            self.assertIsNone(counterexample(ref, ref.shifted(domain), domain))
        with self.assertRaises(ValueError):
            counterexample(Comparison(">"), Comparison(">", 0))
        bound = 10 ** 100
        self.assertIsNone(counterexample(Comparison(">=", bound), Comparison(">", bound-1)))

    def test_branch_domain_requires_exhaustive_local_assignment(self):
        source = "if flag:\n x = 1\nelse:\n x = 2\n"
        for intervening, expected in [("other = x\n", [1, 2]), ("x = 3\n", None),
                                      ("run()\n", None), ("if change:\n x = 3\n", None)]:
            code = source + intervening
            values = branch_literals(code + "if x >= 2:\n pass", code.count("\n")+1, "x")
            self.assertEqual(values, expected)
        self.assertIsNone(branch_literals("if flag:\n x = 1\nif x >= 2:\n pass", 3, "x"))
        a, b = Comparison("==", 2), Comparison(">=", 2)
        self.assertIsNone(counterexample(a, b, possibilities=[1, 2]))
        self.assertEqual(counterexample(a, b)["inputs"], {"x": 3})
        with self.assertRaises(ValueError):
            counterexample(a, b, possibilities=[])


class ReplayTests(unittest.TestCase):
    def test_reject_changed_input_and_different_operands(self):
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            verifier.verify(b"{}")
        with self.assertRaisesRegex(ValueError, "incomplete"):
            verifier.verify(b'{"schema":"other"}', sha256(b'{"schema":"other"}').hexdigest())
        ref = verifier.Expression("len(a)", ">", "1")
        for candidate in (verifier.Expression("len(b)", ">", "1"), verifier.Expression("len(a)", ">", "x + 1")):
            with self.assertRaises(ValueError):
                ref.comparison(candidate)

    def test_program_replay_round_trip_by_language(self):
        wanted = {"pathspec", "click", "gofumpt", "time"}
        with TemporaryDirectory() as root:
            for meta, files, case in corpus19.snapshots():
                if meta["name"] not in wanted:
                    continue
                wanted.remove(meta["name"])
                sample, _ = corpus19.prepare(meta, files, case)
                sample.update(line_hit=True, proposal={"op": ">=" if meta["lang"] == "py" else case[2]},
                              request_id="local-only", fixed=False)
                row = verifier.replay(Path(root), meta, case, files, sample, True)
                self.assertTrue(row["swapped"]["equivalent"])
                self.assertFalse(row["negative"]["equivalent"])
                if meta["name"] == "pathspec":
                    self.assertFalse(row["proposal"]["equivalent"])
                    self.assertTrue(row["local_equivalent"])
                elif meta["name"] == "click":
                    self.assertEqual(row["proposal"]["witness"]["inputs"], {"x": 0})
                else:
                    self.assertTrue(row["proposal"]["equivalent"])
        self.assertFalse(wanted)
