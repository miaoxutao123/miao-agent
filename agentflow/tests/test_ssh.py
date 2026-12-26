import json
import unittest
from unittest.mock import AsyncMock

import asyncssh

from miao.ssh import OUTPUT_LIMIT, SSHExecutor, SSHOutcomeUnknown
from miao.engine import Engine
from miao.extensions import Extensions
from miao.store import Store
from ssh_fixture import ssh_fixture


TARGET = "ssh:loopback"


class SSHTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fixture = await self.enterAsyncContext(ssh_fixture())
        self.config = self.fixture.config
        self.executor = SSHExecutor(self.config)

    async def test_approve_fixed_profile_only(self):
        self.assertIn("probe", self.executor.catalog()[TARGET])
        self.assertEqual(self.executor.describe(TARGET, "probe")["command"], "miao-test probe")
        denied = await self.executor.execute(TARGET, "probe", False)
        self.assertEqual(denied["status"], "denied")
        for target, profile in (("local", "probe"), (TARGET, "probe; other")):
            self.assertIsNone(self.executor.describe(target, profile))
            result = await self.executor.execute(target, profile, True)
            self.assertEqual(result["error"], "unknown_ssh_profile")
        self.assertEqual(self.fixture.seen, [])
        success = await self.executor.execute(TARGET, "probe", True)
        self.assertEqual(success, {"status": "ok", "result": {
            "exit_code": 0, "stdout": self.fixture.marker + "\n", "stderr": "", "truncated": False}})
        self.assertEqual(self.fixture.seen, ["miao-test probe"])

    async def test_profile_changed_while_waiting_for_approval(self):
        call = {"id": "c", "name": "ssh_exec", "arguments": {"target": TARGET, "profile": "probe"}}
        gateway = AsyncMock()
        gateway.generate.side_effect = [
            ({"role": "assistant", "content": "", "tool_calls": [call]}, "test", None),
            ({"role": "assistant", "content": "configuration changed"}, "test", None)]
        db = self.config.parent / "flow.db"
        store = Store(db, self.config.parent, "test")
        engine = Engine(store, gateway, AsyncMock(), extensions=Extensions(ssh=self.config))
        run = await engine.submit("a", "1", "probe")
        op = run["pending"]
        self.assertEqual(op["body"]["binding"]["command"], "miao-test probe")
        store.db.close()
        cfg = json.loads(self.config.read_text(encoding="utf-8"))
        cfg["targets"][TARGET]["profiles"]["probe"] = "miao-test fail"
        self.config.write_text(json.dumps(cfg), encoding="utf-8")
        store = Store(db, self.config.parent, "test")
        self.addCleanup(store.db.close)
        engine = Engine(store, gateway, AsyncMock(), extensions=Extensions(ssh=self.config))
        await engine.approve(run["id"], op["id"], op["fingerprint"], True)
        self.assertIn("tool_changed", json.dumps(store.events(run["id"])))
        self.assertEqual(self.fixture.seen, [])

    async def test_nonzero_exit(self):
        reply = await self.executor.execute(TARGET, "fail", True)
        self.assertEqual(reply["status"], "failed")
        self.assertEqual(reply["result"]["exit_code"], 7)
        self.assertEqual(reply["result"]["stderr"], "test failure\n")

    async def test_bounded_output(self):
        reply = await self.executor.execute(TARGET, "noisy", True)
        self.assertEqual(reply["status"], "ok")
        self.assertTrue(reply["result"]["truncated"])
        self.assertEqual(reply["result"]["stdout"], "x" * OUTPUT_LIMIT)
        self.assertEqual(reply["result"]["stderr"], "y" * OUTPUT_LIMIT)

    async def test_wrong_host_key(self):
        hosts = self.config.parent / "known_hosts"
        address = hosts.read_bytes().split()[0]
        wrong = asyncssh.generate_private_key("ssh-ed25519")
        hosts.write_bytes(address + b" " + wrong.export_public_key())
        reply = await self.executor.execute(TARGET, "probe", True)
        self.assertEqual(reply, {"status": "failed", "error": "ssh_host_key_mismatch"})
        self.assertEqual(self.fixture.seen, [])

    async def test_wrong_client_key(self):
        asyncssh.generate_private_key("ssh-ed25519").write_private_key(self.config.parent / "identity")
        reply = await self.executor.execute(TARGET, "probe", True)
        self.assertEqual(reply, {"status": "failed", "error": "ssh_auth_failed"})
        self.assertEqual(self.fixture.seen, [])

    async def test_timeout_and_disconnect_are_uncertain(self):
        config = json.loads(self.config.read_text(encoding="utf-8"))
        config["targets"][TARGET]["timeout"] = 0.5
        self.config.write_text(json.dumps(config), encoding="utf-8")
        executor = SSHExecutor(self.config)
        for profile in ("timeout", "disconnect"):
            with self.assertRaises(SSHOutcomeUnknown):
                await executor.execute(TARGET, profile, True)
        self.assertEqual(self.fixture.seen, ["miao-test timeout", "miao-test disconnect"])
