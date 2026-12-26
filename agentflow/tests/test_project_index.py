import concurrent.futures
from pathlib import Path
import tempfile
import unittest

from miao.project_index import ProjectIndex


class ProjectIndexTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = base / "项目"
        self.root.mkdir()
        self.idx = ProjectIndex(self.root)

    def write(self, path, text):
        f = self.root / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
        return f

    def test_annotated_builtin_hints_are_scoped_and_never_execute_code(self):
        self.write("names.py", "raise RuntimeError('do not import')\n"
                   "def left(s: str): return s.find('a'), s.rfind('a')\n"
                   "def pop(xs: list): return xs.pop()\n"
                   "def unknown(s): return s.lower()\n"
                   "def changed(s: str):\n    s = unknown(s)\n    return s.upper()\n")
        self.idx.refresh()
        hints = self.idx.files["names.py"].builtin_methods
        self.assertEqual(set(hints), {"str.find", "str.rfind", "list.pop"})
        self.assertIn("highest", hints["str.rfind"])
        self.assertIn("lowest", hints["str.find"])

    def test_unresolved_method_query_shows_call_and_surrounding_code(self):
        src = "fn run(text: &str) {\n" + "    // header\n" * 18
        path = self.write("long.rs", src + '    let cached = text.len();\n    text.trim_end();\n}\n')
        self.write("target/ignore.rs", "fn other(){ text.trim_end(); }\n")
        found, = self.idx.context("检查 trim_end 调用")["items"]
        self.assertEqual((found["line"], found["match_line"]), (1, 21))
        self.assertIn("let cached", found["snippet"])
        self.assertIn("trim_end", found["snippet"])
        path.write_text("fn run() {}\n", encoding="utf-8")
        self.assertEqual(self.idx.context("trim_end")["items"], [])

    def test_reviewer_sees_caller_and_result_conversion(self):
        self.write("raw.py", "def denied(value): return value < 1\n")
        self.write("api.py", "from raw import denied\ndef invert(flag): return not flag\n"
                  "def accepted(value): return invert(denied(value))\n")
        self.write("test_api.py", "from api import accepted\ndef test_positive(): assert accepted(2)\n")
        tests, wrappers = self.idx.related_tests(["raw.py"], with_callers=True)
        self.assertEqual([t["name"] for t in tests], ["test_positive"])
        self.assertEqual([t["name"] for t in wrappers], ["accepted", "invert"])
        self.assertEqual(self.idx.related_tests(["raw.py"]), tests)

    def test_indexed_source_navigation(self):
        self.write("src/work.py", "def incomplete(\n")
        self.write("src/lines.py", "\n".join("x = " + str(i) for i in range(1, 201)))
        self.write(".gitignore", "ignored.py\n")
        self.write("ignored.py", "secret = 0")
        tree = self.idx.browse("tree")
        self.assertEqual([f["path"] for f in tree["files"]], ["src/lines.py", "src/work.py"])
        snippet = self.idx.browse("file", "src/lines.py", 75)
        self.assertEqual((snippet["start_line"], snippet["lines"][20]), (55, "x = 75"))
        for path in ("ignored.py", "../src/lines.py"):
            with self.assertRaises(KeyError):
                self.idx.browse("file", path)
        with self.assertRaises(ValueError):
            self.idx.browse("file", "src/lines.py", 201)

    def test_python_alias_qualification_and_context(self):
        self.write("src/shop/pricing.py", "def price(x):\n    return x+1\n")
        self.write("src/archive/pricing.py", "def price(x):\n    return x-1\n")
        self.write("src/shop/api.py", "from .pricing import price as amount\n"
                   "class Shop:\n    def total(self):\n        return amount(2)\n"
                   "    def quote(self):\n        return self.total()\n"
                   "class Archive:\n    def total(self):\n        pass\n"
                   "def unrelated(amount): return amount(4)\n")
        self.write("test_api.py", "import shop.pricing as p\nassert p.price(1) == 2\n"
                   "# price(2)\nmarker='price(2)'\n")
        self.assertTrue(self.idx.lookup("price")["ambiguous"])
        self.assertFalse(self.idx.lookup("rice")["definitions"])
        result = self.idx.lookup("price", "src/shop/pricing.py")
        self.assertFalse(result["ambiguous"])
        self.assertEqual(result["imported_by"], ["src/shop/api.py", "test_api.py"])
        self.assertEqual([r["line"] for r in result["references"] if r["kind"] == "call"], [4, 2])
        self.assertEqual(len(result["callers"]), 1)
        self.assertEqual(result["callers"][0]["qualified"], "Shop.total")
        hit = self.idx.lookup("Shop.total")
        self.assertEqual(hit["definitions"][0]["end_line"], 4)
        self.assertEqual(hit["callees"][0]["path"], "src/shop/pricing.py")
        self.assertEqual(hit["callers"][0]["qualified"], "Shop.quote")
        self.assertEqual(hit["imports"], ["src/shop/pricing.py"])
        self.assertTrue(self.idx.lookup("total", limit=1)["truncated"])
        context = self.idx.context("核对 src/shop/pricing.py 的 price 和 Shop.total", limit=2)
        self.assertEqual({s["path"] for s in context["items"]}, {"src/shop/api.py", "src/shop/pricing.py"})
        self.assertTrue(context["truncated"])
        self.assertIn("return amount(2)", context["items"][0]["snippet"])

    def test_incremental_relink_delete_and_ignores(self):
        self.write("run.py", "from util import calculate\ndef run(): return calculate()\n")
        util = self.write("util.py", "def calculate(): pass\n")
        self.write("build/cache.py", "hidden=1")
        self.write("node_modules/pkg/index.js", "class Hidden {}")
        self.write(".private/secret.py", "hidden=2")
        self.write(".gitignore", "*.gen.py\nprotected/\n")
        self.write("pkg/.gitignore", "!keep.gen.py\n")
        self.write("pkg/keep.gen.py", "def visible(): pass")
        self.write("pkg/skip.gen.py", "hidden=3")
        self.write("protected/t.py", "hidden=4")
        self.write("broken.py", "def fail(")
        self.assertEqual(self.idx.refresh()["changed"], 3)
        self.assertEqual(self.idx.refresh()["changed"], 0)
        self.assertEqual(self.idx.lookup("run")["callees"][0]["name"], "calculate")
        self.assertFalse(self.idx.lookup("hidden")["definitions"])
        self.assertEqual(self.idx.lookup("visible")["definitions"][0]["path"], "pkg/keep.gen.py")
        self.write("util.py", "def another(): return 3")
        hit = self.idx.lookup("run")
        self.assertEqual(hit["stats"]["changed"], 1)
        self.assertFalse(hit["callees"])
        util.unlink()
        self.assertEqual(self.idx.refresh()["removed"], 1)
        self.assertFalse(self.idx.lookup("", "run.py")["imports"])
        self.write(".gitignore", "run.py\n")
        self.assertFalse(self.idx.lookup("run")["definitions"])

    def test_shared_snapshot_and_incremental_links(self):
        self.write("api.py", "from lib import price\ndef total(): return price(1)\n")
        self.write("lib.py", "def price(n): return n + 1\n")
        self.write("ui.ts", "const x = 1")
        self.write("test.js", "const y = 2")
        self.write("broken.py", "def invalid(")
        first = self.idx.documents(["api.py"])["py"]
        self.assertEqual(set(first), {"api.py", "lib.py", "broken.py"})
        self.assertNotIn("broken.py", self.idx.files)
        refs = self.idx.refs
        self.write("lib.py", "def price(n): return n + 25\n")
        current = self.idx.documents(["api.py", "ui.ts"])
        self.assertEqual(set(current["js"]), {"test.js", "ui.ts"})
        self.assertIs(first["api.py"], current["py"]["api.py"])
        self.assertIsNot(first["lib.py"], current["py"]["lib.py"])
        self.assertIs(self.idx.refs, refs)
        self.assertIn("+ 25", self.idx.lookup("price")["definitions"][0]["snippet"])
        self.write("api.py", "from lib import price\ndef total(): return 0\n")
        self.assertFalse(self.idx.lookup("price")["callers"])

    def test_language_imports_calls_and_no_comment_matches(self):
        for ext, library, use in [
            ("ts", "export const price = (n:number) => n+1",
             "import {price as cost} from './pricing.js'\nexport function total(){ return cost(2) }"),
            ("js", "export default function price(x){return x+1}",
             "import cost from './pricing'\nexport function total(){ return cost(2) }"),
            ("js", "function price(x){return x+1}\nmodule.exports={price}",
             "const {price:cost} = require('./pricing')\nconst total = () => cost(2)"),
            ("go", "package pricing\nfunc Price(n int)int{return n+1}",
             'package app\nimport p "example.org/shop/pricing"\nfunc total()int{return p.Price(2)}'),
            ("rs", "pub fn price(n:u8)->u8 { n+1 }",
             "use crate::pricing::{price as cost};\nfn total()->u8 { cost(2) }"),
        ]:
            with self.subTest(ext=ext), tempfile.TemporaryDirectory() as temp:
                base = Path(temp)
                lib = "pricing/cost.go" if ext == "go" else "pricing." + ext
                (base / lib).parent.mkdir(exist_ok=True)
                (base / lib).write_text(library, encoding="utf-8")
                entry = "api." + ext
                (base / entry).write_text(use + "\n// price(2)", encoding="utf-8")
                idx = ProjectIndex(base)
                symbol = "Price" if ext == "go" else "price"
                target = idx.lookup(symbol)
                self.assertEqual(target["imported_by"], [entry])
                self.assertEqual([s["name"] for s in target["callers"]], ["total"])
                self.assertEqual([s["path"] for s in idx.lookup("total")["callees"]], [lib])
                self.assertEqual(len([r for r in target["references"] if r["kind"] == "call"]), 1)

    def test_concurrent_queries_and_separate_worktrees(self):
        self.write("pay.py", "def payment(): return 40")
        with concurrent.futures.ThreadPoolExecutor(6) as pool:
            rows = list(pool.map(lambda _: self.idx.lookup("payment"), range(16)))
        self.assertEqual(sum(r["stats"]["changed"] for r in rows), 1)
        self.assertTrue(all(len(r["definitions"]) == 1 for r in rows))
        other = self.root.parent / "checkout"
        other.mkdir()
        (other / "pay.py").write_text("def payment(): return 20", encoding="utf-8")
        self.assertIn("return 20", ProjectIndex(other).context("payment")["items"][0]["snippet"])
        self.assertIn("return 40", self.idx.context("payment")["items"][0]["snippet"])

    def test_hard_links_are_not_indexed(self):
        source = self.root.parent / "secret.py"
        source.write_text("def secret(): pass", encoding="utf-8")
        try:
            (self.root / "linked.py").hardlink_to(source)
        except OSError as exc:
            self.skipTest(str(exc))
        self.assertFalse(self.idx.lookup("secret")["definitions"])

    def test_private_ignored_nested_repo_and_chinese(self):
        for name in ("credentials.py", "secrets.local.ts", "local_credentials.py", "Private-Key.rs",
                     "private/settings.py", "Tokens/config.py", "service-account-alpha.js",
                     "嵌套/入口.py", "工作树/工具.py", "中文/忽略.py", "隐藏.py", "局部.py"):
            self.write(name, "def 不可见(): return 'sensitive'")
        self.write("嵌套/.git/HEAD", "ref: refs/heads/main")
        self.write("工作树/.git", "gitdir: /outside")
        self.write("中文/.gitignore", "忽略.py\n")
        self.write(".git/info/exclude", "隐藏.py\n")
        self.write(".ignore", "局部.py\n")
        self.write("中文/计价.py", "def 总价(数量): return 数量 * 3\n")
        self.assertEqual(self.idx.refresh()["files"], 1)
        self.assertFalse(self.idx.lookup("不可见")["definitions"])
        self.assertFalse(self.idx.context("检查 credentials.py 和 不可见")["items"])
        self.assertEqual(self.idx.context("请检查总价的计算")["items"][0]["path"], "中文/计价.py")
        self.assertIn("数量", self.idx.lookup("总价", "中文/计价.py")["definitions"][0]["snippet"])

    def test_impact_shortest_alias_cycle_and_three_hops(self):
        self.write("core.py", "def price(): return repeat()\ndef repeat(): return price()\n")
        self.write("line.py", "from core import price as unit\ndef line(): return unit()\n")
        self.write("cart.py", "from line import line\nfrom core import price\n"
                   "def total(): return line()\ndef fast(): return line() + price()\n")
        self.write("tests/test_cart.py", "from cart import total\nclass Check:\n    def test_total(self):\n"
                   "        assert total() > 0\n    def test_indirect(self): return self.test_total()\n")
        impact = {item["name"]: item for item in self.idx.lookup("price")["impact"]}
        self.assertEqual(set(impact), {"repeat", "line", "total", "fast", "test_total"})
        self.assertEqual(impact["fast"]["depth"], 1)
        test = impact["test_total"]
        self.assertTrue(test["is_test"])
        self.assertEqual((test["depth"], test["line"], test["call_line"]), (3, 3, 4))
        self.assertEqual([s["qualified"] for s in test["chain"]], ["price", "line", "total", "Check.test_total"])
        self.assertEqual(len(self.idx.lookup("price", limit=1)["impact"]), 1)
        self.assertIn("assert total() > 0", self.idx.related_tests({"core.py"})[0]["snippet"])

    def test_review_resolves_test_references_to_values(self):
        self.write("north.py", "NORTH = 45\n")
        self.write("test_stage.py", "from north import NORTH\nclass Stages:\n"
                   "    def test_valid_stage(self): assert NORTH == 45\n")
        test, = self.idx.related_tests({"north.py"})
        self.assertIn("assert NORTH == 45", test["snippet"])

    def test_review_traverses_wrappers_and_literal_importlib_only(self):
        self.write("lib/calc.py", "def size(): return 3")
        self.write("api.py", "from lib.calc import size\ndef a(): return size()\n"
                   "def b(): return a()\ndef c(): return b()")
        self.write("test_wrap.py", "from api import c\ndef test_deep(): assert c() == 3")
        self.write("test_module.py", "from importlib import import_module as load\nimport importlib as lib\n"
                   "def test_direct(): assert load('lib.calc').size() == 3\n"
                   "def test_alias(): assert lib.import_module('lib.calc').size() == 3\n"
                   "def test_other(load): assert load('lib.calc').size() == 3\n"
                   "def test_runtime(name): assert load(name).size() == 3")
        tests = self.idx.related_tests({"lib/calc.py"})
        self.assertEqual({s["name"] for s in tests}, {"test_direct", "test_deep", "test_alias"})
        self.assertNotIn("test_deep", [s["name"] for s in self.idx.lookup("size")["impact"]])

    def test_monorepo_module_alias_and_sibling_import(self):
        self.write("lib/src/app/cost.py", "def price(): return 3\n")
        self.write("lib/tests/fixtures.py", "from app.cost import price as rate\ndef amount(): return rate()\n")
        self.write("lib/tests/test_cost.py", "import fixtures as base\ndef test_price(): assert base.amount() == 3")
        report = self.idx.lookup("price")
        self.assertEqual([r["name"] for r in report["impact"]], ["amount", "test_price"])
        self.assertTrue(report["impact"][-1]["is_test"])
