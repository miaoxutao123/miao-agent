"""Actual private Git trees, Rust edits and jobs, with only generations scripted."""
import asyncio
import json
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, patch

from miao import adaptive
from miao.isolation import git, sha
from miao.clients import GatewayFailure, encode
from miao.merge import blocks, combine, _conflict
from miao.parallel import Parallel, ancestors, graph
from miao.store import Conflict
import test_coding as base
from test_isolated_flow import say


class GraphTests(unittest.TestCase):
    def test_failure_signatures_follow_case_and_error_not_worker_path_or_value(self):
        def classify(log):
            return adaptive.cause({"kind": "test", "summary": log}, {"stdout_tail": log})

        def failure(root, value, case="test_sum"):
            return classify(f"FAIL: {case} (test_price.Price.{case})\n"
                            f"File \"{root}/test_price.py\", line {value}\nAssertionError: {value} != 12\n")

        first = failure("tree_a", 1)
        self.assertEqual(first["category"], "assertion")
        self.assertIn("test_price.Price.test_sum", first["evidence"])
        self.assertEqual(first["key"], failure("tree_b", 3)["key"])
        self.assertNotEqual(first["key"], failure("tree_a", 1, "test_tax")["key"])
        for line in ("FAILED tests/price.py::test_{0} - assert 2 == 3", "--- FAIL: Test{0} (0.13s)",
                     "test price::test_{0} ... FAILED", "not ok 5 - test {0}"):
            self.assertNotEqual(classify(line.format("rate"))["key"], classify(line.format("paid"))["key"])
        self.assertEqual(classify("ModuleNotFoundError: No module named 'demo'")["category"], "dependency")
        site = "ERROR: test_import (test_config.Options.test_import)\nModuleNotFoundError: No module named "
        self.assertNotEqual(classify(site + "'settings'")["key"], classify(site + "'env'")["key"])
        self.assertNotEqual(classify("Cannot find module 'one'")["key"], classify("Cannot find module 'two'")["key"])
        self.assertEqual(classify("src/price.ts(8,4): error TS1234: text")["key"],
                         classify("src/price.ts(18,4): error TS1234: text")["key"])

    def test_auto_decision_requires_matching_receipt_and_resets_on_a_different_failure(self):
        job = {"job_id": "j", "state": "failed", "exit_code": 1, "error": "tests_failed"}
        approval = {"operation_id": "j", "allowed": True}
        item = {"state": "completed", "verdict": "changes_requested", "run_id": "failed",
                "analysis": {"test": job, "cause": {"key": "new", "label": "新原因", "category": "test"}}}
        old = [(None, {"analysis": {"cause": {"key": "old"}}})]
        group = {"retries_left": 2, "decomposition_limit": 4}
        self.assertEqual(adaptive.decision(item, old, group, approval)["streak"], 1)
        for change in ({"allowed": False}, {"operation_id": "prior"}):
            self.assertIsNone(adaptive.decision(item, old, group, approval | change))
        for update in ({"exit_code": 0}, {"exit_code": None}, {"state": "timed_out"}, {"error": "no_tests"}):
            item["analysis"]["test"] = job | update
            self.assertIsNone(adaptive.decision(item, old, group, approval))

    def test_fan_in_and_invalid_graphs(self):
        a = {"id": "a", "text": "A"}
        b = {"id": "b", "text": "B", "depends_on": ["a"]}
        c = {"id": "c", "text": "C", "depends_on": ["b"]}
        tasks = graph({"title": "ordered", "tasks": [c, b, a]})["tasks"]
        self.assertEqual([t["id"] for t in tasks], ["a", "b", "c"])
        self.assertEqual(ancestors(tasks)["c"], {"a", "b"})
        for nodes in ([a, a], [b, c], [a | {"depends_on": ["b"]}, b], [a, b | {"depends_on": ["b"]}]):
            with self.assertRaises((Conflict, ValueError)):
                graph({"title": "invalid", "tasks": nodes})

    def test_disjoint_same_and_overlap(self):
        before = "a\r\nb\r\nc"
        first = "A\r\nb\r\nc"
        self.assertEqual(combine(before, [first, "a\r\nb\r\nC"]), "A\r\nb\r\nC")
        self.assertEqual(combine(before, [first, first]), first)
        self.assertIsNone(combine(before, [first, "other\r\nb\r\nc"]))
        self.assertIsNone(combine(None, ["one", "two"]))
        self.assertIsNone(combine(before, ["heading\n" + before, "different\n" + before]))
        self.assertEqual(combine("k\nk\nk\n", ["x\nk\nk\n", "k\ny\nk\n"]), "x\ny\nk\n")
        self.assertIsNone(combine("k\nk\nx\n", ["k\nx\n", "k\ny\nx\n"]))
        self.assertIsNone(combine("k\nx\n", ["k\nk\nx\n", "y\nx\n"]))
        self.assertIsNone(combine("x=0\n", ["x=1", "x=0\ny=1\n"]))

    def test_conflict_handles_new_files_and_oversized_variants(self):
        choices = {"one": "新增\n", "two": "other"}
        detail, _ = _conflict("new.py", None, choices, None)
        self.assertEqual((detail["base_text"], detail["base_sha256"]), ("", "new"))
        manual = {"text": "手动\n", "base_sha256": "new",
                  "variants_sha256": {k: sha(v.encode()) for k, v in choices.items()}}
        self.assertEqual(_conflict("new.py", None, choices, manual)[1], manual["text"])
        choices["two"] = "大" * 22000
        detail, chosen = _conflict("new.py", None, choices, "one")
        self.assertNotIn("base_text", detail)
        self.assertEqual(chosen, choices["one"])
        with self.assertRaises(Conflict):
            _conflict("new.py", None, choices, manual)

    def test_conflict_blocks_preserve_columns_and_uncontested_edits(self):
        before = "开头\r\nA\r\nB\r\nC\r\n结束"
        choices = {"one": "开头\r\n1\r\n唯一\r\n3\r\n结束", "two": "开头\r\n2\r\nB\r\n4\r\n结束"}
        parts = blocks(before, choices)
        self.assertEqual([b["base"] for b in parts if b["conflict"]], ["A\r\n", "C\r\n"])
        pick = iter(["one", "two"])
        merged = "".join(b["variants"][next(pick)] if b["conflict"] else b["merged"] for b in parts)
        self.assertEqual(merged, "开头\r\n1\r\n唯一\r\n4\r\n结束")
        for base, versions in ((before, choices), ("a\nb\nc\n", {"x": "a\nc\n", "y": "a\nX\nY\nc\n"}),
                               ("a\nb\n", {"x": "a\nX\nb\n", "y": "a\nY\nb\n", "z": "A\nb\n"})):
            parts = blocks(base, versions)
            self.assertTrue(any(part["conflict"] for part in parts))
            self.assertEqual("".join(part["base"] for part in parts), base)
            for key, text in versions.items():
                self.assertEqual("".join(part["variants"][key] for part in parts), text)


class ParallelTests(unittest.IsolatedAsyncioTestCase):
    get, post = base.CodingTests.get, base.CodingTests.post
    vote, events = base.CodingTests.vote, base.CodingTests.events

    async def asyncSetUp(self):
        self.enterContext(patch("miao.lsp._commands", return_value={}))
        await base.CodingTests.asyncSetUp(self)
        git(self.root, "init", "--template=", "-q")
        self.source = self.root / "pair.py"
        self.source.write_bytes(b"LEFT = 0\nRIGHT = 0\n")
        (self.root / "test_pair.py").write_bytes(
            b"import unittest\nfrom pair import LEFT, RIGHT\nclass P(unittest.TestCase):\n"
            b"    def test_pair(self): self.assertTrue(LEFT or RIGHT)\n")
        self.changes = {"one": ("LEFT = 0", "LEFT = 1"), "two": ("RIGHT = 0", "RIGHT = 2")}
        self.body = {"message_id": "g1", "title": "pair", "tasks": [
            {"id": "one", "text": "left"}, {"id": "two", "text": "right"}]}
        self.model.side_effect = self.generate

    async def generate(self, request, selector, messages, tools=None, **options):
        rid, = self.store.db.execute("SELECT id FROM runs WHERE request_id=?", (request,)).fetchone()
        key = self.store.last(rid, "parallel")["task"]
        if not tools:
            if key == "two" and self.store.last(rid, "plan") and self.store.last(rid, "parallel_context"):
                self.review_data = json.loads(messages[-1]["content"])
            return say("All checked\nPASS" if self.store.last(rid, "plan") else "EDIT set value")
        if not self.store.last(rid, "read_version"):
            return base.reply(("read_file", {"path": "pair.py"}))
        if self.store.last(rid, "isolated_change") or self.store.last(rid, "edit_rejected"):
            return say("done")
        old, new = self.changes[key]
        return base.edits({"path": "pair.py", "expected_sha256": "read", "old": old, "new": new})

    async def create(self):
        group = await self.post("parallel", self.body)
        self.path = "parallel/" + group["id"]
        return group

    async def wait(self, state):
        async with asyncio.timeout(30):
            while True:
                group = await self.get(self.path)
                if group["state"] == state:
                    return group
                self.assertNotIn(group["state"], {"blocked", "cancelled"}, group)
                await asyncio.sleep(.04)

    async def run_view(self, item):
        return await self.get("runs/" + item["run_id"])

    async def finish(self, task):
        edit = await self.run_view(task)
        test = await self.vote(edit, True)
        self.assertEqual(test["pending"]["body"]["name"], "bg_start")
        return await self.vote(test, True)

    async def staged(self):
        await self.create()
        group = await self.wait("waiting")
        self.assertTrue(all(t["pending"] == "edit_files" for t in group["tasks"]))
        self.assertEqual(group["id"], (await self.post("parallel", self.body))["id"])
        self.assertEqual(len(await self.get("parallel")), 1)
        await asyncio.gather(*(self.finish(task) for task in group["tasks"]))
        return await self.wait("ready_to_merge")

    async def integration(self, body=None):
        group = await self.post(self.path + "/integrate", body or {})
        self.assertIsNone(group["integration"]["pending"])
        async with asyncio.timeout(25):
            while True:
                run = await self.run_view(group["integration"])
                if run["state"] == "waiting":
                    return run
                self.assertIn(run["state"], ("ready", "inferring"), run)
                await asyncio.sleep(.05)

    async def test_planner_evidence_replay_edit_and_routes(self):
        engine = self.api._transport.app.state.engine
        engine.gateway.info = AsyncMock(return_value={"planner": {"tools": False}, "coder": {"tools": True},
                                                      "judge": {"tools": False}})
        data = {"message_id": "request", "title": "修改 pair.py 中的 LEFT 和 RIGHT",
                "model": "planner", "review_model": "judge", "max_retries": 1}
        generated = self.body["tasks"]
        generated[0]["model"] = "untrusted-route"
        msg, _, usage = say(encode({"tasks": generated, "review_model": "malicious"}))
        self.model.side_effect = [(msg, "planner", usage)]
        a, b = await asyncio.gather(self.post("parallel/plan", data), self.post("parallel/plan", data))
        self.assertEqual(a, b)
        self.model.assert_awaited_once()
        self.assertFalse(self.model.await_args.kwargs["tools"])
        self.assertEqual(self.model.await_args.args[1], "model:planner")
        self.assertEqual({p["path"] for p in a["evidence"]}, {"pair.py", "test_pair.py"})
        self.assertEqual(a["review_model"], "judge")
        self.assertNotIn("model", a["tasks"][0])
        self.assertFalse(await self.get("sessions"))
        self.assertFalse(await self.get("parallel"))
        wrong = await self.api.post("parallel/plan", json=data | {"title": "different"})
        self.assertEqual(wrong.status_code, 409)
        for invalid in ("unknown", "planner"):
            a["tasks"][0]["model"] = invalid
            self.assertEqual((await self.api.post("parallel", json=a)).status_code, 409)
        a["tasks"][0].update(model="coder", text="left, edited by owner")
        self.model.side_effect = self.generate
        group = await self.post("parallel", a)
        self.path = "parallel/" + group["id"]
        self.assertEqual(group["planner"]["model"], "planner")
        first = (await self.wait("waiting"))["tasks"][0]
        run = await self.run_view(first)
        self.assertEqual(run["selector"], "model:coder")
        self.assertEqual(run["text"], "left, edited by owner")
        await self.finish(first)
        self.assertIn("model:judge", [call.args[1] for call in self.model.await_args_list])
        await self.post(self.path + "/cancel")

    async def test_uncertain_plan_never_resubmitted_and_no_invalid_graph(self):
        data = {"message_id": "uncertain", "title": "检查 pair.py"}
        self.model.side_effect = [GatewayFailure("http_uncertain"), say('{"tasks":[]}')]
        for key in ("uncertain", "uncertain", "bad", "bad"):
            result = await self.api.post("parallel/plan", json=data | {"message_id": key})
            self.assertEqual(result.status_code, 409)
        self.assertEqual(self.model.await_count, 2)
        self.assertFalse(await self.get("parallel"))
        self.assertFalse(await self.get("sessions"))

    async def test_plan_preflight_limits_and_selected_alias(self):
        engine = self.api._transport.app.state.engine
        engine.context_tokens = 1024
        count = {"count_method": "tokenizer", "model": "pinned", "input_tokens": 500, "max_output_tokens": 600,
                 "window_tokens": 4096}
        engine.gateway.measure = AsyncMock(side_effect=[count, count | {"input_tokens": 100}])
        data = {"message_id": "measure", "title": "检查 pair.py"}
        self.assertEqual((await self.api.post("parallel/plan", json=data)).status_code, 409)
        self.model.assert_not_awaited()
        msg, _, _ = say(encode(self.body))
        self.model.side_effect = [(msg, "pinned", None)]
        result = await self.post("parallel/plan", data)
        self.assertEqual(result["model"], "pinned")
        self.assertEqual(self.model.await_args.args[1], "model:pinned")

    async def test_route_allowlist_and_preflight_never_redirect_explicit_model(self):
        engine = self.api._transport.app.state.engine
        engine.context_tokens = 4096
        engine.gateway.info = AsyncMock(return_value={"safe": {"tools": True}, "model:safe": {"tools": True}})
        engine.gateway.measure = AsyncMock(return_value={"model": "different", "count_method": "bytes"})
        for model, status in (("missing", 409), ("model:model:safe", 400), ("model:safe", 409)):
            request = self.body | {"model": model}
            self.assertEqual((await self.api.post("parallel/plan", json=request)).status_code, status)
        self.assertEqual(engine.gateway.measure.await_count, 1)
        self.model.assert_not_awaited()
        self.assertEqual((await self.api.post("parallel", json=self.body | {"review_model": "missing"})).status_code, 409)
        self.assertFalse(await self.get("parallel"))

    async def test_auto_retry_only_failed_test_and_fresh_approval(self):
        self.body.update(auto_retry=True, max_retries=1, max_reworks=0)
        self.changes["two"] = "RIGHT = 0", "RIGHT = 0 # fails"
        await self.create()
        a, b = (await self.wait("waiting"))["tasks"]
        await self.finish(a)
        edit = await self.run_view(b)
        self.changes["two"] = "RIGHT = 0", "RIGHT = 2"
        await self.finish(b)
        group = await self.wait("waiting")
        kept, fresh = group["tasks"]
        self.assertEqual(kept["run_id"], a["run_id"])
        self.assertNotEqual(fresh["run_id"], b["run_id"])
        self.assertTrue(fresh["history"][0]["automatic"])
        previous = self.store.last(fresh["run_id"], "parallel_context")["previous_attempt"]
        self.assertTrue(previous["automatic"])
        self.assertEqual(previous["analysis"]["test"]["error"], "tests_failed")
        self.assertEqual(group["retries_left"], 0)
        self.assertNotEqual((await self.run_view(fresh))["pending"]["fingerprint"], edit["pending"]["fingerprint"])
        await self.finish(fresh)
        await self.wait("ready_to_merge")

    async def test_adaptive_recovery_escalates_identical_failures_and_stops_before_budget(self):
        self.body.update(auto_retry=True, max_retries=4, max_reworks=0)
        (self.root / "test_pair.py").write_bytes(
            b"import unittest\nfrom pair import RIGHT\nclass P(unittest.TestCase):\n"
            b"    def test_right(self): self.assertEqual(RIGHT % 4, 0)\n")
        self.changes["two"] = "RIGHT = 0", "RIGHT = 1"
        group = await self.create()
        a, b = (await self.wait("waiting"))["tasks"]
        await self.finish(a)
        app = self.api._transport.app.state
        dispatch = app.parallel.dispatch
        # The final review committed but the process did not run the finish callback.
        with patch.object(dispatch, "on_finish", None):
            await self.finish(b)
        gap = await self.wait("paused")
        self.assertEqual(gap["retries_left"], 4)
        self.changes["two"] = "RIGHT = 0", "RIGHT = 2"
        app.parallel = Parallel(dispatch)
        with patch.object(dispatch, "schedule"):
            self.assertEqual(app.parallel.recover(group["id"]), 1)
            self.assertEqual(app.parallel.recover(group["id"]), 0)
        # The next worker has a durable run but has not started yet.
        app.parallel = Parallel(dispatch)
        await self.post(self.path + "/resume")
        for n, mode in enumerate(("correct", "trace"), 1):
            snapshot = await self.wait("waiting")
            one, member = snapshot["tasks"]
            self.assertEqual(one["run_id"], a["run_id"])
            self.assertEqual(member["text"], "right")
            self.assertEqual((member["attempt"], snapshot["retries_left"]), (n + 1, 4 - n))
            strategy = member["strategy"]
            self.assertEqual((strategy["mode"], strategy["streak"]), (mode, n))
            self.assertEqual(member["history"][-1]["strategy"], strategy)
            self.assertIn(strategy["label"], (await self.run_view(member))["text"])
            previous = self.store.last(member["run_id"], "parallel_context")["previous_attempt"]
            self.assertEqual(previous["strategy"], strategy)
            edits = [a["edits"][0] for a in previous["failed_attempts"]]
            self.assertEqual([e["baseline"] for e in edits], ["RIGHT = 0\n"] * n)
            self.assertEqual([e["failed"] for e in edits], [f"RIGHT = {i+1}\n" for i in range(n)])
            self.changes["two"] = "RIGHT = 0", "RIGHT = 3"
            await self.finish(member)
        stopped = await self.wait("blocked")
        task = stopped["tasks"][1]
        self.assertEqual((stopped["revision"], stopped["retries_left"]), (2, 2))
        self.assertEqual((task["strategy"]["mode"], task["strategy"]["streak"]), ("stop", 3))
        self.assertIn("拆解", task["strategy"]["reason"])
        self.assertTrue(task["can_decompose"])
        self.assertEqual(len({t["analysis"]["cause"]["key"] for t in [*task["history"], task]}), 1)
        app.parallel = Parallel(dispatch)
        self.assertEqual(app.parallel.recover(group["id"]), 0)
        self.assertEqual((await self.api.post(self.path + "/resume", json={})).status_code, 409)
        self.assertEqual((await self.post("parallel", self.body))["tasks"][1], task)
        self.changes["two"] = "RIGHT = 0", "RIGHT = 4"
        await self.post(self.path + "/retry", {"task": "two", "run_id": task["run_id"], "text": "manual"})
        fresh = (await self.wait("waiting"))["tasks"][1]
        self.assertIsNone(fresh["strategy"])
        self.assertEqual(fresh["history"][-1]["strategy"], task["strategy"])
        self.assertEqual((await self.run_view(fresh))["text"], "manual")
        await self.finish(fresh)
        self.assertEqual((await self.wait("ready_to_merge"))["retries_left"], 1)
        await self.post(self.path + "/discard")

    async def test_two_pending_automatic_retries_compete_for_last_shared_slot(self):
        self.body.update(auto_retry=True, max_retries=1, max_reworks=0)
        self.changes = {k: (old, old + " # bad") for k, (old, _) in self.changes.items()}
        await self.create()
        tasks = (await self.wait("waiting"))["tasks"]
        dispatch = self.api._transport.app.state.parallel.dispatch
        with patch.object(dispatch, "on_finish", None):
            await asyncio.gather(*(self.finish(t) for t in tasks))
        await self.wait("paused")
        await self.post(self.path + "/resume")
        group = await self.wait("waiting")
        first, second = group["tasks"]
        self.assertEqual((group["revision"], group["retries_left"]), (1, 0))
        self.assertEqual(len(first["history"]), 1)
        self.assertEqual(second["run_id"], tasks[1]["run_id"])
        self.assertEqual(second["strategy"]["mode"], "stop")
        await self.finish(first)
        self.assertEqual((await self.wait("blocked"))["revision"], 1)
        await self.post(self.path + "/discard")

    async def test_live_amendment_idempotent_rewire_and_preserve_approval(self):
        self.body["tasks"][1]["depends_on"] = ["one"]
        self.changes["three"] = ("LEFT = 1", "LEFT = 3")
        initial = await self.create()
        occupied = f"pa_{initial['id']}_three"
        prior, _ = self.store.create(occupied, initial["id"], "existing chat", "role:main")
        with self.store.db:
            self.store.state(prior, "completed")
        one, two = (await self.wait("waiting"))["tasks"]
        self.assertFalse(one["can_rewire"])
        self.assertTrue(two["can_rewire"])
        old = (await self.run_view(one))["pending"]
        change = {"message_id": "add3", "revision": 0, "dependencies": {"two": ["three"]},
                  "add": [{"id": "three", "text": "replace left", "depends_on": ["one"]}]}
        route = self.path + "/revise"
        for deps in ({"one": []}, {"two": ["two"]}, {"missing": []}, {"two": ["absent"]}):
            self.assertEqual((await self.api.post(route, json=change | {"dependencies": deps})).status_code, 409)
        first, second = await asyncio.gather(self.post(route, change), self.post(route, change))
        self.assertEqual(first["revision"], second["revision"])
        self.assertEqual(first["amendments"][0]["before"], {"two": ["one"]})
        self.assertEqual(first["revision"], 1)
        self.assertEqual([t["id"] for t in first["tasks"]], ["one", "three", "two"])
        self.assertEqual((await self.run_view(one))["pending"], old)
        self.assertEqual((await self.api.post(route, json=change | {"message_id": "stale"})).status_code, 409)
        self.assertEqual((await self.api.post(route, json=change | {"dependencies": {}})).status_code, 409)
        await self.finish(one)
        three = (await self.wait("waiting"))["tasks"][1]
        self.assertNotEqual(three["session"], occupied)
        await self.finish(three)
        last = (await self.wait("waiting"))["tasks"][2]
        run = await self.run_view(last)
        self.assertEqual((Path(run["isolation"]["workspace"]) / "pair.py").read_bytes(), b"LEFT = 3\nRIGHT = 0\n")
        await self.finish(last)
        self.assertEqual((await self.wait("ready_to_merge"))["revision"], 1)
        self.assertEqual((await self.post("parallel", self.body))["tasks"][2]["run_id"], last["run_id"])
        await self.post(self.path + "/discard")

    async def test_rewire_rechecks_claim_after_catalog_await(self):
        self.body["tasks"][1]["depends_on"] = ["one"]
        await self.create()
        one, _ = (await self.wait("waiting"))["tasks"]
        started, release = asyncio.Event(), asyncio.Event()

        async def catalog(name):
            started.set()
            await release.wait()
            return {"worker": {"tools": True}}

        self.api._transport.app.state.engine.gateway.info = catalog
        payload = {"revision": 0, "message_id": "race", "dependencies": {"two": ["new"]},
                   "add": [{"id": "new", "text": "other", "model": "worker"}]}
        future = asyncio.create_task(self.api.post(self.path + "/revise", json=payload))
        await asyncio.wait_for(started.wait(), timeout=5)
        try:
            await self.finish(one)
            two = (await self.wait("waiting"))["tasks"][1]
        finally:
            release.set()
        self.assertEqual((await future).status_code, 409)
        latest = await self.get(self.path)
        self.assertEqual(latest["revision"], 0)
        self.assertEqual(latest["tasks"][1]["run_id"], two["run_id"])
        await self.post(self.path + "/cancel")
        await self.post(self.path + "/discard")

    async def test_repair_preview_evidence_staleness_confirmation_and_restart(self):
        self.body.update(max_retries=1, max_reworks=0)
        self.changes["two"] = "RIGHT = 0", "RIGHT = 0 # intentionally fails"
        await self.create()
        one, two = (await self.wait("waiting"))["tasks"]
        await self.finish(one)
        await self.finish(two)
        await self.wait("blocked")
        failed_tree = Path((await self.run_view(two))["isolation"]["workspace"])
        (failed_tree / "other.py").write_text("unrecorded_marker = 123\n", encoding="utf-8")
        state = self.api._transport.app.state
        state.engine.gateway.info = AsyncMock(return_value={"planner": {"tools": False}})
        payload = {"message_id": "fix", "task": "two", "run_id": two["run_id"], "model": "planner"}
        route = self.path + "/repair"
        msg, _, _ = say(encode({"text": "fix right", "reason": "failed assertion", "depends_on": ["one"],
                                "model": "forbidden", "review_model": "forbidden"}))
        self.model.reset_mock()
        self.model.side_effect = [(msg, "planner", None), (msg, "planner", None)]
        a, b = await asyncio.gather(self.post(route, payload), self.post(route, payload))
        self.assertEqual(a, b)
        self.model.assert_awaited_once()
        self.assertEqual(self.model.await_args.args[1], "model:planner")
        self.assertFalse(self.model.await_args.kwargs["tools"])
        evidence = json.loads(self.model.await_args.args[2][-1]["content"])
        self.assertEqual(evidence["analysis"]["test"]["exit_code"], 1)
        self.assertEqual(evidence["previous_edits"], [{
            "path": "pair.py", "line": 2, "baseline": "RIGHT = 0\n", "failed": "RIGHT = 0 # intentionally fails\n"}])
        self.assertNotIn("unrecorded_marker", str(evidence))
        self.assertIn("read_file", a["text"])
        self.assertIn("本次实读内容", a["text"])
        self.assertTrue(a["text"].endswith("fix right"))
        self.assertEqual(a["planner_model"], "planner")
        self.assertNotIn("model", a)
        self.assertEqual((await self.get(self.path))["retries_left"], 1)
        await self.post(self.path + "/revise", {"message_id": "third", "revision": 0, "add": [
            {"id": "third", "text": "check", "depends_on": ["two"]}]})
        confirm = {k: a[k] for k in ("task", "run_id", "repair_id")}
        self.assertEqual((await self.api.post(self.path + "/retry", json=confirm)).status_code, 409)
        (failed_tree / "pair.py").write_text("not_the_recorded_version = 1\n", encoding="utf-8")
        fresh = await self.post(route, payload | {"message_id": "fix-again"})
        self.assertEqual(json.loads(self.model.await_args.args[2][-1]["content"])["previous_edits"], [])
        self.assertEqual(fresh["revision"], 1)
        confirm.update(repair_id=fresh["repair_id"], text="right fixed, per owner")
        self.model.side_effect = self.generate
        self.changes["two"] = "RIGHT = 0", "RIGHT = 2"
        with patch.object(state.parallel, "tick"):
            x, y = await asyncio.gather(*(self.post(self.path + "/retry", confirm) for _ in range(2)))
        self.assertEqual((x["revision"], y["revision"], y["retries_left"]), (2, 2, 0))
        state.parallel = Parallel(state.parallel.dispatch)
        self.assertEqual(await self.post(route, payload), a)
        self.assertEqual((await self.post(self.path + "/retry", confirm))["revision"], 2)
        self.assertEqual((await self.api.post(self.path + "/retry", json=confirm | {"text": "fork"})).status_code, 409)
        await self.post(self.path + "/resume")
        ready = await self.wait("waiting")
        kept, task, last = ready["tasks"]
        self.assertEqual(kept["run_id"], one["run_id"])
        self.assertIsNone(last["run_id"])
        self.assertEqual(task["text"], confirm["text"])
        self.assertEqual(task["depends_on"], ["one"])
        new_tree = Path((await self.run_view(task))["isolation"]["workspace"])
        self.assertEqual((new_tree / "pair.py").read_bytes(), b"LEFT = 1\nRIGHT = 0\n")
        self.assertEqual(task["history"][0]["repair_id"], fresh["repair_id"])
        self.assertEqual((await self.run_view(task))["selector"], "role:code")
        self.assertEqual(ready["repairs"], [fresh, a])
        self.assertEqual(self.store.last(task["run_id"], "parallel_context")["previous_attempt"]["repair_id"],
                         fresh["repair_id"])
        await self.post(self.path + "/cancel")
        await self.post(self.path + "/discard")

    async def test_audit_model_allowlist_and_retry(self):
        engine = self.api._transport.app.state.engine
        catalog = {"judge": {"tools": False}, "auditor": {"tools": False}}
        engine.gateway.info = AsyncMock(return_value=catalog)
        self.assertEqual((await self.api.post("parallel", json=self.body | {"audit_model": "auditor"})).status_code, 409)
        self.body["review_model"] = "judge"
        for alias in ("model:judge", "missing"):
            self.assertEqual((await self.api.post("parallel", json=self.body | {"audit_model": alias})).status_code, 409)
        self.body["audit_model"] = "auditor"
        group = await self.create()
        one, _ = (await self.wait("waiting"))["tasks"]
        self.assertEqual(self.store.last(one["run_id"], "parallel")["audit_model"], "auditor")
        self.assertEqual(Parallel.link(group, None)["audit_model"], "auditor")
        await self.vote(await self.run_view(one), False)
        catalog.pop("auditor")
        self.assertEqual((await self.api.post(self.path + "/retry", json={"task": "one"})).status_code, 409)
        await self.post(self.path + "/cancel")
        await self.post(self.path + "/discard")

    async def failed_branch(self, slots=2):
        self.body.update(concurrency=slots, max_retries=2, max_reworks=0)
        self.body["tasks"][1].update(model="worker", depends_on=["one"])
        self.body["tasks"].append({"id": "total", "text": "total", "depends_on": ["one", "two"]})
        self.changes.update(two=("RIGHT = 0", "RIGHT = -1"), x=("LEFT = 1", "LEFT = 3"),
                            y=("RIGHT = 0", "RIGHT = 2"), total=("LEFT = 3", "LEFT = 5"))
        (self.root / "test_pair.py").write_bytes(
            b"import unittest\nfrom pair import RIGHT\nclass P(unittest.TestCase):\n"
            b"    def test_right(self): self.assertGreaterEqual(RIGHT, 0)\n")
        self.api._transport.app.state.engine.gateway.info = AsyncMock(return_value={
            "planner": {"tools": False}, "worker": {"tools": True}, "replacement": {"tools": True}})
        await self.create()
        first = (await self.wait("waiting"))["tasks"][0]
        await self.finish(first)
        second = (await self.wait("waiting"))["tasks"][1]
        old = await self.run_view(second)
        await self.finish(second)
        group = await self.wait("blocked")
        self.assertTrue(group["tasks"][1]["can_decompose"])
        return first, old

    async def preview_split(self, run, message_id="split"):
        proposal = {"reason": "right failed its check", "tasks": [
            {"id": "x", "text": "fix left", "model": "unauthorized"},
            {"id": "y", "text": "fix right", "depends_on": []}]}
        msg, _, _ = say(encode(proposal))
        self.model.reset_mock()
        self.model.side_effect = [(msg, "planner", None)]
        data = {"task": "two", "run_id": run["id"], "message_id": message_id, "model": "planner"}
        route = self.path + "/decompose"
        plan, same = await asyncio.gather(self.post(route, data), self.post(route, data))
        self.assertEqual(plan, same)
        self.model.assert_awaited_once()
        self.assertFalse(self.model.await_args.kwargs["tools"])
        self.assertEqual(self.model.await_args.args[1], "model:planner")
        self.assertEqual([t["model"] for t in plan["tasks"]], ["worker", "worker"])
        self.assertEqual((plan["inherits"], plan["downstream"]), (["one"], ["total"]))
        self.assertEqual((await self.get(self.path))["decomposition_previews"][0], plan)
        self.model.side_effect = self.generate
        return plan

    async def test_decompose_parallel_duplicate_confirmation_restart_and_merge(self):
        first, old = await self.failed_branch()
        plan = await self.preview_split(old)
        self.assertEqual(plan["analysis"]["test"]["exit_code"], 1)
        self.assertEqual(plan["previous_edits"][0]["baseline"], "RIGHT = 0\n")
        self.assertEqual(plan["previous_edits"][0]["failed"], "RIGHT = -1\n")
        self.assertEqual((plan["max_tasks"], plan["retries_left"]), (4, 2))
        tasks = plan["tasks"]
        decision = {k: plan[k] for k in ("decomposition_id", "task", "run_id")}
        route = self.path + "/retry"
        for bad in ([tasks[0]], [tasks[0], tasks[1] | {"id": "one"}],
                    [tasks[0] | {"depends_on": ["y"]}, tasks[1] | {"depends_on": ["x"]}],
                    [tasks[0] | {"depends_on": ["one"]}, tasks[1]],
                    [tasks[0], tasks[1] | {"model": "planner"}]):
            self.assertEqual((await self.api.post(route, json=decision | {"tasks": bad})).status_code, 409)
        self.assertEqual((await self.get(self.path))["revision"], 0)
        decision["tasks"] = [tasks[0] | {"text": "owner edited", "model": "replacement"}, tasks[1]]
        state = self.api._transport.app.state
        with patch.object(state.parallel, "tick"):
            a, b = await asyncio.gather(self.post(route, decision), self.post(route, decision))
        self.assertEqual((a["revision"], b["revision"], b["retries_left"]), (1, 1, 1))
        self.assertEqual(a["state"], "paused")
        state.parallel = Parallel(state.parallel.dispatch)
        self.assertEqual((await self.post(route, decision))["revision"], 1)
        self.assertEqual((await self.api.post(route, json=decision | {"tasks": tasks})).status_code, 409)
        await self.post(self.path + "/resume")
        group = await self.wait("waiting")
        one, x, y, last = group["tasks"]
        self.assertEqual(one["run_id"], first["run_id"])
        self.assertEqual((x["text"], x["model"]), ("owner edited", "replacement"))
        self.assertEqual((x["depends_on"], y["depends_on"]), (["one"], ["one"]))
        self.assertEqual(last["depends_on"], ["one", "x", "y"])
        self.assertIsNone(last["run_id"])
        record, = group["decompositions"]
        self.assertEqual(record["original"]["run_id"], old["id"])
        self.assertEqual(record["leaves"], ["x", "y"])
        for task in (x, y):
            run = await self.run_view(task)
            self.assertEqual(task["decomposed_from"], "two")
            self.assertEqual((Path(run["isolation"]["workspace"]) / "pair.py").read_bytes(), b"LEFT = 1\nRIGHT = 0\n")
            self.assertEqual(self.store.last(run["id"], "parallel_context")["previous_attempt"]["run_id"], old["id"])
            url = f"runs/{run['id']}/approvals/{run['pending']['id']}"
            response = await self.api.post(url, json={"allow": True, "fingerprint": old["pending"]["fingerprint"]})
            self.assertEqual(response.status_code, 409)
        await self.finish(x)
        self.assertIsNone((await self.get(self.path))["tasks"][-1]["run_id"])
        await self.finish(y)
        total = (await self.wait("waiting"))["tasks"][-1]
        run = await self.run_view(total)
        self.assertEqual((Path(run["isolation"]["workspace"]) / "pair.py").read_bytes(), b"LEFT = 3\nRIGHT = 2\n")
        await self.finish(total)
        done = await self.wait("ready_to_merge")
        self.assertEqual(done["quality"]["runs"], 5)
        diff = (await self.get(self.path + "/diff"))["files"][0]["diff"]
        self.assertIn("LEFT = 5", diff)
        self.assertNotIn("RIGHT = -1", diff)
        self.assertEqual((await self.post("parallel", self.body))["revision"], 1)
        await self.post(self.path + "/discard")
        self.assertFalse(list(state.parallel.isolation.home.iterdir()))

    async def test_decompose_serial_history_shared_limit_and_stale_preview(self):
        first, old = await self.failed_branch(slots=1)
        stale = await self.preview_split(old)
        route = self.path + "/retry"
        await self.post(route, {"task": "two", "run_id": old["id"]})
        again = await self.run_view((await self.wait("waiting"))["tasks"][1])
        await self.finish((await self.get(self.path))["tasks"][1])
        await self.wait("blocked")
        self.assertEqual((await self.api.post(route, json=stale)).status_code, 409)
        plan = await self.preview_split(again, "again")
        self.assertEqual(plan["retries_left"], 1)
        plan["tasks"][1]["depends_on"] = ["x"]
        await self.post(route, plan)
        group = await self.wait("waiting")
        self.assertEqual(group["retries_left"], 0)
        self.assertEqual(group["decompositions"][0]["original"]["history"][0]["run_id"], old["id"])
        one, x, y, last = group["tasks"]
        self.assertEqual(one["run_id"], first["run_id"])
        self.assertIsNone(y["run_id"])
        self.assertEqual(y["depends_on"], ["x"])
        self.assertEqual(last["depends_on"], ["one", "y"])
        payload = {"message_id": "reuse", "revision": 2, "add": [{"id": "two", "text": "invalid reuse"}]}
        self.assertEqual((await self.api.post(self.path + "/revise", json=payload)).status_code, 409)
        state = self.api._transport.app.state
        state.parallel = Parallel(state.parallel.dispatch)
        resumed = await self.post(self.path + "/resume")
        self.assertEqual(resumed["tasks"][1]["run_id"], x["run_id"])
        await self.finish(x)
        new = (await self.wait("waiting"))["tasks"][2]
        self.assertEqual((Path((await self.run_view(new))["isolation"]["workspace"]) / "pair.py").read_bytes(),
                         b"LEFT = 3\nRIGHT = 0\n")
        await self.vote(await self.run_view(new), False)
        stopped = await self.wait("blocked")
        self.assertFalse(stopped["tasks"][2]["can_decompose"])
        self.assertEqual(stopped["quality"]["runs"], 5)
        await self.post(self.path + "/discard")
        self.assertFalse(list(state.parallel.isolation.home.iterdir()))

    async def test_decompose_full_group_never_invokes_model(self):
        self.body["tasks"][1]["depends_on"] = ["one"]
        self.body["tasks"].extend({"id": str(i), "text": "later", "depends_on": ["two"]} for i in range(4))
        await self.create()
        first = (await self.wait("waiting"))["tasks"][0]
        await self.vote(await self.run_view(first), False)
        group = await self.wait("blocked")
        self.assertEqual(group["decomposition_limit"], 0)
        self.assertFalse(group["tasks"][0]["can_decompose"])
        self.assertTrue(group["tasks"][0]["can_retry"])
        self.model.reset_mock()
        request = {"message_id": "full", "task": "one", "run_id": first["run_id"]}
        self.assertEqual((await self.api.post(self.path + "/decompose", json=request)).status_code, 409)
        self.model.assert_not_awaited()
        await self.post(self.path + "/discard")

    async def test_resume_prepares_existing_members_before_scheduling(self):
        self.body["concurrency"] = 1
        dispatch = self.api._transport.app.state.parallel.dispatch
        blocked = AsyncMock(side_effect=Conflict("checkpoint changed"))
        with patch.object(dispatch, "schedule"), patch.object(dispatch, "prepare_resume", blocked, create=True):
            group = await self.create()
            rid = group["tasks"][0]["run_id"]
            dispatch.schedule.reset_mock()
            for state in ("ready", "paused"):
                with self.store.db:
                    self.store.state(rid, state)
                self.assertEqual((await self.api.post(self.path + "/resume", json={})).status_code, 409)
                blocked.assert_awaited_with(rid)
                dispatch.schedule.assert_not_called()
                self.assertEqual(self.store.run(rid)["state"], state)
            self.assertEqual(blocked.await_count, 2)
        await self.post(self.path + "/cancel")
        await self.post(self.path + "/discard")

    async def test_auto_retry_never_reopens_denied_test(self):
        self.body.update(auto_retry=True, max_retries=1, max_reworks=0)
        await self.create()
        a, b = (await self.wait("waiting"))["tasks"]
        await self.finish(a)
        check = await self.vote(await self.run_view(b), True)
        await self.vote(check, False)
        group = await self.wait("blocked")
        self.assertEqual(group["retries_left"], 1)
        self.assertEqual(group["tasks"][1]["run_id"], b["run_id"])

    async def test_retry_reuses_only_passed_parent_new_approvals_and_cleanup(self):
        self.body.update(max_retries=1, max_reworks=0)
        self.changes["two"] = "RIGHT = 0", "RIGHT = 0 # intentionally fails"
        await self.create()
        a, b = (await self.wait("waiting"))["tasks"]
        await self.finish(a)
        old = await self.run_view(b)
        bad = await self.finish(b)
        self.assertEqual(bad["review"]["verdict"], "changes_requested")
        failed = (await self.wait("blocked"))["tasks"][1]
        self.assertTrue(failed["can_retry"])
        self.assertEqual(failed["analysis"]["kind"], "test")
        self.changes["two"] = "RIGHT = 0", "RIGHT = 2"
        retry = {"task": b["id"], "run_id": b["run_id"], "depends_on": [a["id"]], "text": "fix the right hand"}
        self.assertEqual((await self.api.post(self.path + "/retry", json={"task": a["id"]})).status_code, 409)
        results = await asyncio.gather(*(self.api.post(self.path + "/retry", json=retry) for _ in range(2)))
        self.assertEqual(sorted(r.status_code for r in results), [200, 409])
        self.assertEqual((await self.post("parallel", self.body))["id"], self.path.split("/")[-1])
        waiting = await self.wait("waiting")
        kept, fresh = waiting["tasks"]
        self.assertEqual(a["run_id"], kept["run_id"])
        self.assertEqual(fresh["history"][0]["run_id"], b["run_id"])
        self.assertEqual(fresh["history"][0]["text"], "right")
        self.assertEqual(fresh["history"][0]["depends_on"], [])
        self.assertEqual(fresh["attempt"], 2)
        self.assertEqual(waiting["retries_left"], 0)
        run = await self.run_view(fresh)
        self.assertNotEqual(run["id"], old["id"])
        self.assertNotEqual(run["pending"]["fingerprint"], old["pending"]["fingerprint"])
        context = self.store.last(run["id"], "parallel_context")
        self.assertEqual(context["previous_attempt"]["run_id"], b["run_id"])
        self.assertEqual(context["previous_attempt"]["analysis"]["kind"], "test")
        self.assertEqual((Path(run["isolation"]["workspace"]) / "pair.py").read_text(), "LEFT = 1\nRIGHT = 0\n")
        result = await self.api.post(f"runs/{run['id']}/approvals/{run['pending']['id']}",
                                     json={"fingerprint": old["pending"]["fingerprint"], "allow": True})
        self.assertEqual(result.status_code, 409)
        await self.finish(fresh)
        ready = await self.wait("ready_to_merge")
        self.assertEqual(ready["quality"]["runs"], 3)
        self.assertEqual(ready["quality"]["review_passed"], 2)
        await self.post(self.path + "/discard")
        self.assertFalse(list((self.root.parent / "isolations").iterdir()))

    async def test_queued_retry_dag_and_bounded_budget(self):
        self.body.update(max_retries=1, concurrency=1)
        await self.create()
        one, _ = (await self.wait("waiting"))["tasks"]
        await self.vote(await self.run_view(one), False)
        initial = await self.wait("waiting")
        self.assertTrue(initial["tasks"][0]["can_retry"])
        req = {"task": "one", "depends_on": ["one"]}
        self.assertEqual((await self.api.post(self.path + "/retry", json=req)).status_code, 409)
        current = await self.post(self.path + "/retry", req | {"depends_on": ["two"]})
        two, again = current["tasks"]
        self.assertEqual((again["id"], again["state"], again["run_id"]), ("one", "queued", None))
        await self.finish(two)
        still = (await self.wait("waiting"))["tasks"][1]
        await self.vote(await self.run_view(still), False)
        exhausted = await self.wait("blocked")
        self.assertFalse(exhausted["tasks"][1]["can_retry"])
        self.assertEqual((await self.api.post(self.path + "/retry", json={"task": "one"})).status_code, 409)
        await self.post(self.path + "/discard")

    async def test_unknown_is_never_retried(self):
        await self.create()
        one, _ = (await self.wait("waiting"))["tasks"]
        pending = self.store.pending(one["run_id"])
        with self.store.db:
            self.store.unknown(one["run_id"], pending["id"], "runner_receipt_lost")
        target = (await self.get(self.path))["tasks"][0]
        self.assertFalse(target["can_retry"])
        self.assertFalse(target["can_decompose"])
        request = {"message_id": "unknown", "task": "one", "run_id": one["run_id"]}
        self.assertEqual((await self.api.post(self.path + "/decompose", json=request)).status_code, 409)
        self.assertEqual(target["analysis"]["kind"], "unknown")
        self.assertEqual((await self.api.post(self.path + "/retry", json={"task": "one"})).status_code, 409)
        self.assertEqual((await self.get(self.path))["tasks"][0]["run_id"], one["run_id"])
        await self.post("runs/" + one["run_id"] + "/close", {"note": "checked manually"})
        self.assertEqual((await self.api.post(self.path + "/retry", json={"task": "one"})).status_code, 409)

    async def test_retry_survives_gap_before_schedule(self):
        self.body["tasks"][1]["depends_on"] = ["one"]
        await self.create()
        old, _ = (await self.wait("waiting"))["tasks"]
        await self.vote(await self.run_view(old), False)
        await self.wait("blocked")
        controller = self.api._transport.app.state.parallel
        with patch.object(controller, "tick"):
            queued = await self.post(self.path + "/retry", {"task": "one", "run_id": old["run_id"]})
        self.assertEqual(queued["tasks"][0]["state"], "queued")
        self.assertIsNone(queued["tasks"][0]["run_id"])
        await self.post(self.path + "/resume")
        current, _ = (await self.wait("waiting"))["tasks"]
        self.assertEqual(current["attempt"], 2)
        self.assertNotEqual(current["run_id"], old["run_id"])
        self.assertEqual(current["history"][0]["run_id"], old["run_id"])
        self.assertEqual((await self.api.post(self.path + "/retry", json={"task": "one", "run_id": old["run_id"]})).status_code, 409)
        await self.post(self.path + "/cancel")
        await self.post(self.path + "/discard")

    async def test_retry_restores_with_cancelled_sibling_and_revalidates_routes(self):
        catalog = {"judge": {"tools": False}, "worker": {"tools": True}}
        controller = self.api._transport.app.state.parallel
        controller.dispatch.engine.gateway.info = AsyncMock(return_value=catalog)
        self.body["review_model"] = "judge"
        self.body["tasks"][0]["model"] = "worker"
        await self.create()
        one, two = (await self.wait("waiting"))["tasks"]
        await self.post("runs/" + two["run_id"] + "/cancel")
        await self.vote(await self.run_view(one), False)
        self.assertEqual((await self.api.post(self.path + "/retry", json={"task": "two"})).status_code, 409)
        catalog.pop("judge")
        self.assertEqual((await self.api.post(self.path + "/retry", json={"task": "one"})).status_code, 409)
        catalog["judge"] = {"tools": False}
        with patch.object(controller, "tick"):
            group = await self.post(self.path + "/retry", {"task": "one", "model": ""})
        self.assertEqual(group["state"], "paused")
        await self.post(self.path + "/resume")
        first, second = (await self.wait("waiting"))["tasks"]
        self.assertEqual(first["history"][0]["model"], "worker")
        self.assertEqual((await self.run_view(first))["selector"], "role:code")
        self.assertEqual(second["run_id"], two["run_id"])
        await self.post(self.path + "/cancel")
        with self.store.db:
            self.store.db.execute("DELETE FROM events WHERE run_id=? AND kind='isolation'", (one["run_id"],))
        await self.post(self.path + "/discard")
        self.assertFalse(list(controller.isolation.home.iterdir()))

    async def test_disjoint_hunks_single_batch_publish(self):
        group = await self.staged()
        one, two = group["tasks"]
        for task in (one, two):
            for action in ("publish", "discard"):
                self.assertEqual((await self.api.post(f"runs/{task['run_id']}/{action}")).status_code, 409)
        preview = await self.get(self.path + "/diff")
        self.assertEqual(preview["conflicts"], [])
        self.assertEqual(preview["files"][0]["agents"], ["one", "two"])
        invalid = {"resolutions": {"pair.py": {"text": "not a conflict"}}}
        self.assertEqual((await self.api.post(self.path + "/integrate", json=invalid)).status_code, 409)
        edit = await self.integration()
        self.assertEqual((await self.api.post(self.path + "/integrate", json={})).status_code, 409)
        self.assertEqual(edit["pending"]["body"]["arguments"]["edits"][0]["new"], "LEFT = 1\nRIGHT = 2\n")
        test = await self.vote(edit, True)
        result = await self.vote(test, True)
        self.assertEqual(result["review"]["verdict"], "pass")
        self.assertEqual(len(await self.events(result, "test_result")), 1)
        self.assertEqual((await self.get("quality"))["reviewed"], 3)
        self.assertEqual((await self.get(self.path))["quality"]["reviewed"], 2)
        pub = await self.post("runs/" + result["id"] + "/publish")
        self.assertEqual((await self.api.post(self.path + "/discard", json={})).status_code, 409)
        await self.vote(pub, True)
        self.assertEqual(self.source.read_bytes(), b"LEFT = 1\nRIGHT = 2\n")
        self.assertEqual((await self.get(self.path))["state"], "published")
        self.assertEqual(await self.get(self.path + "/diff"), preview)
        await self.post(self.path + "/discard")
        self.assertFalse(list((self.root.parent / "isolations").iterdir()))

    async def test_same_line_requires_explicit_owner_and_recheck(self):
        self.changes["two"] = "LEFT = 0", "LEFT = 2"
        group = await self.staged()
        preview = await self.get(self.path + "/diff")
        self.assertEqual(preview["conflicts"], ["pair.py"])
        self.assertEqual(len(preview["files"][0]["variants"]), 2)
        for invalid in ({}, {"pair.py": "third"}, {"pair.py": "one", "unknown": "two"}):
            response = await self.api.post(self.path + "/integrate", json={"resolutions": invalid})
            self.assertEqual(response.status_code, 409)
        edit = await self.integration({"resolutions": {"pair.py": "two"}})
        self.assertIn("LEFT = 2", edit["pending"]["body"]["arguments"]["edits"][0]["new"])
        chosen = await self.run_view(group["tasks"][1])
        (Path(chosen["isolation"]["workspace"]) / "pair.py").write_bytes(b"left = 9\n")
        failed = await self.vote(edit, True)
        self.assertEqual(failed["review"]["verdict"], "changes_requested")
        self.assertEqual((await self.events(failed, "edit_rejected"))[0]["reason"], "integration_conflict")
        self.assertFalse(await self.events(failed, "test_started"))
        self.assertEqual(self.source.read_bytes(), b"LEFT = 0\nRIGHT = 0\n")

    async def test_integration_rechecks_unedited_target_files(self):
        group = await self.staged()
        isolation = self.api._transport.app.state.parallel.isolation
        test_file = isolation.workspace(group["id"]) / "test_pair.py"
        original = test_file.read_bytes()
        test_file.write_bytes(b"# altered suite\n")
        self.assertEqual((await self.api.post(self.path + "/integrate", json={})).status_code, 409)
        test_file.write_bytes(original)
        edit = await self.integration()
        test_file.write_bytes(b"# changed after approval requested\n")
        rejected = await self.vote(edit, True)
        self.assertEqual((await self.events(rejected, "edit_rejected"))[0]["reason"], "integration_conflict")
        self.assertFalse(await self.events(rejected, "test_started"))
        self.assertEqual((test_file.parent / "pair.py").read_bytes(), self.source.read_bytes())

    async def test_manual_resolution_binds_all_three_versions_then_tests_and_reviews(self):
        self.changes["two"] = "LEFT = 0", "LEFT = 2"
        await self.staged()
        detail, = (await self.get(self.path + "/diff"))["files"]
        original = self.source.read_bytes()
        self.assertEqual((detail["base_text"], detail["base_sha256"]), (original.decode(), sha(original)))
        variants = {v["agent"]: v["sha256"] for v in detail["variants"]}
        self.assertEqual(variants, {v["agent"]: sha(v["text"].encode()) for v in detail["variants"]})
        text = "LEFT = 3  # 人工合并\nRIGHT = 0\n"
        manual = {"text": text, "base_sha256": sha(original), "variants_sha256": variants}
        for invalid in ({"base_sha256": "new"}, {"variants_sha256": {"one": variants["one"]}},
                        {"variants_sha256": variants | {"two": "stale"}}, {"text": "bad\0text"}, {"extra": True}):
            body = {"resolutions": {"pair.py": manual | invalid}}
            self.assertEqual((await self.api.post(self.path + "/integrate", json=body)).status_code, 409)
        edit = await self.integration({"resolutions": {"pair.py": manual}})
        body = edit["pending"]["body"]
        self.assertEqual(body["arguments"]["edits"][0]["new"], text)
        self.assertEqual(body["binding"]["resolutions"]["pair.py"],
                         {"merged_sha256": sha(text.encode()), "base_sha256": sha(original), "variants_sha256": variants})
        test = await self.vote(edit, True)
        self.assertEqual(test["pending"]["body"]["name"], "bg_start")
        result = await self.vote(test, True)
        self.assertEqual(result["review"]["verdict"], "pass")
        self.assertEqual((Path(edit["isolation"]["workspace"]) / "pair.py").read_bytes(), text.encode())
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual((await self.get(self.path + "/diff"))["files"][0]["resolution"], manual)
        await self.post(self.path + "/discard")

    async def test_dependency_inherits_previous_file_and_changes_again(self):
        self.body["tasks"][1]["depends_on"] = ["one"]
        self.changes["two"] = "LEFT = 1", "LEFT = 2"
        await self.create()
        one, later = (await self.wait("waiting"))["tasks"]
        self.assertIsNone(later["run_id"])
        await self.finish(one)
        later = (await self.wait("waiting"))["tasks"][1]
        member = await self.run_view(later)
        self.assertEqual((Path(member["isolation"]["workspace"]) / "pair.py").read_bytes(), b"LEFT = 1\nRIGHT = 0\n")
        await self.finish(later)
        await self.wait("ready_to_merge")
        self.assertIn("+LEFT = 1", self.review_data["parallel_context"]["inherited_diff"])
        self.assertNotIn("+LEFT = 1", self.review_data["diff"])
        preview = await self.get(self.path + "/diff")
        self.assertEqual(preview["conflicts"], [])
        self.assertIn("+LEFT = 2", preview["files"][0]["diff"])
        self.assertNotIn("+LEFT = 1", preview["files"][0]["diff"])

    def allow_revert(self):
        (self.root / "test_pair.py").write_bytes(
            b"import unittest\nfrom pair import LEFT, RIGHT\nclass P(unittest.TestCase):\n"
            b"    def test_pair(self): self.assertIn((LEFT, RIGHT), [(1, 0), (1, 2), (0, 0), (0, 2)])\n")
        self.body["tasks"][1]["depends_on"] = ["one"]

    async def test_full_revert_has_no_integration(self):
        self.allow_revert()
        self.changes["two"] = "LEFT = 1", "LEFT = 0"
        await self.create()
        await self.finish((await self.wait("waiting"))["tasks"][0])
        await self.finish((await self.wait("waiting"))["tasks"][1])
        group = await self.wait("reviewed")
        self.assertIsNone(group["integration"])
        self.assertEqual((await self.api.post(self.path + "/integrate", json={})).status_code, 409)

    async def test_sibling_revert_uses_inherited_baseline(self):
        self.allow_revert()
        self.body["tasks"].append({"id": "undo", "text": "undo left", "depends_on": ["one"]})
        self.changes["undo"] = "LEFT = 1", "LEFT = 0"
        await self.create()
        await self.finish((await self.wait("waiting"))["tasks"][0])
        siblings = (await self.wait("waiting"))["tasks"][1:]
        await asyncio.gather(*(self.finish(task) for task in siblings))
        await self.wait("ready_to_merge")
        edit = await self.integration()
        self.assertEqual(edit["pending"]["body"]["arguments"]["edits"][0]["new"], "LEFT = 0\nRIGHT = 2\n")

    async def test_declined_prerequisite_stops_dependents(self):
        self.body["tasks"][1]["depends_on"] = ["one"]
        await self.create()
        first, _ = (await self.wait("waiting"))["tasks"]
        await self.vote(await self.run_view(first), False)
        group = await self.wait("blocked")
        self.assertIsNone(group["tasks"][1]["run_id"])
        self.assertEqual(group["tasks"][1]["state"], "blocked")
        self.assertEqual((await self.api.post(self.path + "/integrate", json={})).status_code, 409)
        await self.post(self.path + "/discard")

    async def test_cancel_rolls_back_on_interruption(self):
        await self.create()
        group = await self.wait("waiting")
        first, second = group["tasks"]
        self.store.db.execute(f"""CREATE TEMP TRIGGER fail_cancel BEFORE UPDATE OF state ON runs
            WHEN NEW.id='{second["run_id"]}' AND NEW.state='cancelled' BEGIN SELECT RAISE(ABORT,'stop'); END""")
        import sqlite3
        with self.assertRaises(sqlite3.IntegrityError):
            await self.api.post(self.path + "/cancel")
        self.assertEqual((await self.get(self.path))["state"], "waiting")
        self.assertEqual((await self.run_view(first))["pending"]["body"]["name"], "edit_files")
        self.store.db.execute("DROP TRIGGER fail_cancel")
        await self.post(self.path + "/cancel")
        # Simulate a stop after the final directory removal but before the group receipt.
        self.api._transport.app.state.parallel.isolation.discard(group["id"])
        self.assertEqual((await self.post(self.path + "/discard"))["state"], "discarded")

    async def test_slot_cap_cancel_and_stale_approval(self):
        self.body["concurrency"] = 1
        await self.create()
        first, later = (await self.wait("waiting"))["tasks"]
        self.assertFalse(later["run_id"])
        edit = await self.run_view(first)
        group = await self.post(self.path + "/cancel")
        self.assertEqual(group["state"], "cancelled")
        pending = edit["pending"]
        response = await self.api.post(f"runs/{edit['id']}/approvals/{pending['id']}",
                                       json={"fingerprint": pending["fingerprint"], "allow": True})
        self.assertEqual(response.status_code, 409)
        self.assertEqual((await self.post(self.path + "/discard"))["state"], "discarded")
        self.assertEqual((await self.get("quality"))["cancelled"], 1)
