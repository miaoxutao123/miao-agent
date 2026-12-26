"""Project-level checks over real isolated files, Rust edits, tests and scripted model turns."""
import json
from pathlib import Path
import tempfile
import unittest

import test_coding as fx
from test_isolated_flow import say
from miao.engineering import inspect_batch
from miao.isolation import git
from miao.project_index import ProjectIndex


def read(*paths):
    return fx.reply(*[("read_file", {"path": p}) for p in paths])


def patch(path, old, new):
    return {"path": path, "expected_sha256": "read", "old": old, "new": new}


class Engineering(unittest.IsolatedAsyncioTestCase):
    post, get = fx.CodingTests.post, fx.CodingTests.get
    vote, events = fx.CodingTests.vote, fx.CodingTests.events

    async def asyncSetUp(self):
        await fx.CodingTests.asyncSetUp(self)
        git(self.root, "init", "-q", "--template=")
        self.body = {"message_id": "joint", "mode": "isolated", "text": "Update the charge interface and callers",
                     "engineering": True}
        self.url = "sessions/shop/messages"
        for name, text in {
            "rates.py": "def charge(x, *, fee=3):\n    return x + fee\n",
            "shop.py": "from rates import charge as add\ndef total(x):\n    return add(x, fee=2)\n",
            "test_shop.py": ("import unittest\nfrom shop import total\nclass TestCart(unittest.TestCase):\n"
                             "    def test_fee(self): self.assertEqual(total(3), 5)\n"),
        }.items():
            (self.root / name).write_bytes(text.encode())

    async def test_omitted_caller_is_repaired_before_test_then_published_as_one_batch(self):
        self.model.side_effect = [
            say("EDIT change charge\nEDIT adjust consumers"), read("rates.py"),
            fx.edits(patch("rates.py", "fee=3):\n    return x + fee", "cost=3):\n    return x + cost")),
            say("finished early"), read("shop.py"), fx.edits(patch("shop.py", "fee=2", "cost=2")),
            say("checked"), say("PASS")]
        run = await self.post(self.url, self.body)
        self.assertEqual(len(run["plan"]), 2)
        missing = await self.vote(run, True)
        self.assertEqual(missing["pending"]["body"]["name"], "edit_files")
        report = missing["engineering"]
        self.assertEqual(report["state"], "repair")
        self.assertEqual(report["callers"], ["shop.py"])
        self.assertEqual(report["findings"][0]["path"], "shop.py")
        self.assertEqual(report["findings"][0]["line"], 3)
        self.assertIn("cost=3", report["interfaces"][0]["after"])
        self.assertFalse(await self.events(run, "test_started"))
        self.assertIn("工程检查未通过", self.model.await_args_list[3].args[2][1]["content"])
        test = await self.vote(missing, True)
        self.assertEqual(test["pending"]["body"]["name"], "bg_start")
        self.assertFalse(test["engineering"]["full_passed"])
        self.assertEqual(test["engineering"]["compiled"], ["rates.py", "shop.py"])
        done = await self.vote(test, True)
        self.assertEqual(done["review"]["verdict"], "pass", done["review"])
        self.assertEqual(done["engineering"]["state"], "passed")
        self.assertTrue(done["engineering"]["full_passed"])
        self.assertEqual(done["engineering"]["repairs"], 1)
        self.assertFalse(done["engineering"]["findings"])
        evidence = json.loads(self.model.await_args.args[2][1]["content"])["evidence"]
        self.assertTrue(evidence["engineering_passed"])
        self.assertEqual(evidence["engineering"]["compiled"], ["rates.py", "shop.py"])
        pub = await self.post("runs/" + done["id"] + "/publish")
        self.assertNotIn("engineering", pub)
        self.assertEqual({e["path"] for e in pub["pending"]["body"]["arguments"]["edits"]}, {"rates.py", "shop.py"})
        self.assertIn("fee=2", (self.root / "shop.py").read_text())
        await self.vote(pub, True)
        self.assertIn("cost=2", (self.root / "shop.py").read_text())

    async def test_compile_then_runtime_failure_repair_and_full_retest(self):
        self.model.side_effect = [
            say("EDIT charge"), read("rates.py"), fx.edits(patch("rates.py", "x + fee", "x +")),
            read("rates.py"), fx.edits(patch("rates.py", "x +", "x - fee")),
            read("rates.py"), fx.edits(patch("rates.py", "x - fee", "fee + x")),
            say("finished"), say("PASS")]
        first = await self.post(self.url, self.body)
        fix = await self.vote(first, True)
        self.assertEqual(fix["engineering"]["findings"][0]["source"], "compile")
        test = await self.vote(fix, True)
        again = await self.vote(test, True)
        self.assertEqual(again["engineering"]["findings"][0]["source"], "test")
        self.assertEqual(again["engineering"]["findings"][0]["path"], "test_shop.py")
        self.assertEqual(again["engineering"]["tests"], ["test_shop.py"])
        self.assertEqual(again["engineering"]["repairs"], 2)
        retest = await self.vote(again, True)
        self.assertFalse(retest["engineering"]["full_passed"])
        done = await self.vote(retest, True)
        self.assertEqual(done["engineering"]["state"], "passed")
        self.assertEqual([t["state"] for t in await self.events(done, "test_result")], ["failed", "succeeded"])

    async def test_manual_refusal_prevents_a_false_pass(self):
        self.model.side_effect = [say("EDIT charge"), read("rates.py"),
                                  fx.edits(patch("rates.py", "x + fee", "fee + x")), say("done"), say("PASS")]
        run = await self.post(self.url, self.body)
        test = await self.vote(run, True)
        refused = await self.vote(test, False)
        self.assertEqual(refused["review"]["verdict"], "changes_requested")
        self.assertEqual(refused["engineering"]["state"], "blocked")
        self.assertFalse(await self.events(refused, "test_started"))

    async def test_targeted_pass_is_insufficient_if_full_test_is_rejected(self):
        (self.root / "test_extra.py").write_bytes(b"import unittest\n")
        self.model.side_effect = [say("EDIT charge"), read("rates.py"),
                                  fx.edits(patch("rates.py", "x + fee", "fee + x")), say("PASS")]
        run = await self.post(self.url, self.body)
        targeted = await self.vote(run, True)
        self.assertEqual(targeted["pending"]["body"]["binding"]["targets"], ["test_shop.py"])
        full = await self.vote(targeted, True)
        self.assertFalse(full["engineering"]["full_passed"])
        self.assertNotIn("targets", full["pending"]["body"]["binding"])
        blocked = await self.vote(full, False)
        self.assertEqual(blocked["review"]["verdict"], "changes_requested")
        self.assertFalse(blocked["engineering"]["full_passed"])
        self.assertEqual(blocked["plan"][0]["error"], "full_test_required")

    async def test_test_mutating_checked_module_blocks_review(self):
        with (self.root / "test_shop.py").open("ab") as file:
            file.write(b"\nfrom pathlib import Path\nPath('rates.py').write_text('new = 4')\n")
        self.model.side_effect = [say("EDIT charge"), read("rates.py"),
                                  fx.edits(patch("rates.py", "x + fee", "fee + x")), say("done"), say("PASS")]
        test = await self.vote(await self.post(self.url, self.body), True)
        done = await self.vote(test, True)
        self.assertEqual(done["review"]["verdict"], "changes_requested")
        self.assertFalse(self.store.last(done["id"], "review_context")["engineering_passed"])
        self.assertEqual(done["engineering"]["state"], "blocked")
        self.assertEqual((await self.api.post("runs/" + done["id"] + "/publish")).status_code, 409)

    async def test_restoring_one_of_two_files_cannot_hide_a_version_change(self):
        original = (self.root / "rates.py").read_bytes()
        with (self.root / "test_shop.py").open("a", encoding="utf8") as file:
            file.write(f"\nfrom pathlib import Path\nPath('rates.py').write_bytes({original!r})\n")
        self.model.side_effect = [
            say("EDIT change both"), read("rates.py", "shop.py"),
            fx.edits(patch("rates.py", "x + fee", "fee + x"), patch("shop.py", "total(x)", "total(x: int)")),
            say("done"), say("PASS")]
        test = await self.vote(await self.post(self.url, self.body), True)
        done = await self.vote(test, True)
        self.assertTrue(done["engineering"]["full_passed"])
        self.assertEqual(done["review"]["verdict"], "changes_requested")
        self.assertEqual(done["engineering"]["state"], "blocked")
        preview = await self.get("runs/" + done["id"] + "/isolation")
        self.assertIn({"path": "rates.py", "reason": "version_changed"}, preview["skipped"])
        self.assertEqual((await self.api.post("runs/" + done["id"] + "/publish")).status_code, 409)

    async def test_repeated_compile_error_stops_after_two_repair_opportunities(self):
        self.model.side_effect = [say("EDIT charge"), read("rates.py"),
                                  fx.edits(patch("rates.py", "x + fee", "x +")),
                                  read("rates.py"), fx.edits(patch("rates.py", "x +", "x -")),
                                  read("rates.py"), fx.edits(patch("rates.py", "x -", "x *")), say("PASS")]
        run = await self.post(self.url, self.body)
        for _ in range(3):
            run = await self.vote(run, True)
        self.assertEqual(run["review"]["verdict"], "changes_requested")
        self.assertEqual(run["engineering"]["repairs"], 2)
        self.assertEqual(run["plan"][0]["error"], "engineering_check_failed")
        self.assertFalse(await self.events(run, "test_started"))

    async def test_opt_in_is_bound_to_the_initial_isolated_request(self):
        self.assertEqual((await self.api.post(self.url, json=self.body | {"mode": "code"})).status_code, 400)
        self.assertEqual((await self.api.post(self.url, json=self.body | {"engineering": "true"})).status_code, 400)
        self.model.side_effect = [say("EDIT change"), read("rates.py"),
                                  fx.edits(patch("rates.py", "fee=3", "fee=4"))]
        run = await self.post(self.url, self.body)
        self.assertEqual((await self.post(self.url, self.body))["pending"], run["pending"])
        self.assertEqual((await self.api.post(self.url, json=self.body | {"engineering": False})).status_code, 409)


class SignatureChecks(unittest.TestCase):
    def inspect(self, before, after, caller):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for folder, code in (("base", before), ("work", after)):
            package = root / folder / "library"
            package.mkdir(parents=True)
            (package / "amount.py").write_bytes(code.encode())
            (package / "use.py").write_bytes(caller.encode())
        return inspect_batch(ProjectIndex(root / "base"), ProjectIndex(root / "work"), {"library/amount.py"}, "go")[0]

    def test_relative_module_alias_and_required_keyword(self):
        result = self.inspect("def total(x): pass", "def total(x, /, *, factor): pass",
                              "from . import amount as a\nx = a.total(2)\n")
        self.assertEqual(result["findings"][0]["source"], "interface")
        self.assertIn("factor", result["findings"][0]["message"])

    def test_rename_and_keyword_alias_fallthrough(self):
        result = self.inspect("def total(x): pass", "def invoice(x): pass",
                              "from .amount import total as money\nx = money(2)\n")
        self.assertEqual(len(result["findings"]), 1)
        self.assertEqual(result["findings"][0]["line"], 1)

    def test_dynamic_calls_and_shadowed_names_are_not_treated_as_proof(self):
        result = self.inspect("def total(x): pass", "def total(x, y): pass",
                              "from .amount import total\ndef evaluate(total): return total(1)\n"
                              "def other(*args): return total(*args)\n")
        self.assertFalse(result["findings"])
