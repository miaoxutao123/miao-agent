from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock
import asyncio
import json
import unittest

from miao.approval_review import review
from miao.store import Conflict, Store

TERRA = "gpt-6.1-terra"


class StrongReview(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.store = Store(folder / "db", folder, "cloud")
        self.addCleanup(self.store.db.close)
        self.gateway = SimpleNamespace(project="cloud", generate=AsyncMock(),
            measure=AsyncMock(return_value={"model":TERRA, "input_tokens":64, "max_output_tokens":1024, "window_tokens":8192}),
            info=AsyncMock(return_value={TERRA:{"via_proxy":True}}))
        self.engine = SimpleNamespace(store=self.store, generation_lock=asyncio.Lock(), gateway=self.gateway)
        self.params = dict(approval_paths=["a.py"], approval_mode="smart", approval_model=TERRA)
        self.rid, _ = self.create()
        self.packet = {"task":"rename", "paths":["a.py"], "edits":[{"path":"a.py", "new":"x", "old":"a", "behavior":["diagnosis"]}]}
        self.local = {"verdict":"allow", "reason":"private initial vote"}

    def create(self, **params):
        return self.store.create("s", "test", "rename", "role:code", "isolated", **(self.params | params))

    async def test_independent_veto(self):
        self.packet["verification"] = {"phase": "pre_edit", "read_versions": {"a.py": "a" * 64}}
        msg = {"content":json.dumps(dict(intent="other",risk="low",reason="wrong operation"))}
        self.gateway.generate.return_value = (msg,TERRA,{"total_tokens":20})
        r = await review(self.engine,self.rid,TERRA,self.packet,self.local)
        self.assertEqual((r["verdict"],r["review"]["verdict"]),("manual","manual"))
        sent = str(self.gateway.generate.await_args)
        self.assertEqual(self.gateway.measure.await_args.args[:3],self.gateway.generate.await_args.args[:3])
        self.assertNotIn("private initial vote", sent)
        self.assertNotIn("diagnosis", sent)
        self.assertIn("a" * 64, sent)
        self.assertEqual(self.gateway.generate.await_args.kwargs["tools"],[])
        self.assertEqual(self.store.last(self.rid,"model")["phase"],"approval_review")
        self.assertEqual(r["model_reason"], self.local["reason"])

    async def test_proxy_unavailable_or_bad_output_and_no_reversal(self):
        self.gateway.info.return_value = {}
        manual = dict(verdict="manual")
        self.assertEqual(await review(self.engine,self.rid,TERRA,self.packet,manual), manual)
        self.gateway.info.assert_not_called()
        result = await review(self.engine,self.rid,TERRA,self.packet,self.local)
        self.assertEqual(result["review"]["verdict"],"unavailable")
        self.gateway.generate.assert_not_called()
        self.gateway.info.return_value = {TERRA:{"via_proxy":True}}
        self.gateway.generate.return_value = ({"content":"not-json"},TERRA,{})
        self.assertEqual((await review(self.engine,self.rid,TERRA,self.packet,self.local))["verdict"],"manual")

    async def test_repair_proof_only_contains_scoped_prior_static_evidence(self):
        scope = ["pricing.py", "invoice.py", "preview.py"]
        rid, _ = self.store.create("repair", "step", "rename", "role:code", "isolated",
                                   **(self.params | dict(approval_paths=scope, engineering=True)))
        before = {"path":"pricing.py", "symbol":"quote", "before":"quote(price, *, rebate)",
                  "after":"quote(price, *, discount)"}
        report = {"state":"repair", "change_id":"v1", "files":["pricing.py","private.py"],
                  "interfaces":[before, before | {"path":"private.py"},
                                before | {"after":"quote(price='private')"}],
                  "findings":[dict(path=p, line=4, source="interface", message="private log")
                              for p in ["invoice.py", "preview.py", "private.py"]]
                             + [dict(path="invoice.py", line=9, source="test", message="private log")],
                  "full_passed":True, "job_id":"private", "tests":["private.py"]}
        with self.store.db:
            self.store.event(rid,"isolated_change",dict(change_id="v1", files=[
                dict(path=p,sha256="b"*64) for p in report["files"]]))
            self.store.event(rid,"engineering",report)
        edits = [dict(path=p, old="rebate", new="discount", prefix="quote(price, ", suffix="=amount)")
                 for p in scope[1:]]
        versions = {p:"a"*64 for p in [*scope[1:],"private.py"]}
        packet = dict(task="rename", paths=scope, edits=edits, previous_files=report["files"],
                      verification=dict(read_versions=versions, expected_sha256=versions,
                                        complete_files=["invoice.py","private.py"], engineering="private"))
        self.gateway.generate.return_value = ({"content":json.dumps(dict(
            intent="match", risk="low", reason="verified"))}, TERRA, {})

        async def sent():
            result = await review(self.engine,rid,TERRA,packet,self.local)
            self.assertEqual(result["verdict"],"allow")
            payload = self.gateway.generate.await_args.args[2][1]["content"]
            self.assertNotIn("private", payload)
            self.assertNotIn("full_passed", payload)
            return json.loads(payload)

        exported = await sent()
        self.assertEqual(exported["previous_files"], ["pricing.py"])
        proof = exported["verification"]
        self.assertEqual(proof["phase"], "pre_edit")
        self.assertEqual(proof["complete_files"], ["invoice.py"])
        self.assertEqual(set(proof["expected_sha256"]), set(scope[1:]))
        check = proof["engineering"]
        self.assertEqual(check["phase"], "repair")
        self.assertEqual(check["interfaces"][0], before)
        self.assertNotIn("after", check["interfaces"][1])
        self.assertEqual(check["interface_findings"], [dict(path=p,line=4) for p in scope[1:]])
        for change in ({"change_id":"stale"}, {"files":["pricing.py"]}, {"state":"editing"}):
            with self.store.db:
                self.store.event(rid,"engineering",report | change)
            self.assertNotIn("engineering", (await sent())["verification"])

    async def test_no_cloud_for_version_mismatch_or_ungranted_path(self):
        self.packet["verification"] = dict(expected_sha256={"a.py":"a"*64}, read_versions={"a.py":"b"*64})
        for path in ("a.py", "unauthorized.py"):
            self.packet["edits"][0]["path"] = path
            result = await review(self.engine,self.rid,TERRA,self.packet,self.local)
            self.assertEqual(result["verdict"],"manual")
        self.packet["paths"].append("unauthorized.py")
        result = await review(self.engine,self.rid,TERRA,self.packet,self.local)
        self.assertEqual(result["verdict"],"manual")
        self.gateway.measure.assert_not_called()
        self.gateway.generate.assert_not_called()

    def test_selection_is_bound_to_owner_message(self):
        self.assertEqual(self.create(),(self.rid, False))
        self.assertEqual(self.store.auto(self.rid)["approval_model"],TERRA)
        with self.assertRaises(Conflict):
            self.create(approval_model=None)
        with self.assertRaises(ValueError):
            self.create(approval_paths=None)
        with self.assertRaises(ValueError):
            self.create(approval_model="qwen4")
