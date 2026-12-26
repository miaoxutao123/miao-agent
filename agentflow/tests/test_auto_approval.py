"""Script only model replies. Use the daemon, a real isolated Git copy and Rust tools."""
import asyncio
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_coding as base
import test_isolated_flow as flow
from miao import auto_approval
from miao.store import Store


READ = base.reply(("read_file", {"path": "calc.py"}))
EDIT = {"path": "calc.py", "expected_sha256": "read", "old": "value = 1", "new": "value = 2"}
PLAN = flow.say("EDIT Update value")


class Policy(unittest.TestCase):
    def test_scoped_paths(self):
        for path in ("src/Cart.tsx", "src/lib.rs", "设计 文档/说明.md", "lib/math.go", "main.py"):
            self.assertTrue(auto_approval.ordinary(path), path)
        for path in ("../calc.py", "/calc.py", "a//calc.py", "C:/calc.py", "a\\b.py", "a.py:stream.py",
                     "a./b.py", "a/.git/hooks/a.py", "secrets.py", "scripts/run.py", "bin.sh", "build.rs",
                     "setup.py", "some.config.js", "sitecustomize.py", "AGENTS.md", "config/main.py", "testMain.py",
                     "tests/ok.py", "a/foo_test.go", "src/__tests__/calc.py", "types.spec.ts", "node_modules/lib/a.ts"):
            self.assertFalse(auto_approval.ordinary(path), path)

    def test_restart_revokes_delegation_without_altering_original_request(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        db = root / "db"
        s = Store(db, root, "test")
        try:
            args = ("session", "message", "task", "role:code", "isolated")
            rid, _ = s.create(*args, approval_mode="auto")
            self.assertEqual(s.auto(rid)["state"], "active")
        finally:
            s.db.close()
        reopened = Store(db, root, "test")
        self.addCleanup(reopened.db.close)
        self.assertEqual(reopened.create(*args, approval_mode="auto"), (rid, False))
        self.assertEqual(reopened.auto(rid)["state"], "stopped")


class Supervised(unittest.IsolatedAsyncioTestCase):
    post, get = base.CodingTests.post, base.CodingTests.get
    vote, events = base.CodingTests.vote, base.CodingTests.events

    async def asyncSetUp(self):
        await flow.IsolatedTests.asyncSetUp(self)
        (self.root / "calc.py").write_bytes(b"value = 1\n")
        self.body["approval_mode"] = "auto"

    async def test_explicit_grant_edit_only_and_publication_stays_manual(self):
        self.model.side_effect = [PLAN, READ, base.edits(EDIT.copy()), flow.say("Finished"), flow.say("PASS")]
        run = await self.post(self.url, self.body)
        self.assertEqual(run["state"], "waiting")
        self.assertEqual(run["pending"]["body"]["name"], "bg_start")
        self.assertEqual((self.root / "calc.py").read_bytes(), b"value = 1\n")
        self.assertEqual((Path(run["isolation"]["workspace"]) / "calc.py").read_bytes(), b"value = 2\n")
        self.assertEqual(run["auto"]["used"], 1)
        approved, manual = run["auto"]["history"]
        self.assertEqual(approved["paths"], ["calc.py"])
        self.assertTrue(approved["allowed"])
        self.assertFalse(manual["allowed"])
        self.assertEqual(manual["fingerprint"], run["pending"]["fingerprint"])
        self.assertEqual((await self.events(run, "approval"))[0]["actor"], "auto")
        exported = await self.get("sessions/example/export")
        self.assertIn("auto_decision", exported["markdown"])
        self.assertIn(approved["fingerprint"], exported["markdown"])
        self.assertFalse(await self.events(run, "test_started"))
        repeat = await self.post(self.url, self.body)
        self.assertEqual(repeat["auto"], run["auto"])
        done = await self.vote(run, True)
        self.assertEqual(done["auto"]["state"], "ended")
        self.assertEqual(done["review"]["verdict"], "pass")
        publication = await self.post("runs/" + run["id"] + "/publish")
        self.assertIsNone(publication["auto"])
        self.assertEqual(publication["state"], "waiting")
        self.assertEqual((self.root / "calc.py").read_bytes(), b"value = 1\n")

    async def test_default_manual_and_no_upgrading_on_retry(self):
        for changes in ({"mode": "code"}, {"mode": "single"}, {"mode": "team"}, {"approval_mode": True}):
            self.assertEqual((await self.api.post(self.url, json=self.body | changes)).status_code, 400)
        self.model.side_effect = [PLAN, READ, base.edits(EDIT.copy())]
        manual = await self.post(self.url, {k: v for k, v in self.body.items() if k != "approval_mode"})
        self.assertIsNone(manual["auto"])
        self.assertEqual(manual["pending"]["body"]["name"], "edit_files")
        self.assertEqual((await self.api.post(self.url, json=self.body)).status_code, 409)
        self.assertFalse(await self.events(manual, "approval"))

    async def test_stop_during_version_check_preserves_owner_ticket(self):
        start, release = asyncio.Event(), asyncio.Event()

        async def verify(*_):
            start.set()
            await release.wait()

        self.model.side_effect = [PLAN, READ, base.edits(EDIT.copy())]
        with patch.object(auto_approval, "manual_reason", verify):
            run = await self.post(self.url + "?async=1", self.body)
            path = "runs/" + run["id"]
            await asyncio.wait_for(start.wait(), 12)
            stopped = await self.post(path + "/auto/stop")
            self.assertEqual(stopped["auto"]["state"], "stopped")
            release.set()
            await self.get_stream(path)
        result = await self.get(path)
        self.assertEqual(result["pending"]["body"]["name"], "edit_files")
        self.assertEqual(result["auto"]["used"], 0)
        self.assertFalse(await self.events(result, "approval"))
        self.assertEqual((await self.post(path + "/auto/stop"))["pending"], result["pending"])

    get_stream = flow.IsolatedTests.get_stream

    async def test_refusal_cannot_be_retried_by_auto(self):
        self.model.side_effect = [PLAN, base.edits(base.create("other.py", "x = 0")), READ, base.edits(EDIT.copy())]
        manual = await self.post(self.url, self.body)
        self.assertEqual(manual["pending"]["body"]["name"], "edit_files")
        retry = await self.vote(manual, False)
        self.assertEqual(retry["auto"]["state"], "stopped")
        self.assertEqual(retry["auto"]["used"], 0)
        self.assertEqual(retry["pending"]["body"]["name"], "edit_files")
        self.assertEqual([e["name"] for e in await self.events(retry, "dispatched")], ["read_file"])

    async def test_raw_digest_without_this_step_read_is_insufficient(self):
        digest = hashlib.sha256((self.root / "calc.py").read_bytes()).hexdigest()
        self.model.side_effect = [PLAN, base.edits(EDIT | {"expected_sha256": digest})]
        run = await self.post(self.url, self.body)
        self.assertEqual(run["pending"]["body"]["name"], "edit_files")
        self.assertIn("读取版本", run["auto"]["history"][0]["reason"])

    async def test_worktree_change_between_read_and_edit_is_not_approved(self):
        calls = iter([PLAN, READ, base.edits(EDIT.copy())])

        async def generate(*args, **kwargs):
            result = next(calls)
            if result[0].get("tool_calls", [{}])[0].get("name") == "edit_files":
                rid = self.store.history("example", 1, 0)[0]["id"]
                work = Path(self.store.last(rid, "isolation")["workspace"])
                (work / "calc.py").write_bytes(b"value = 5\n")
            return result

        self.model.side_effect = generate
        run = await self.post(self.url, self.body)
        self.assertEqual(run["pending"]["body"]["name"], "edit_files")
        self.assertIn("无法核对", run["auto"]["history"][0]["reason"])
        self.assertFalse(await self.events(run, "approval"))

    async def test_out_of_scope_edits_do_not_consume_quota(self):
        rid, _ = self.store.create("example", "first", "Implement example", "role:code",
                                   "isolated", approval_mode="auto")
        with self.store.db:
            self.store.event(rid, "plan", [{"state": "active", "kind": "edit"}])
        for edits in ([EDIT, EDIT | {"path": "b.py"}], [EDIT | {"new": "一" * 1366}],
                      [EDIT | {"new": ""}], [EDIT | {"path": "test_core.py"}],
                      [base.create("calc.py", "hello")]):
            call = base.edits(*edits)[0]["tool_calls"][0]
            self.assertTrue(await auto_approval.manual_reason(self.store, None, rid, call))
        self.assertEqual(self.store.auto(rid)["used"], 0)
        with self.store.db:
            self.store.unknown(rid, None, "gateway_receipt_lost")
        self.assertEqual(self.store.auto(rid)["state"], "stopped")

    async def test_expiry_pending_before_claim(self):
        with patch("miao.store.time.time", return_value=123):
            rid, _ = self.store.create("example", "first", "Implement example", "role:code",
                                       "isolated", approval_mode="auto")
        self.model.side_effect = [PLAN, READ, base.edits(EDIT.copy())]
        run = await self.post("runs/" + rid + "/resume")
        self.assertEqual(run["auto"]["state"], "expired")
        self.assertEqual(run["pending"]["body"]["name"], "edit_files")
        self.assertFalse(await self.events(run, "approval"))

    async def test_debit_per_dispatched_edit_only(self):
        self.api._transport.app.state.engine.max_steps = 12
        messages = [PLAN]
        for i in range(1, 5):
            messages.extend([READ, base.edits(EDIT | {"old": str(i), "new": str(i + 1)})])
        self.model.side_effect = messages
        run = await self.post(self.url, self.body)
        for i in range(1, 4):
            self.assertEqual(run["auto"]["used"], i)
            self.assertEqual(run["pending"]["body"]["name"], "bg_start")
            run = await self.vote(run, True)
        self.assertEqual(run["auto"]["state"], "exhausted")
        self.assertEqual(run["pending"]["body"]["name"], "edit_files")
        self.assertEqual((Path(run["isolation"]["workspace"]) / "calc.py").read_bytes(), b"value = 4\n")
