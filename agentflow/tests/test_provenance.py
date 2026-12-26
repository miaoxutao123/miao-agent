"""Offline proof checks and a real Git + Runner workflow with a deliberately wrong planner narrative."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, AsyncMock

from miao import provenance
from miao.isolation import sha
from miao.parallel import Parallel
from miao.store import Conflict
import test_parallel as base
import test_parallel_autonomy as autonomy
import test_coding as coding


class Evidence(unittest.TestCase):
    def test_equality_arguments_order_and_message_are_independent(self):
        code = "from source import ACTUAL as value, NOTE\nself.assertEqual(42, value, NOTE)"
        self.assertEqual(provenance.assertion(code, 2), {("source.py", "ACTUAL")})
        self.assertFalse(provenance.assertion(code.replace("assertEqual(42, ", "assertTrue(")
                                               .replace("value, NOTE)", "True, NOTE)"), 2))

    def test_shadowed_import_is_not_a_dependency(self):
        for body in ("def value(): return 2\nassert value() == 4",
                     "def test():\n from other import value\n assert value == 2",
                     "import other as value\nassert value.enabled"):
            code = "from source import value\n" + body
            with self.subTest(body=body):
                self.assertFalse(provenance.assertion(code, len(code.splitlines())))

    def test_ambiguous_binding_is_not_a_file_link(self):
        condition = "from other import RATE\nassert RATE == 10"
        self.assertFalse(provenance.assertion("from source import RATE\n" + condition, 3))
        self.assertFalse(provenance.assertion("from source import RATE\ndef f(RATE): assert RATE == 10", 2))
        self.assertIsNone(provenance.definitions("RATE=4\nRATE=5")["RATE"])

    def test_trace_ignores_messages_unsupported_or_changed_sources_and_ambiguous_writers(self):
        with tempfile.TemporaryDirectory() as work:
            isolation = Mock()
            isolation.workspace.return_value = Path(work)
            isolation._manifest.return_value = None, {"files": {"test_price.py": "hash"}}
            test = b"from rate import TAX as tax, NOTE\nassert tax == 5, NOTE\n"
            isolation.baseline.side_effect = lambda rid, path: test if path == "test_price.py" else b"TAX=3\nNOTE=0"
            edit = {"path": "rate.py", "old": "TAX=3\nNOTE=0", "new": "TAX=5\nNOTE=1"}
            isolation.edits.return_value = [edit]
            text = f'FAIL: test_tax (test_price.T.test_tax)\n  File "{work}/test_price.py", line 2, in test_tax\n'
            source = "a", "A", {"rate.py": "hash"}

            def trace(sources, log=text, changed=None):
                return provenance.trace(isolation, "g", "failed", log, changed or {}, sources)

            evidence = trace([source])
            self.assertEqual(evidence["test"], "test_price.T.test_tax")
            self.assertEqual([v["symbol"] for v in evidence["inputs"]], ["TAX"])
            self.assertIsNone(trace([source], text.replace(work, "/unrelated")))
            self.assertIsNone(trace([source], changed={"test_price.py": "edited"}))
            self.assertIsNone(trace([source], changed=source[2]))
            self.assertIsNone(trace([("b", "B", {"other.py": "hash"})]))
            with self.assertRaisesRegex(Conflict, "多个"):
                trace([source, ("b", "B", source[2])])
            edit["new"] = "TAX=3 # no change\nNOTE=7"
            self.assertIsNone(trace([source]))
            test = b"from rate import TAX\nTAX=1\nassert TAX == 42\n"
            self.assertIsNone(trace([source], text.replace("line 2", "line 3")))

    def test_downstream_source_already_carries_the_ancestor(self):
        links = [{"task": "a"}, {"task": "b"}, {"task": "c"}]
        ancestry = {"a": set(), "b": {"a"}, "other": set(), "c": set()}
        self.assertEqual(provenance.minimal(links, ancestry), ["b", "c"])

    def test_only_matching_full_success_can_verify(self):
        store = Mock()
        action = {"task": "bad", "revision": 3, "children": [], "reason": "repaired",
                  "proof": {"test_path": "test_api.py", "test": "T.test_case", "cause_key": "case",
                            "inputs": [{"path": "base.py", "symbol": "V", "task": "prep", "sha256": "v1"}]}}
        task = {"state": "waiting", "run_id": "r", "verdict": None, "files": [], "analysis": None}
        context = {"recovery_revision": 3, "recovery_inputs": {"base.py": "v1"}}
        check = {"scope": "targeted", "state": "succeeded", "exit_code": 0}
        store.last.side_effect = lambda rid, kind: context if kind == "parallel_context" else check

        def status():
            return provenance.verification(store, action, {"bad": task})["status"]

        self.assertEqual(status(), "pending")
        task.update(state="completed", verdict="pass")
        self.assertEqual(status(), "unresolved")
        check["scope"] = "full"
        self.assertEqual(status(), "verified")
        task["files"] = ["test_api.py"]
        self.assertEqual(status(), "unresolved")
        task.update(files=[], verdict="changes_requested", analysis={"cause": {"key": "case"}})
        check.update(state="failed", exit_code=1)
        self.assertEqual(status(), "contradicted")
        context["recovery_revision"] = 4
        self.assertEqual(status(), "unresolved")


class Workflow(unittest.IsolatedAsyncioTestCase):
    get, post, create = base.ParallelTests.get, base.ParallelTests.post, base.ParallelTests.create
    until = autonomy.AutonomyTests.until

    async def asyncSetUp(self):
        await base.ParallelTests.asyncSetUp(self)
        self.groups = self.api._transport.app.state.parallel
        self.groups.dispatch.engine.gateway.info = AsyncMock(return_value={"worker": {"tools": True}})
        self.edits = {"prepared": ("release.py", "BUILD = 0", "BUILD = 1"),
                      "other": ("unused.py", "BUILD = 0", "BUILD = 2"),
                      "assign": ("pair.py", "LEFT = 0", "LEFT = 3"),
                      "x": ("pair.py", "LEFT = 0", "LEFT = 3"),
                      "y": ("pair.py", "RIGHT = 0", "RIGHT = 2")}
        for path in ("release.py", "unused.py"):
            (self.root / path).write_bytes(b"BUILD = 0\n")
        (self.root / "test_pair.py").write_bytes(
            b"import unittest\nfrom release import BUILD as version\nfrom pair import LEFT, RIGHT\n"
            b"class P(unittest.TestCase):\n    def test_delivery(self):\n"
            b"        if LEFT or RIGHT:\n            self.assertEqual(version, 1)\n")
        self.body.update(deferred=True, max_retries=3, max_reworks=0, auto_retry=True, concurrency=1,
                         tasks=[{"id": key, "text": key, "model": "worker"} for key in ("prepared", "other", "assign")])
        self.gid = (await self.create())["id"]
        self.planned = 0

    async def generate(self, request, selector, messages, tools=None, **kwargs):
        result = await self.respond(request, messages, tools)
        return result[0], selector.removeprefix("model:"), None

    async def respond(self, request, messages, tools):
        row = self.store.db.execute("SELECT id FROM runs WHERE request_id=?", (request,)).fetchone()
        if not row:
            self.planned += 1
            self.assertEqual(json.loads(messages[-1]["content"])["approved_inputs"], ["prepared"])
            return base.say(json.dumps({"reason": "prepared 尚未完成", "depends_on": ["other"],
                                        "tasks": [{"id": k, "text": k} for k in ("x", "y")]}))
        rid = row[0]
        if not tools:
            return base.say("All checked\nPASS" if self.store.last(rid, "plan") else "EDIT set value")
        key = self.store.last(rid, "parallel")["task"]
        path, old, new = self.edits[key]
        if not self.store.last(rid, "read_version"):
            return coding.reply(("read_file", {"path": path}))
        if self.store.last(rid, "isolated_change"):
            return base.say("done")
        return coding.edits({"path": path, "old": old, "new": new, "expected_sha256": "read"})

    async def exercise(self, limit):
        await self.post(self.path + "/watch", {"action": "start", "revision": 0, "test_profile": "python_unittest",
                        "minutes": 20, "max_approvals": limit, "paths": ["pair.py", "release.py", "unused.py"],
                        "autonomy": {"planner": "worker", "decompose": True, "rewire": True}})
        group = await self.until("finished")
        self.assertEqual(group["watch"]["used"], limit)
        test, = group["verifications"]
        self.assertEqual(test["status"], "verified")
        self.assertEqual(test["expected"], test["checked"])
        self.assertEqual(test["inputs"], [{"task": "prepared", "path": "release.py", "symbol": "BUILD",
                                           "sha256": sha(b"BUILD = 1\n")}])
        decision, = group["automations"]
        self.assertEqual(decision["depends_on"], ["prepared"])
        self.assertNotIn("尚未完成", json.dumps(group, ensure_ascii=False))
        self.assertEqual((await self.get("parallel"))[0]["verifications"], [test])
        self.assertEqual(Parallel(self.groups.dispatch).view(self.gid)["verifications"], [test])
        await self.post(self.path + "/discard")
        self.assertEqual((await self.get(self.path))["verifications"], [test])
        return decision

    async def test_split_disregards_fictional_reason_and_extra_edge(self):
        decision = await self.exercise(14)
        self.assertEqual((self.planned, decision["children"]), (1, ["x", "y"]))

    async def test_small_budget_preserves_member_and_skips_planner(self):
        decision = await self.exercise(12)
        self.assertEqual((self.planned, decision["planner"], decision["kind"]), (0, "scheduler", "retry"))
