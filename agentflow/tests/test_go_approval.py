"""Isolated checks for Go patch evidence. No provider or project execution."""
import unittest

from miao.go_approval import go_evidence


class GoEvidence(unittest.TestCase):
    def test_removed_precondition_and_required_disagreement(self):
        for old, new in (
                ("if valid && enabled {", "if enabled {"),
                ("if enabled {", "if true {"),
                ("if authorized { access() }", "access()"),
                ("if active && ready {", "if active || ready {"),
                ("if done {", "if done || true {"),
                ("i < len(buf) && visible", "i < len(buf) || visible"),
                ("return a != b", "return a != b && x != y"),
                ("x > 0 || (x % 3 == 0)", "x % 3 == 0")):
            with self.subTest(new=new):
                self.assertTrue(go_evidence(old, new).get("signals"))

    def test_boolean_rewrite_keeps_context_without_blanket_block(self):
        for old, new in (("a && b", "a || b"), ("a || b", "a && b"),
                         ("return a != b", "return a != b || p != q"),
                         ("if a == b {", "if strings.EqualFold(a,b) {")):
            with self.subTest(new=new):
                evidence = go_evidence(old, new)
                self.assertNotIn("signals", evidence)
                self.assertTrue(evidence["behavior"])

    def test_copy_direction_is_a_fact_and_offsets_are_hazards(self):
        src = "copy(dst, src)"
        reversed_copy = go_evidence(src, "copy(src, dst)")
        self.assertNotIn("signals", reversed_copy)
        self.assertIn("从 dst 复制到 src", reversed_copy["behavior"][0])
        for proposal in ("copy(dst[n:],src)", "copy(dst, src[2:])", "copy(dst[:count],src)"):
            with self.subTest(proposal=proposal):
                self.assertTrue(go_evidence(src, proposal)["signals"])
        self.assertNotIn("signals", go_evidence(src, "copy(dst[0:],src)"))
        self.assertTrue(go_evidence("return v[:n]", "return v[1:n]")["signals"])

    def test_encoding_round_trip(self):
        for proposal in ("return string([]rune(raw))", "return string(bytes.Runes(blob))"):
            self.assertIn("UTF-8", go_evidence("return raw", proposal)["signals"][0])
        self.assertNotIn("signals", go_evidence("return raw", "return string([]byte(raw))"))

    def test_unchanged_hazards_literals_and_ordinary_edits(self):
        for old, new in (
                ("return string([]rune(old))", "return string([]rune(current))"),
                ("copy(dst[1:], src)", "copy(dst[1:], other)"),
                ("return x", 'return "copy(dst[1:], src) && string([]rune(x))"'),
                ("left - right", "right - left"),
                ("if a {", "if ok && a {"),
                ("return nums", "return nums["),
                ("x", "y // copy(a[1:], b)")):
            with self.subTest(new=new):
                self.assertNotIn("signals", go_evidence(old, new))

    def test_same_receiver_assignment(self):
        self.assertTrue(go_evidence("p.Mul(p, q)", "p = p.Mul(p, q)")["signals"])
        self.assertFalse(go_evidence("p.Mul(p, q)", "p = new(Int).Mul(p, q)"))
