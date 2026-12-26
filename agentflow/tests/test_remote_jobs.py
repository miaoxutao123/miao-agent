"""Use a fresh SSH connection and a real helper process for every job operation."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock
from uuid import uuid4

from miao.engine import Engine
from miao.extensions import Extensions
from miao.ssh import SSHExecutor, SSHOutcomeUnknown
from miao.store import Store
from ssh_fixture import ssh_fixture


TARGET = "ssh:loopback"


class RemoteJobTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fixture = await self.enterAsyncContext(ssh_fixture(jobs=True))
        self.ssh = SSHExecutor(self.fixture.config)
        self.jid = uuid4().hex
        self.query = {"target": TARGET, "job_id": self.jid}

    async def start(self, profile, approved=True):
        args = {"target": TARGET, "profile": profile}
        return await self.ssh.execute_job(self.jid, "ssh_job_start", args, approved)

    async def status(self):
        reply = await self.ssh.execute_job(uuid4().hex, "ssh_job_status", self.query, False)
        self.assertEqual(reply["status"], "ok")
        return reply["result"]

    async def wait(self, expected):
        async with asyncio.timeout(10):
            while True:
                status = await self.status()
                if status["state"] == expected:
                    return status
                if status["state"] not in ("queued", "running"):
                    self.fail(status)
                await asyncio.sleep(0.1)

    def check_launches(self, profile):
        actual = (self.fixture.config.parent / "starts.log").read_text().splitlines()
        self.assertEqual(actual, [profile])

    async def test_lost_start_response_is_reconciled_without_replay(self):
        response = await self.start("demo_disconnect")
        self.assertTrue(response["result"]["reconciled"])
        self.assertEqual(response["result"]["job_id"], self.jid)
        self.assertEqual([r["name"] for r in self.fixture.job_requests], ["ssh_job_start", "ssh_job_status"])
        self.ssh = SSHExecutor(self.fixture.config)
        done = await self.wait("succeeded")
        self.assertEqual(done["stdout_tail"].strip(), self.fixture.marker)
        self.assertEqual(done["exit_code"], 0)
        self.check_launches("demo_disconnect")

    async def test_first_status_lost_recover_after_restart(self):
        self.fixture.drop_status = True
        with self.assertRaises(SSHOutcomeUnknown):
            await self.start("demo_disconnect")
        self.fixture.drop_status = False
        self.ssh = SSHExecutor(self.fixture.config)
        args = {"target": TARGET, "profile": "demo_disconnect"}
        receipt = await self.ssh.reconcile_job(self.jid, "ssh_job_start", args)
        self.assertTrue(receipt["result"]["reconciled"])
        self.assertIsNone(await self.ssh.reconcile_job(uuid4().hex, "ssh_job_start", args))
        await self.wait("succeeded")
        self.assertEqual(sum(r["name"] == "ssh_job_start" for r in self.fixture.job_requests), 1)
        self.check_launches("demo_disconnect")

    async def test_concurrent_duplicate_and_changed_profile(self):
        a, b = await asyncio.gather(self.start("demo_count"), self.start("demo_count"))
        self.assertEqual(a["result"]["job_id"], b["result"]["job_id"])
        self.assertEqual((await self.start("demo_long"))["error"], "job_conflict")
        await self.wait("succeeded")
        self.assertEqual((await self.start("demo_count"))["result"]["state"], "succeeded")
        self.check_launches("demo_count")

    async def test_agentflow_recovers_unknown_after_restart(self):
        db = self.fixture.config.parent / "flow.db"
        gateway = AsyncMock()
        call = {"id": "c", "name": "ssh_job_start", "arguments": {"target": TARGET, "profile": "demo_disconnect"}}
        gateway.generate.side_effect = [
            ({"role": "assistant", "content": "", "tool_calls": [call]}, "test", None),
            ({"role": "assistant", "content": "job received"}, "test", None)]

        def engine():
            return Engine(Store(db, db.parent, "test"), gateway, AsyncMock(),
                          extensions=Extensions(ssh=self.fixture.config))

        first = engine()
        self.fixture.drop_status = True
        try:
            run = await first.submit("a", "1", "start")
            op = run["pending"]
            unknown = await first.approve(run["id"], op["id"], op["fingerprint"], True)
            self.assertEqual(unknown["state"], "unknown")
        finally:
            first.store.db.close()
        self.fixture.drop_status = False
        resumed = engine()
        self.addCleanup(resumed.store.db.close)
        self.assertEqual((await resumed.advance(run["id"]))["state"], "completed")
        self.assertEqual([r["name"] for r in self.fixture.job_requests],
                         ["ssh_job_start", "ssh_job_status", "ssh_job_status"])
        result = json.loads(gateway.generate.call_args.args[-1][-1]["content"])["result"]
        self.assertEqual(result["job_id"], op["id"])
        self.assertTrue(result["reconciled"])

    async def test_cancel_and_reconnect(self):
        await self.start("demo_long")
        await self.wait("running")
        self.ssh = SSHExecutor(self.fixture.config)
        denied = await self.ssh.execute_job(uuid4().hex, "ssh_job_kill", self.query, False)
        self.assertEqual(denied["status"], "denied")
        self.assertEqual((await self.status())["state"], "running")
        reply = await self.ssh.execute_job(uuid4().hex, "ssh_job_kill", self.query, True)
        self.assertTrue(reply["result"]["cancel_requested"])
        done = await self.wait("cancelled")
        self.assertIsNotNone(done["exit_code"])

    async def test_agentflow_rejects_changed_job_target_and_unregistered_id(self):
        store = Store(":memory:", self.fixture.config.parent, "test")
        self.addCleanup(store.db.close)

        async def ask(config, name, args):
            gateway = AsyncMock()
            call = {"id": "c", "name": name, "arguments": args}
            gateway.generate.side_effect = [
                ({"role": "assistant", "content": "", "tool_calls": [call]}, "test", None),
                ({"role": "assistant", "content": "done"}, "test", None)]
            engine = Engine(store, gateway, AsyncMock(), extensions=Extensions(ssh=config))
            run = await engine.submit("a", uuid4().hex, name)
            if name == "ssh_job_start":
                op = run["pending"]
                run = await engine.approve(run["id"], op["id"], op["fingerprint"], True)
            self.assertEqual(run["state"], "completed")
            return json.loads(gateway.generate.call_args.args[-1][-1]["content"])

        initial = await ask(self.fixture.config, "ssh_job_start", {"target": TARGET, "profile": "demo_long"})
        job = {"target": TARGET, "job_id": initial["result"]["job_id"]}
        # A second real SSH endpoint now occupies the same configured alias.
        async with ssh_fixture(jobs=True) as other:
            for name in ("ssh_job_status", "ssh_job_kill"):
                changed = await ask(other.config, name, job)
                self.assertEqual(changed["error"], "job_target_changed")
                missing = await ask(other.config, name, job | {"job_id": uuid4().hex})
                self.assertEqual(missing["error"], "job_not_found")
            self.assertEqual(other.job_requests, [])
        self.assertEqual((await ask(self.fixture.config, "ssh_job_status", job))["status"], "ok")

    async def test_deadline_independent_of_client(self):
        await self.start("demo_timeout")
        await asyncio.sleep(1.5)
        self.ssh = SSHExecutor(self.fixture.config)
        done = await self.wait("timed_out")
        self.assertFalse(done["cancel_requested"])
        self.assertIsNotNone(done["exit_code"])

    async def test_approval_and_remote_profile_consistency(self):
        self.assertEqual((await self.start("demo_count", False))["status"], "denied")
        self.assertEqual((await self.start("missing"))["error"], "invalid_arguments")
        self.assertIsNone(self.ssh.describe_job("ssh_job_status", self.query | {"job_id": "../other"}))
        self.assertEqual(self.fixture.job_requests, [])
        path = self.fixture.jobs_config
        remote = json.loads(path.read_text(encoding="utf-8"))
        remote["profiles"]["demo_count"]["timeout"] += 1
        path.write_text(json.dumps(remote), encoding="utf-8")
        self.assertEqual((await self.start("demo_count"))["error"], "remote_profile_mismatch")
        self.assertFalse((path.parent / "starts.log").exists())
