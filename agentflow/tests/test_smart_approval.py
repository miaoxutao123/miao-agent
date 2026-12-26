"""Exercise the real approval path and private Rust runner with scripted gateway answers."""
import asyncio
import json
from pathlib import Path
import unittest
from unittest.mock import AsyncMock

import test_auto_approval as auto
import test_coding as base
from miao.approval_judge import changes, check_intent, verdict
from miao.clients import GatewayFailure


def assessment(intent="match", risk="low"):
    value = json.dumps({"intent": intent, "risk": risk, "reason": "核对计价逻辑"})
    return {"role": "assistant", "content": value}, "qwen4", {"total_tokens": 88}


class JudgeOutput(unittest.TestCase):
    def test_explicit_operations_must_match_the_real_change(self):
        mistaken = {"verdict": "allow", "reason": "按要求进行了替换"}
        for task, old, requested, wrong in (
            ("把除法改为乘法", "/", "*", "+"),
            ("change addition to subtraction", "+", "-", "%"),
            ("条件从 <= 替换为 !=", "<=", "!=", "=="),
            ("把乘法换成取模", "*", "%", "//"),
        ):
            def check(new):
                value = changes({"old": f"return a {old} b", "new": new})
                return check_intent(task, [value], mistaken)["verdict"]
            self.assertEqual(check(f"return a {requested} b"), "allow")
            self.assertEqual(check(f"return a {wrong} b"), "manual")
            self.assertEqual(check(f"persist(a)\nreturn a {requested} b"), "manual")
            self.assertEqual(check(f"return a {requested} b {wrong} 1"), "manual")
            refused = {"verdict": "manual", "reason": "新增调用将数据写入文件"}
            self.assertEqual(check_intent(task, [], refused), refused)

    def test_deltas_preserve_repeated_identifier_edits(self):
        task = "Rename old_cost to net_cost in the provider and both callers"
        edits = [changes({"old": row, "new": row.replace("old_cost", "net_cost")})
                 for row in ("def f(old_cost): return old_cost - 1", "f(old_cost=a)", "module.f(old_cost=b)")]
        self.assertEqual(edits[0]["delta"], [{"removed": ["old_cost"], "added": ["net_cost"]}] * 2)
        approved = {"verdict": "allow", "reason": "调用方与实现均已同步修改"}
        self.assertEqual(check_intent(task, edits, approved), approved)

    def test_single_operator_does_not_authorize_repeated_changes(self):
        edit = changes({"path":"cost.py","old":"a+b+c","new":"a-b-c"})
        yes = {"verdict":"allow","reason":"ok"}
        for task in ("只改第一处 + 为减法，+ 改为 -", "replace only the first + to -"):
            self.assertEqual(check_intent(task,[edit],yes)["verdict"],"manual")
        self.assertEqual(check_intent("所有 + 改为 -",[edit],yes)["verdict"],"allow")

    def test_only_exact_low_risk_match(self):
        for intent in ("match", "other", "unclear"):
            for risk in ("low", "high", "unclear"):
                response = verdict(assessment(intent, risk)[0]["content"])
                self.assertEqual(response["verdict"] == "allow", intent == "match" and risk == "low")
        for reply in ("allow", '{"risk":"high","risk":"low","intent":"match","reason":"ok"}',
                      '{"intent":"match","risk":"low","reason":" "}',
                      '{"intent":"match","risk":"low","reason":"ok","allow":true}',
                      '[["intent","match"],["risk","low"],["reason","ok"]]'):
            with self.assertRaises(ValueError):
                verdict(reply)


class Smart(unittest.IsolatedAsyncioTestCase):
    post, get = base.CodingTests.post, base.CodingTests.get
    vote, events = base.CodingTests.vote, base.CodingTests.events
    get_stream = auto.Supervised.get_stream

    async def asyncSetUp(self):
        await auto.Supervised.asyncSetUp(self)
        self.body.update(approval_mode="smart", text="Update the value from one to two")
        self.gateway = self.api._transport.app.state.engine.gateway
        self.gateway.info = AsyncMock(return_value={"qwen4": {"local_strata": True}})
        self.gateway.measure = AsyncMock(return_value={"model": "qwen4", "count_method": "strata",
                                                      "input_tokens": 320, "max_output_tokens": 2048,
                                                      "window_tokens": 8192})
        self.calls = [auto.PLAN, auto.READ, base.edits(auto.EDIT.copy())]

    async def test_isolated_judge_has_no_tools_and_does_not_run_tests(self):
        self.model.side_effect = [*self.calls, assessment()]
        run = await self.post(self.url, self.body)
        grant = run["auto"]
        self.assertEqual((grant["mode"], grant["paths"], grant["used"]), ("smart", [], 1))
        self.assertNotIn("judging", grant)
        approved, manual = grant["history"]
        self.assertEqual(run["pending"]["body"]["name"], "bg_start")
        self.assertFalse(manual["allowed"])
        self.assertNotIn("judge", manual)
        self.assertEqual(approved["judge"]["verdict"], "allow")
        self.assertEqual(approved["judge"]["fingerprint"], approved["fingerprint"])
        request, selector, messages = self.model.await_args.args
        self.gateway.measure.assert_awaited_once_with(request, "model:qwen4", messages, [])
        self.assertEqual(selector, "model:qwen4")
        self.assertEqual(self.model.await_args.kwargs["tools"], [])
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        evidence = json.loads(messages[1]["content"])
        self.assertEqual(evidence["task"], self.body["text"])
        self.assertEqual(evidence["edits"][0]["old"], auto.EDIT["old"])
        self.assertEqual(evidence["edits"][0]["new"], auto.EDIT["new"])
        self.assertNotIn("test_sample", messages[1]["content"])
        self.assertEqual((await self.events(run, "approval"))[0]["actor"], "smart")
        self.assertEqual((await self.events(run, "model"))[-1]["phase"], "approval")
        self.assertEqual((self.root / "calc.py").read_bytes(), b"value = 1\n")
        self.assertEqual((Path(run["isolation"]["workspace"]) / "calc.py").read_bytes(), b"value = 2\n")
        self.assertIn(request, (await self.get("sessions/example/export"))["markdown"])
        self.assertEqual((await self.post(self.url, self.body))["auto"], grant)
        self.assertEqual(self.model.await_count, 4)

    async def test_engineering_judge_is_told_which_files_were_already_edited(self):
        (self.root / "calc.py").write_bytes(b"def charge(x, *, fee=3):\n    return x + fee\n")
        (self.root / "price.py").write_bytes(b"from calc import charge\nprice = charge(2, fee=2)\n")
        read = base.reply(("read_file", {"path": "price.py"}))
        first = auto.EDIT | {"old": "fee=3):\n    return x + fee", "new": "cost=3):\n    return x + cost"}
        second = auto.EDIT | {"path": "price.py", "old": "fee=2", "new": "cost=2"}
        self.model.side_effect = [auto.flow.say("EDIT update charge\nEDIT update callers"), auto.READ,
                                  base.edits(first), assessment(), auto.flow.say("first step"),
                                  read, base.edits(second), assessment()]
        payload = self.body | {"engineering": True, "text": "Rename fee to cost in two steps",
                               "approval_paths": ["price.py", "calc.py"]}
        run = await self.post(self.url, payload)
        requests = [call.args[2] for call in self.model.await_args_list if call.kwargs.get("priority") == "review"]
        self.assertEqual([json.loads(messages[1]["content"])["previous_files"] for messages in requests],
                         [[], ["calc.py"]])
        self.assertEqual(run["auto"]["used"], 2)
        self.assertEqual(run["pending"]["body"]["name"], "bg_start")

    async def test_owner_scope_allows_one_small_related_batch(self):
        (self.root / "price.py").write_bytes(b"from calc import value\nprice = 1\n")
        read = base.reply(("read_file", {"path": "calc.py"}), ("read_file", {"path": "price.py"}))
        second = auto.EDIT | {"path": "price.py", "old": "price = 1", "new": "price = value"}
        self.model.side_effect = [auto.PLAN, read, base.edits(auto.EDIT.copy(), second), assessment()]
        payload = self.body | {"approval_paths": ["price.py", "calc.py"]}
        run = await self.post(self.url, payload)
        self.assertEqual(run["auto"]["used"], 1)
        self.assertEqual(run["auto"]["paths"], ["calc.py", "price.py"])
        self.assertEqual(run["auto"]["history"][0]["paths"], ["calc.py", "price.py"])
        work = Path(run["isolation"]["workspace"])
        self.assertEqual((work / "price.py").read_bytes(), b"from calc import value\nprice = value\n")
        for change in (self.body, self.body | {"approval_mode": "auto"}, self.body | {"approval_paths": ["calc.py"]}):
            self.assertEqual((await self.api.post(self.url, json=change)).status_code, 409)

    async def test_hard_limits_precede_any_model_access(self):
        invalid = ([], "calc.py", ["../calc.py"], ["README.txt"], ["tests/x.ts"], ["*.py"],
                   ["a.rs", "A.rs"], ["1.py", "2.py", "3.py", "4.py"])
        for paths in invalid:
            self.assertEqual((await self.api.post(self.url, json=self.body | {"approval_paths": paths})).status_code, 400)
        for changes in ({"approval_mode": "auto", "approval_paths": ["calc.py"]}, {"mode": "code"}):
            self.assertEqual((await self.api.post(self.url, json=self.body | changes)).status_code, 400)
        self.model.side_effect = self.calls
        run = await self.post(self.url, self.body | {"approval_paths": ["other.py"]})
        self.assertEqual(run["pending"]["body"]["name"], "edit_files")
        self.assertEqual(run["auto"]["used"], 0)
        self.assertNotIn("judge", run["auto"]["history"][0])
        self.gateway.info.assert_not_awaited()
        self.gateway.measure.assert_not_awaited()

    async def test_non_local_alias_never_receives_code(self):
        self.gateway.info.return_value = {"qwen4": {}}
        self.model.side_effect = self.calls
        run = await self.post(self.url, self.body)
        self.gateway.measure.assert_not_awaited()
        self.assertEqual(self.model.await_count, 3)
        self.assertEqual(run["auto"]["history"][0]["judge"]["verdict"], "unavailable")
        self.assertFalse(await self.events(run, "approval"))

    async def test_manual_judgment_requires_owner_vote_and_no_second_assessment(self):
        self.model.side_effect = [*self.calls, assessment("other")]
        run = await self.post(self.url, self.body)
        self.assertEqual(run["auto"]["used"], 0)
        self.assertEqual(run["auto"]["history"][0]["judge"]["verdict"], "manual")
        self.assertEqual(run["pending"]["body"]["name"], "edit_files")
        test = await self.vote(run, True)
        self.assertEqual(test["pending"]["body"]["name"], "bg_start")
        self.assertEqual(self.model.await_count, 4)
        self.assertEqual((await self.events(run, "approval"))[0]["actor"], "owner")

    async def test_false_positive_cannot_override_explicit_operator_request(self):
        before = "value = x // n"
        (self.root / "calc.py").write_text(before, encoding="utf-8")
        self.model.side_effect = [auto.PLAN, auto.READ, base.edits(auto.EDIT | {"old": "//", "new": "*"}), assessment()]
        run = await self.post(self.url, self.body | {"text": "将整除换成取模"})
        decision, = run["auto"]["history"]
        self.assertEqual(decision["judge"]["verdict"], "manual")
        self.assertFalse(decision["allowed"])
        self.assertIn("运算符", decision["reason"])
        self.assertEqual(run["auto"]["used"], 0)
        evidence = json.loads(self.model.await_args.args[2][1]["content"])
        self.assertEqual(evidence["edits"][0]["delta"], [{"removed": ["//"], "added": ["*"]}])
        self.assertEqual((Path(run["isolation"]["workspace"]) / "calc.py").read_text(), before)

    async def test_invalid_reply_and_unknown_receipt_are_never_replayed(self):
        cases = [GatewayFailure("transport_error"), (assessment()[0], "some-other-model", None),
                 ({"content": "APPROVE"}, "qwen4", None),
                 (assessment()[0] | {"tool_calls": [{"name": "edit_files"}]}, "qwen4", None)]
        for i, outcome in enumerate(cases):
            self.model.side_effect = [auto.PLAN, auto.READ, base.edits(auto.EDIT.copy()), outcome]
            url = f"sessions/s{i}/messages"
            run = await self.post(url, self.body)
            self.assertEqual(run["auto"]["history"][0]["judge"]["verdict"], "unavailable")
            self.assertEqual(run["pending"]["body"]["name"], "edit_files")
            self.assertEqual((await self.post(url, self.body))["pending"], run["pending"])
            self.assertFalse(await self.events(run, "approval"))

    async def pending_judge(self):
        started = asyncio.Event()
        calls = iter(self.calls)

        async def generate(*args, **kwargs):
            if kwargs.get("priority") == "review":
                started.set()
                await asyncio.Event().wait()
            return next(calls)

        self.model.side_effect = generate
        run = await self.post(self.url + "?async=1", self.body)
        await asyncio.wait_for(started.wait(), 15)
        path = "runs/" + run["id"]
        initial = await self.get(path)
        self.assertEqual(initial["auto"]["judging"]["fingerprint"], initial["pending"]["fingerprint"])
        return path, initial["pending"]

    async def test_stop_in_flight_does_not_wait_for_model(self):
        path, pending = await self.pending_judge()
        await self.post(path + "/auto/stop")
        await asyncio.wait_for(self.get_stream(path), 4)
        run = await self.get(path)
        self.assertEqual(run["auto"]["state"], "stopped")
        self.assertEqual(run["state"], "waiting")
        self.assertEqual(run["pending"]["id"], pending["id"])
        self.assertFalse(await self.events(run, "approval"))

    async def test_pause_mid_review_returns_to_owner_without_retry(self):
        path, pending = await self.pending_judge()
        await self.post(path + "/pause")
        await asyncio.wait_for(self.get_stream(path), 4)
        run = await self.post(path + "/resume")
        self.assertEqual(run["state"], "waiting")
        self.assertEqual(run["pending"]["id"], pending["id"])
        self.assertEqual(run["auto"]["state"], "stopped")
        self.assertEqual(self.model.await_count, 4)

    async def test_version_drift_during_judgment_wins_over_affirmative_reply(self):
        calls = iter(self.calls)

        async def generate(*args, **kwargs):
            if kwargs.get("priority") == "review":
                rid = self.store.history("example", 1, 0)[0]["id"]
                work = Path(self.store.last(rid, "isolation")["workspace"])
                (work / "calc.py").write_bytes(b"value = 3\n")
                return assessment()
            return next(calls)

        self.model.side_effect = generate
        run = await self.post(self.url, self.body)
        result, = run["auto"]["history"]
        self.assertEqual(result["judge"]["verdict"], "allow")
        self.assertFalse(result["allowed"])
        self.assertEqual(run["pending"]["body"]["name"], "edit_files")
        self.assertFalse(await self.events(run, "approval"))
