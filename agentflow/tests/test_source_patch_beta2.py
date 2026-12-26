"""Offline regression cases for statically bound calls and control-flow boundaries."""
import json
import unittest

from miao import source_patch as patch, source_dependencies as deps


class Sizing(unittest.TestCase):
    def test_punctuation_does_not_hide_a_nearby_length_check(self):
        files = {"syntax.py": "def marker(text):\n    if text[0] != '!':\n        return False\n    return len(text) > 4\n"}
        task = "感叹号标记的最短长度为四"
        views = patch.windows(patch.symbols(files), [0], files, task)
        legacy, focus = patch.draft_request(task, views, policy=1)
        self.assertIsNotNone(focus)
        messages, focus = patch.draft_request(task, views)
        self.assertIsNone(focus)
        self.assertIn("len(text)", messages[1]["content"])
        self.assertIn("数量", messages[0]["content"])


class Dependencies(unittest.TestCase):
    def linked(self, files, name):
        sites = patch.symbols(files)
        chosen = [next(i for i, site in enumerate(sites) if site.name == name)]
        rows = deps.neighbors(deps.graph(files, sites), sites, chosen)
        self.views = patch.windows(sites, chosen, files)
        return [(row["kind"], row["path"], row["name"], row["call_line"]) for row in rows]

    def test_relative_imports_aliases_and_call_direction(self):
        files = {
            "src/pkg/api.py": "from .core import convert as parse\ndef handle(v):\n    return parse(v)\n",
            "src/pkg/core.py": "from . import leaf as mod\ndef convert(v):\n    return mod.clean(v)\n",
            "src/pkg/leaf.py": "def clean(v):\n    return v.strip()\n",
            "src/other/leaf.py": "def clean(v):\n    return 42\n",
        }
        self.assertEqual(self.linked(files, "convert"), [
            ("callee", "src/pkg/leaf.py", "clean", 3), ("caller", "src/pkg/api.py", "handle", 3)])
        self.assertNotIn("return 42", self.views[1])
        messages, focus = patch.draft_request("fix convert", self.views)
        self.assertIsNotNone(focus)
        self.assertIn("return parse(v)", messages[-1]["content"])
        _, expanded = patch.draft_request("fix convert", self.views, numbered=True)
        self.assertIsNone(expanded)

    def test_constructors_self_aliases_and_parameter_shadowing(self):
        files = {
            "lib.py": ("class A:\n    def read(self): return 1\n    def emit(self): return self.read()\n"
                       "class B:\n    def read(self): return 2\n"),
            "api.py": ("import lib as l\nfrom lib import A as Named\n"
                       "def serve(): return Named().emit() + l.B().read()\n"
                       "def shadow(Named): return Named().emit()\n"
                       "def dynamic(obj): return obj.emit()\n"),
        }
        self.assertEqual(self.linked(files, "A.emit"),
                         [("callee", "lib.py", "A.read", 3), ("caller", "api.py", "serve", 3)])
        self.assertEqual(self.linked(files, "serve"), [
            ("callee", "lib.py", "A.emit", 3), ("callee", "lib.py", "B.read", 3)])

    def test_fanout_is_bounded_and_does_not_follow_nested_functions(self):
        files = {"x.py": ("def execute():\n    def unused(): return other()\n"
                          "    return " + " + ".join(f"fn{i}()" for i in range(8)) + "\n"
                          "def other(): return 0\n" +
                          "".join(f"def fn{i}(): return {i}\n" for i in range(8)) +
                          "def caller(): return execute()\n")}
        seen = self.linked(files, "execute")
        self.assertEqual(len(seen), 4)
        self.assertIn("caller", {x[0] for x in seen})
        self.assertNotIn("other", {x[2] for x in seen})

    def test_no_partial_oversized_dependency(self):
        files = {"x.py": "def main(): return big()\ndef big():\n" + "    pass\n" * 100}
        self.assertEqual(self.linked(files, "main"), [])
        self.assertNotIn("    pass", self.views[1])


class ControlFlow(unittest.TestCase):
    def test_disallow_detaching_elif_or_capturing_untouched_statements(self):
        source = "def f(n):\n    if n:\n        return 1\n    elif n == 0:\n        return 0\n"
        with self.assertRaisesRegex(ValueError, "suite"):
            patch.assemble({"a.py": source}, [("a.py", 4, 4, "if n == 0:")])
        with self.assertRaisesRegex(ValueError, "suite"):
            patch.assemble({"a.py": source.partition("    elif")[0]}, [("a.py", 2, 2, "while n:")])

    def test_nested_try_match_and_finally_allow_independent_blocks(self):
        source = ("def f(n):\n    try:\n        match n:\n            case 1:\n                return 1\n"
                  "            case _:\n                return 2\n    finally:\n        reset()\n")
        files = {"x.py": source}
        addresses, _ = patch.windows(patch.symbols(files), [0], files)
        draft = json.dumps({"edits": [{"first": 5, "last": 5, "code": "value = 4\nreturn value"},
                                      {"first": 7, "last": 7, "code": "return 6"}]})
        edit, = patch.assemble(files, patch.resolve(draft, files, addresses, None))
        after = source.replace(edit["old"], edit["new"])
        self.assertIn("                value = 4\n                return value", after)
        self.assertIn("                return 6\n    finally:\n        reset()", after)
