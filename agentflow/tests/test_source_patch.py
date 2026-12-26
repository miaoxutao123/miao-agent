"""Model-free checks of the same assembler used in the daemon and history suite."""
import json
import unittest

from miao import source_patch as patch


class SourcePatch(unittest.TestCase):
    def prepare(self, text, task):
        self.files = {"a.py": text}
        self.view = patch.windows(patch.symbols(self.files), [0], self.files, task)
        _, self.focus = patch.draft_request(task, self.view)
        return self.focus[0] if self.focus else None

    def apply(self, **answer):
        blocks = patch.resolve(json.dumps(answer), self.files, self.view[0], self.focus)
        edit, = patch.assemble(self.files, blocks)
        return self.files["a.py"].replace(edit["old"], edit["new"])

    def test_qualified_methods_disambiguate_by_original_neighbors(self):
        method = "    def get(self):\n        return 0\n"
        before = "class A:\n" + method + "class B:\n" + method
        self.assertIsNone(self.prepare(before, "修复第二个类"))
        self.assertEqual(self.apply(edits=[dict(first=4, last=4, code="return 7")]), before[:-2] + "7\n")
        with self.assertRaises(ValueError):
            self.apply(edits=[dict(first=2, last=3, code="pass")])

    def test_disjoint_ranges_keep_crlf_and_final_newline_state(self):
        source = "def run():\r\n    n = 1\r\n    # keep\r\n    return n"
        self.prepare(source, "两处")
        new = self.apply(edits=[dict(first=4, last=4, code="return n+1"),
                                dict(first=2, last=2, code="    n = 4\r\n    n += 2\r\n")])
        self.assertEqual(new, source.replace("1", "4\r\n    n += 2") + "+1")

    def test_malformed_ranges_and_broken_syntax(self):
        self.prepare("def run():\n    return 1\n", "fix")
        valid = dict(first=2, last=2, code="return 5")
        for edits in ([], [valid, valid], [valid | {"first": True}], [valid | {"code": "return ("}],
                      [valid | {"path": "secret"}], [valid | {"last": 999}], [None]):
            with self.subTest(edits=edits), self.assertRaises(ValueError):
                self.apply(edits=edits)

    def test_string_change_escapes_user_text_without_losing_comment(self):
        source = "def f(c, out):\n    if c == '^':\n        out += 'old'  # here\n"
        self.assertEqual(self.prepare(source, "修改脱字符的处理"), "literal")
        value = "abc'\n"
        self.assertEqual(self.apply(value=value), source.replace("'old'", repr(value)))

    def test_multiline_literal_does_not_crash_localization(self):
        source = "def f(c, out):\n    if c == '^':\n        out += \"\"\"a\n        b\"\"\"\n"
        self.assertNotEqual(self.prepare(source, "修改脱字符的处理"), "literal")

    def test_branch_pair_requires_two_expressions(self):
        source = "def f(x):\n    if x == 'ready':\n        return 1\n    elif x == 'done':\n        return 0\n"
        self.assertEqual(self.prepare(source, "在 ready 和 done 之后分别检查大小写"), "append_branches")
        answer = dict(conditions=["x.lower() == 'ready'", "x.lower() == 'done'"],
                      exception="ValueError", message="unexpected case")
        new = self.apply(**answer)
        self.assertEqual(new.count("raise ValueError"), 2)
        self.assertLess(new.index("raise"), new.index("return 0"))
        with self.assertRaises(ValueError):
            self.apply(**(answer | {"conditions": ["True"]}))

    def test_loop_and_named_function(self):
        source = "def remove(items):\n    while items:\n        items.pop()\n"
        self.assertEqual(self.prepare(source, "修改循环条件"), "condition")
        self.assertEqual(self.apply(condition="len(items)>1"), source.replace("while items", "while len(items) > 1"))
        with self.assertRaises(ValueError):
            self.apply(condition="x: pass")
        self.assertEqual(self.prepare(source, "修正 remove 的行为"), "block")
        self.assertEqual(self.apply(code="def remove(items):\n    items.clear()"),
                         "def remove(items):\n    items.clear()\n")

    def test_physical_lines_and_compile_only_validation(self):
        self.prepare("# chapter\f\ndef f():\n    return 3\n", "change")
        self.assertIn("2|    return 3", self.view[1])
        with self.assertRaisesRegex(ValueError, "outside loop"):
            self.apply(edits=[dict(first=2, last=2, code="break")])

    def test_keep_loop_comment_and_support_full_header(self):
        source = "def walk(items):\n    while items:  # keep\n        items.pop()\n"
        self.prepare(source, "修复循环条件")
        self.assertEqual(self.apply(condition="while len(items) > 1:"),
                         source.replace("while items", "while len(items) > 1"))

    def test_named_functions_share_the_numbered_draft(self):
        files = {"a.py": "def alpha(x):\n    return x\n",
                 "b.py": "def beta(x):\n" + "    x += 1\n" * 15 + "    return x\n"}
        views = patch.windows(patch.symbols(files), [0, 1], files)
        messages, focus = patch.draft_request("请同时修复 alpha 和 beta", views)
        self.assertIsNone(focus)
        for name in files:
            self.assertIn(name, messages[-1]["content"])

    def test_index_excludes_non_sources(self):
        files = {"broken.py": "def fail(:", "x.md": "def example(): pass", "ok.py": "async def run(): pass"}
        self.assertEqual([s.path for s in patch.symbols(files)], ["ok.py"])
        self.assertFalse(patch.implementation("tests/helper.py"))
