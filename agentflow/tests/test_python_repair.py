"""Offline CLI and daemon coverage for the numbered Python repair option."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch

from miao import cli
from miao.clients import Gateway

import test_coding as base
import test_isolated_flow as isolated


# Two identical methods require the assembler to bind the correct class.
SOURCE = (b"class Keep:\r\n    def apply(self, x):\r\n        return x\r\n\r\n"
          b"class Increment:\r\n    def apply(self, x):\r\n        return x\r\n")
FIXED = SOURCE.removesuffix(b"x\r\n") + b"x + 1\r\n"
TASK = "Fix Increment.apply to increment its input. Leave Keep.apply intact."


def response(data):
    text = data if isinstance(data, str) else json.dumps(data)
    return {"role": "assistant", "content": text, "tool_calls": []}, "qwen4", None


def select():
    return response({"sites": [1]})


def draft(messages):
    # Numbering follows the prompt, independent of the order of the same-name methods.
    section = messages[-1]["content"].split("calc.py  Increment.apply", 1)[1]
    line = int(re.search(r"(?m)^(\d+)\|        return x$", section)[1])
    return response({"edits": [{"first": line, "last": line, "code": "return x + 1"}]})


class PythonRepair(unittest.IsolatedAsyncioTestCase):
    post, get = base.CodingTests.post, base.CodingTests.get
    events, vote = base.CodingTests.events, base.CodingTests.vote

    async def asyncSetUp(self):
        self.catalog = self.enterContext(patch.object(Gateway, "info", return_value={"qwen4": {"local_strata": True}}))
        await isolated.IsolatedTests.asyncSetUp(self)
        (self.root / "calc.py").write_bytes(SOURCE)
        (self.root / "test_sample.py").write_bytes(
            b"import unittest\nfrom calc import Keep, Increment\n"
            b"class Verify(unittest.TestCase):\n"
            b"    def test_behavior(self):\n"
            b"        self.assertEqual(Keep().apply(9), 9)\n"
            b"        self.assertEqual(Increment().apply(9), 10)\n")
        self.body.update(text=TASK, python_repair=True, max_reworks=0)

    async def propose(self):
        stages = iter([select(), None, response("Finished"), response("Checked\nPASS")])

        async def answer(request, selector, messages, **kwargs):
            return next(stages) or draft(messages)

        self.model.side_effect = answer
        run = await self.post(self.url, self.body)
        self.assertEqual(run["state"], "waiting", run.get("failure"))
        self.assertEqual(run["selector"], "model:qwen4")
        self.assertEqual(run["pending"]["body"]["name"], "edit_files")
        self.assertEqual(self.model.await_count, 2)
        return run

    async def test_local_numbered_draft_waits_for_owner_and_denial_never_writes(self):
        run = await self.propose()
        locate, write = self.model.await_args_list
        for call in (locate, write):
            self.assertEqual(call.args[1], "model:qwen4")
            self.assertEqual(call.kwargs["tools"], [])
            self.assertNotIn("test_sample.py", call.args[2][-1]["content"])
        self.assertIn("Increment.apply", locate.args[2][-1]["content"])
        self.assertIn("calc.py  Increment.apply", write.args[2][-1]["content"])
        self.assertIn("calc.py  Keep.apply", write.args[2][-1]["content"])
        self.assertEqual((await self.events(run, "source_selection"))[0]["names"], ["Increment.apply"])
        self.assertEqual([e["phase"] for e in await self.events(run, "model")], ["source_locate", "source_draft"])
        edit, = run["pending"]["body"]["arguments"]["edits"]
        self.assertEqual(edit["path"], "calc.py")
        self.assertEqual(edit["expected_sha256"], hashlib.sha256(SOURCE).hexdigest())
        self.assertIn("class Increment:", edit["old"])
        self.assertEqual(SOURCE.replace(edit["old"].encode(), edit["new"].encode()), FIXED)
        work = Path(run["isolation"]["workspace"]) / "calc.py"
        self.assertEqual(work.read_bytes(), SOURCE)
        done = await self.vote(run, False)
        self.assertEqual(done["state"], "completed")
        self.assertNotEqual(done["review"]["verdict"], "pass")
        self.assertEqual(work.read_bytes(), SOURCE)
        self.assertEqual((self.root / "calc.py").read_bytes(), SOURCE)
        self.assertEqual([event["name"] for event in await self.events(done, "dispatched")], ["read_file"])
        self.assertFalse(await self.events(done, "test_started"))

    async def test_approval_changes_only_isolated_source_then_requires_real_tests(self):
        run = await self.propose()
        check = await self.vote(run, True)
        self.assertEqual(check["state"], "waiting")
        self.assertEqual(check["pending"]["body"]["name"], "bg_start")
        self.assertEqual(check["pending"]["body"]["arguments"]["profile"], "python_unittest")
        self.assertNotEqual(check["pending"]["fingerprint"], run["pending"]["fingerprint"])
        self.assertFalse(await self.events(check, "test_started"))
        self.assertEqual((Path(run["isolation"]["workspace"]) / "calc.py").read_bytes(), FIXED)
        done = await self.vote(check, True)
        self.assertEqual(done["state"], "completed")
        result, = await self.events(done, "test_result")
        self.assertEqual((result["scope"], result["state"]), ("full", "succeeded"))
        self.assertEqual(done["review"]["verdict"], "pass")
        self.assertFalse(done["published"])
        self.assertEqual((self.root / "calc.py").read_bytes(), SOURCE)

    async def test_duplicate_message_reuses_ticket_but_changing_flag_is_a_conflict(self):
        run = await self.propose()
        again = await self.post(self.url, self.body | {"role_or_model": "model:qwen4"})
        self.assertEqual((again["id"], again["pending"]), (run["id"], run["pending"]))
        changed = self.body | {"python_repair": False, "role_or_model": "model:qwen4"}
        self.assertEqual((await self.api.post(self.url, json=changed)).status_code, 409)
        self.assertEqual(self.model.await_count, 2)

    async def test_unsafe_options_never_enter_the_model(self):
        for extra in ({"mode": "code"}, {"python_repair": 1}, {"approval_mode": "auto"},
                      {"engineering": True}, {"role_or_model": "model:cloud"}):
            with self.subTest(extra=extra):
                self.assertEqual((await self.api.post(self.url, json=self.body | extra)).status_code, 400)
        self.model.assert_not_awaited()

    async def test_nonlocal_alias_is_blocked_before_sending_sources(self):
        self.catalog.return_value = {"qwen4": {"local_strata": False}}
        run = await self.post(self.url, self.body)
        self.assertEqual(run["state"], "blocked")
        self.model.assert_not_awaited()
        self.assertFalse(await self.events(run, "dispatched"))

    async def test_invalid_numbered_edit_falls_back_to_a_fresh_manual_plan(self):
        invalid = response({"edits": [{"first": 2, "last": 4, "code": "return 10"}]})
        changes = {"path": "calc.py", "expected_sha256": "read", "old": SOURCE.decode(), "new": FIXED.decode()}
        self.model.side_effect = [select(), invalid, response("EDIT Fix Increment"),
                                  base.reply(("read_file", {"path": "calc.py"})), base.edits(changes)]
        run = await self.post(self.url, self.body)
        self.assertEqual(run["state"], "waiting")
        self.assertEqual(run["pending"]["body"]["name"], "edit_files")
        self.assertEqual((await self.events(run, "source_fallback"))[0]["phase"], "source_draft")
        self.assertFalse(await self.events(run, "prepared_proposal"))
        self.assertFalse(await self.events(run, "approval"))
        self.assertEqual((Path(run["isolation"]["workspace"]) / "calc.py").read_bytes(), SOURCE)
        self.assertEqual(self.model.await_count, 5)

    async def test_unedited_caller_changed_while_awaiting_approval(self):
        source = "from calc import Increment\ndef charge(n):\n    return Increment().apply(n)\n"
        (self.root / "pricing.py").write_text(source, encoding="utf8")
        run = await self.propose()
        work = Path(run["isolation"]["workspace"])
        (work / "pricing.py").write_text(source.replace("apply(n)", "apply(n+1)"), encoding="utf8")
        done = await self.vote(run, True)
        self.assertEqual(done["state"], "blocked")
        self.assertEqual((work / "calc.py").read_bytes(), SOURCE)
        self.assertEqual((await self.events(done, "edit_rejected"))[-1]["reason"], "source_version_changed")
        self.assertFalse(await self.events(done, "test_started"))

    async def test_retry_after_local_block_failure_keeps_dependency_and_waits_for_approval(self):
        (self.root / "calc.py").write_text("def normalize(x):\n    return x - 1\n", encoding="utf8")
        (self.root / "usage.py").write_text(
            "from calc import normalize as norm\ndef billed(x):\n    return norm(x)\n", encoding="utf8")
        sequence = iter([response({"sites":[0]}), response({"code":"def normalize(x):\n    break"}), None])

        async def answer(request, selector, messages, **kwargs):
            if result := next(sequence):
                return result
            self.assertIn("billed", messages[-1]["content"])
            line = int(re.search(r"(?m)^(\d+)\|    return x - 1$", messages[-1]["content"])[1])
            return response({"edits":[{"first":line, "last":line, "code":"return x + 1"}]})

        self.model.side_effect = answer
        run = await self.post(self.url, self.body | {"text": "修复 normalize 的返回值，累加一。"})
        self.assertEqual(run["state"], "waiting")
        choice, = await self.events(run, "source_selection")
        self.assertEqual([(d["kind"], d["name"]) for d in choice["dependencies"]], [("caller","billed")])
        retry, = await self.events(run, "source_retry")
        self.assertEqual(retry["to"], "numbered")
        self.assertEqual(self.model.await_count, 3)
        self.assertFalse(await self.events(run, "source_fallback"))
        self.assertFalse(await self.events(run, "approval"))
        self.assertIn("return x + 1", run["pending"]["body"]["arguments"]["edits"][0]["new"])

    async def test_source_drift_between_selection_and_draft_blocks(self):
        async def locate(*args, **kwargs):
            rid = self.store.history("example", 1, 0)[0]["id"]
            work = Path(self.store.last(rid, "isolation")["workspace"])
            (work / "calc.py").write_bytes(SOURCE + b"# external change\n")
            return select()

        self.model.side_effect = locate
        run = await self.post(self.url, self.body)
        self.assertEqual(run["state"], "blocked")
        self.assertEqual(self.model.await_count, 1)
        self.assertFalse(await self.events(run, "prepared_proposal"))
        self.assertFalse(await self.events(run, "dispatched"))


class PythonRepairCLI(unittest.TestCase):
    def test_flag_requires_isolation_and_is_sent_only_when_enabled(self):
        self.enterContext(patch.dict(os.environ, MIAO_DAEMON_TOKEN="test"))
        client = self.enterContext(patch.object(cli.httpx, "Client")).return_value.__enter__.return_value
        client.post.return_value.json.return_value = {}
        client.post.return_value.is_error = False
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        argv = ["miao", "send", "sample", TASK, "--id", "a"]
        with patch.object(sys, "argv", argv + ["--python-repair"]), self.assertRaises(SystemExit):
            cli.main()
        client.post.assert_not_called()
        with patch.object(sys, "argv", argv + ["--isolated", "--python-repair"]):
            cli.main()
        payload = client.post.call_args.kwargs["json"]
        self.assertEqual(payload["mode"], "isolated")
        self.assertIs(payload["python_repair"], True)
        with patch.object(sys, "argv", argv + ["--isolated"]):
            cli.main()
        self.assertNotIn("python_repair", client.post.call_args.kwargs["json"])
