"""Cross-package regression checks use the real incremental index and never import the fixture."""
from pathlib import Path
import tempfile
import unittest

import test_coding as fx
import test_engineering as steps
from miao.engineering import inspect_batch
from miao.isolation import git
from miao.test_profiles import PROFILES
from miao.project_index import ProjectIndex


class RepairFlow(unittest.IsolatedAsyncioTestCase):
    post, get = fx.CodingTests.post, fx.CodingTests.get
    vote, events = fx.CodingTests.vote, fx.CodingTests.events

    async def asyncSetUp(self):
        await fx.CodingTests.asyncSetUp(self)
        git(self.root, "init", "-q", "--template=")

    async def migration(self, profile, files, first, second):
        for name, source in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(source.encode())
        self.model.side_effect = [
            steps.say("EDIT update price"), steps.read(first[0]), fx.edits(steps.patch(*first)),
            steps.read(second[0]), fx.edits(steps.patch(*second)), steps.say("checked"), steps.say("PASS")]
        run = await self.post("sessions/demo/messages", {
            "message_id": profile, "mode": "isolated", "text": "Evolve the pricing API and migrate callers",
            "test_profile": profile, "engineering": True})
        repair = await self.vote(run, True)
        issue, = repair["engineering"]["findings"]
        self.assertEqual((issue["source"], issue["path"]), ("interface", second[0]))
        self.assertEqual(repair["engineering"]["state"], "repair")
        self.assertFalse(await self.events(run, "test_started"))
        gate = await self.vote(repair, True)
        self.assertEqual(gate["pending"]["body"]["name"], "bg_start")
        self.assertFalse(gate["engineering"]["findings"])
        branch = Path(gate["isolation"]["workspace"])
        expected = files.copy()
        for name, old, new in (first, second):
            expected[name] = files[name].replace(old, new)
        self.assertEqual({p: (branch / p).read_bytes().decode() for p in files}, expected)
        result = await self.vote(gate, True)
        self.assertEqual(result["engineering"]["state"], "passed", result["engineering"])
        self.assertEqual(result["engineering"]["repairs"], 1)
        self.assertTrue(result["engineering"]["full_passed"])
        self.assertEqual(result["review"]["verdict"], "pass")
        self.assertEqual({p: (self.root / p).read_bytes().decode() for p in files}, files)

    async def test_python_package_class_method(self):
        await self.migration("python_unittest", {
            "price/core.py": "class Rate:\n    @classmethod\n    def total(cls, *, value): return value\n",
            "price/__init__.py": "from .core import Rate as Bill\n",
            "shop.py": "from price import Bill\ndef total(x): return Bill.total(value=x)\n",
            "test_shop.py": ("import unittest\nfrom shop import total\nclass Shop(unittest.TestCase):\n"
                             "    def test_total(self): self.assertEqual(total(8), 8)\n")},
            ("price/core.py", "value): return value", "amount): return amount"), ("shop.py", "value=x", "amount=x"))

    @unittest.skipUnless(PROFILES["go"]["available"], "local Go toolchain required")
    async def test_go_package_function(self):
        await self.migration("go", {
            "go.mod": "module local/shop\ngo 1.22\n",
            "price/api.go": "package price\nfunc Quote(x int) int { return x }\n",
            "shop.go": 'package shop\nimport p "local/shop/price"\nfunc Total() int { return p.Quote(9) }\n',
            "shop_test.go": ('package shop\nimport "testing"\nfunc TestTotal(t *testing.T) {'
                             'if Total() != 9 { t.Fatal("wrong price") } }\n')},
            ("price/api.go", "x int) int { return x", "x, y int) int { return x-y"),
            ("shop.go", "p.Quote(9)", "p.Quote(9, 0)"))

    @unittest.skipUnless(PROFILES["tsc"]["available"], "local TypeScript compiler required")
    async def test_typescript_named_arrow(self):
        await self.migration("tsc", {
            "tsconfig.json": '{"compilerOptions":{"strict":true}}',
            "price.ts": "export const quote = (x:number) => x;\n",
            "shop.ts": "import {quote as price} from './price';\nexport const total = price(9);\n"},
            ("price.ts", "x:number) => x", "x:number,y:number) => x-y"), ("shop.ts", "price(9)", "price(9,0)"))


class InterfaceChecks(unittest.TestCase):
    def change(self, path, before, after, others, repaired=None):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for state, code in (("base", before), ("work", after)):
            for name, text in (others | {path: code}).items():
                file = folder / state / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(text.encode())
        base, work = ProjectIndex(folder / "base"), ProjectIndex(folder / "work")
        profile = {".py": "python_unittest", ".go": "go", ".ts": "tsc"}[Path(path).suffix]
        result, _ = inspect_batch(base, work, {path}, profile)
        if repaired:
            for name, text in repaired.items():
                (folder / "work" / name).write_bytes(text.encode())
            clean, _ = inspect_batch(base, work, {path, *repaired}, profile)
            self.assertEqual(clean["findings"], [])
        return result

    def locations(self, report):
        for issue in report["findings"]:
            self.assertEqual(issue["source"], "interface")
        return [(x["path"], x["line"]) for x in report["findings"]]

    def test_package_class_aliases_and_constructor(self):
        old = "class Cart:\n    def quote(self, *, fee=1): pass\n"
        caller = ("from api import Invoice as Bill\n"
                  "def pay():\n    bill = Bill()\n    return bill.quote(fee=5)\n"
                  "def preview(): return Bill().quote(fee=3)\n")
        report = self.change("billing/core.py", old, old.replace("fee", "tax"), {
            "billing/__init__.py": "from .core import Cart as Sale",
            "api/__init__.py": "from billing import Sale as Invoice",
            "app.py": caller}, {"app.py": caller.replace("fee", "tax")})
        self.assertEqual(report["interfaces"][0]["symbol"], "Cart.quote")
        self.assertIn("app.py", report["callers"])
        self.assertEqual(self.locations(report), [("app.py", 4), ("app.py", 5)])

    def test_reexported_function_and_dotted_module(self):
        report = self.change("pkg/money.py", "def total(x): pass", "def total(x,y): pass", {
            "pkg/__init__.py": "from .money import total as cost",
            "buyer.py": "import pkg\nx = pkg.cost(3)",
            "preview.py": "from pkg import cost\nx = cost(3)",
            "other.py": "def cost(x): pass\ncost(5)"})
        self.assertEqual(self.locations(report), [("buyer.py", 2), ("preview.py", 2)])

    def test_methods_class_static_and_unbound(self):
        code = ("class Cost:\n"
                "    @classmethod\n    def quote(cls, x): pass\n"
                "    @staticmethod\n    def rate(x): pass\n"
                "    def tax(self, x): pass\n"
                "    def use(self): return self.tax(1)\n")
        report = self.change("cost.py", code, code.replace("x):", "x, y):"), {
            "caller.py": "from cost import Cost as C\nC.quote(2)\nC.rate(2)\nC.tax(C(), 2)\n"
                         "def typed(arg: C): return arg.tax(3)\nC.quote(2, 1)\nC.rate(2, 1)\nC().tax(2, 1)"})
        self.assertEqual(self.locations(report), [("caller.py", 2), ("caller.py", 3), ("caller.py", 4),
                                                  ("caller.py", 5), ("cost.py", 7)])

    def test_constructor_keyword(self):
        report = self.change("tax.py", "class Tax:\n    def __init__(self, *, rate): pass",
                             "class Tax:\n    def __init__(self, *, percent): pass",
                             {"app.py": "from tax import Tax\nTax(rate=15)"})
        self.assertEqual(self.locations(report), [("app.py", 2)])

    def test_cyclic_aliases_custom_descriptors_and_overrides(self):
        old = "class Service:\n    @other\n    def log(self, x): pass\n    def add(self, x): pass"
        report = self.change("lib/core.py", old, old.replace("x):", "x, y):"), {
            "lib/__init__.py": "from .core import Service\nfrom .bridge import helper",
            "lib/bridge.py": "from lib import Service\ndef helper(): pass",
            "app.py": "from lib import Service\nService().log(1)\nService().add(*args)\n"
                      "def pay(Service): return Service().add(5)\n"
                      "def run():\n    s = Service()\n    s = replacement()\n    s.add(5)"})
        self.assertEqual(report["findings"], [])

    def test_go_package_aliases_and_grouped_parameters(self):
        before = "package bill\nfunc Quote(a,b int) int {return a-b}"
        uses = 'package app\nimport b "local/demo/bill"\nfunc Show() int {return b.Quote(3, 2)}'
        local = "package bill\nfunc Show() int {return Quote(3, 2)}"
        report = self.change("bill/rates.go", before, before.replace("a,b", "a,b,c"), {
            "go.mod": "module local/demo\ngo 1.22\n", "app/use.go": uses, "bill/view.go": local,
            "bill/other_test.go": local.replace("package bill", "package bill_test"),
            "app/external.go": uses.replace("local/demo", "other/module")},
            {"app/use.go": uses.replace("3, 2", "3, 2, 1"), "bill/view.go": local.replace("3, 2", "3, 2, 1")})
        self.assertEqual(self.locations(report), [("app/use.go", 3), ("bill/view.go", 2)])
        self.assertIn("bill/view.go", report["callers"])
        self.assertEqual(report["compiled"], [])
        self.assertEqual(report["interfaces"][0]["symbol"], "Quote")

    def test_go_root_module_and_unnamed_parameters(self):
        report = self.change("lib.go", "package lib\nfunc Foo(int) {}", "package lib\nfunc Foo(int,int) {}", {
            "go.mod": "module local/lib\n", "cmd/main.go": 'package main\nimport "local/lib"\nfunc main(){ lib.Foo(2) }'})
        self.assertEqual(self.locations(report), [("cmd/main.go", 3)])

    def test_go_variadic_optional_shadow_and_multi_return(self):
        report = self.change("lib.go", "package lib\nfunc Foo(nums ...int) {}",
                             "package lib\nfunc Foo(head int, nums ...int) {}", {
            "use.go": "package lib\nfunc Run() { Foo(); Foo(1,2); Foo(xs...); Foo(multi()) }",
            "other.go": "package lib\nfunc Use(Foo func()) { Foo() }"})
        self.assertEqual(self.locations(report), [("use.go", 2)])

    def test_typescript_default_named_arrow_namespace_and_tsx(self):
        code = ("export function fee(a:number) {return a}\n"
                "export const add = (a:number) => a\n"
                "export default function price(a:number) {return a}")
        use = ("import get, {fee as cost, add} from './rates.js';\n"
               "import * as rates from './rates';\ncost(1);\nrates.fee(1);\nget(1);\nadd(1);\n")
        report = self.change("src/rates.ts", code, code.replace("a:number", "a:number, b:number"),
                             {"src/form.tsx": use}, {"src/form.tsx": use.replace("(1)", "(1,2)")})
        self.assertEqual(self.locations(report), [("src/form.tsx", n) for n in range(3, 7)])

    def test_typescript_rest_optional_spread_and_this(self):
        code = "export function run(this: any, x=1, y?: number, ...z:number[]) {}"
        use = "import {run} from './lib'\nrun()\nrun(2)\nrun(2,3,4)\nrun(...params)"
        report = self.change("lib.ts", code, code.replace("x=1", "x:number"), {"app.ts": use})
        self.assertEqual(self.locations(report), [("app.ts", 2)])

    def test_names_shadowed_in_other_functions_do_not_hide_a_real_caller(self):
        go = self.change("lib.go", "package lib\nfunc Foo(x int) {}", "package lib\nfunc Foo(x,y int) {}", {
            "use.go": "package lib\nfunc Use(Foo func(int)) { Foo(1) }\nfunc Show() { Foo(2) }"})
        self.assertEqual(self.locations(go), [("use.go", 3)])
        ts = self.change("lib.ts", "export function add(x:number) {}", "export function add(x:number,y:number) {}", {
            "app.ts": "import {add} from './lib';\nfunction f(add: any) { add('s') }\nadd(2);"})
        self.assertEqual(self.locations(ts), [("app.ts", 3)])

    def test_typescript_no_overload_shadow_and_stale_calls(self):
        code = ("export function read(x:string):string;\nexport function read(x:any) {return x}\n"
                "export function send(x:string) { return x }")
        report = self.change("lib.ts", code, code.replace(") {", ", y:number) {"), {
            "app.ts": "import {read, send} from './lib'; read('s'); send();",
            "nested.ts": "import {send} from './lib'; function f(send: any) { send('s') }"})
        self.assertFalse(report["findings"])
