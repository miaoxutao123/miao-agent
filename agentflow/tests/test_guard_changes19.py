import unittest
from miao.guard_changes import comparisons


class Boundaries(unittest.TestCase):
    def test_numeric_equivalence(self):
        row, = comparisons("src.py", ["if n < 5:"], ["if 4 >= n:"])
        self.assertTrue(row["equivalent"])
        self.assertNotIn("difference", row)

    def test_dynamic_operands(self):
        row, = comparisons("src.go", ["clear := v.Len() >= capacity"], ["clear := v.Len() > capacity"])
        self.assertEqual(row["operands"], {"x":"capacity","y":"v.Len()"})
        self.assertEqual(row["difference"], dict(inputs={"x":0, "y":0}, before=True, after=False))
        self.assertTrue(next(comparisons("s.rs",["if i >= limit {"],["if limit <= i {"]))["equivalent"])

    def test_disallow_unsafe_or_ambiguous_comparisons(self):
        for text in ["if n*2 > 6:", "if index > 4:", "if 1 < n < 5:", "if 1 < 5:", "if n > 7.0:"]:
            self.assertFalse(list(comparisons("f.py",["if n > 2:"],[text])))
