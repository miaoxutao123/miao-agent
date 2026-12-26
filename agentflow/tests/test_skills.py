"""Skill discovery, owner approval binding and real local background jobs."""
import asyncio
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import AsyncMock

from miao.clients import Runner
from miao.engine import Engine
from miao.extensions import Extensions
from miao.store import Store

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT.parent / "bin" / ("miao-tools.exe" if os.name == "nt" else "miao-tools")


class SkillTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.work = self.state / "workspace"
        self.work.mkdir()
        self.skills = self.state / "skills"
        package = self.skills / "blender-audit"
        shutil.copytree(ROOT / "skills/blender-audit", package)
        self.check = package / "scripts/check.py"
        self.jobs = self.state / "jobs.json"
        shutil.copyfile(ROOT / "jobs.example.json", self.jobs)
        self.ext = Extensions(root=self.work, skills=self.skills, jobs=self.jobs)
        self.gateway = AsyncMock()
        self.runner = AsyncMock()

    def engine(self, extensions):
        store = Store(self.state / "flow.db", self.work, "demo")
        self.addCleanup(store.db.close)
        return Engine(store, self.gateway, self.runner, extensions=extensions)

    async def propose(self, tool, args):
        self.gateway.generate.side_effect = [
            ({"role": "assistant", "content": "", "tool_calls": [
                {"id": "c", "name": tool, "arguments": args}]}, "fixture", None),
            ({"role": "assistant", "content": "done"}, "fixture", None),
        ]
        engine = self.engine(self.ext)
        return engine, await engine.submit("skills", "one", "test")

    def outcome(self):
        messages = self.gateway.generate.await_args.args[2]
        self.assertEqual(messages[-1]["tool_call_id"], "c")
        return json.loads(messages[-1]["content"])

    async def test_load_only_exposes_named_instructions_without_approval(self):
        engine, run = await self.propose("skill_load", {"name": "blender-audit"})
        self.assertEqual(run["state"], "completed")
        result = self.outcome()["result"]
        self.assertEqual(result["profile"], "skill_blender_audit")
        self.assertIn("inspect_scene", result["instructions"])
        self.assertNotIn("inspect_scene", json.dumps(self.ext.tools))
        self.assertNotIn("approval", [e["kind"] for e in engine.store.events(run["id"])])
        self.runner.execute.assert_not_called()

    async def test_unregistered_skill_returns_paired_error(self):
        engine, run = await self.propose("skill_load", {"name": "unregistered"})
        self.assertEqual(run["state"], "completed")
        self.assertEqual(self.outcome(), {"status": "failed", "error": "invalid_arguments"})
        self.assertNotIn("dispatched", [e["kind"] for e in engine.store.events(run["id"])])
        self.runner.execute.assert_not_called()

    async def test_owner_profile_change_after_restart_invalidates_approval(self):
        engine, run = await self.propose("bg_start", {"profile": "python_info"})
        op = run["pending"]
        cfg = json.loads(self.jobs.read_text(encoding="utf-8"))
        self.assertEqual(op["body"]["binding"], cfg["profiles"]["python_info"])
        engine.store.db.close()
        cfg["profiles"]["python_info"]["args"] = ["-I", "-c", "print(2)"]
        self.jobs.write_text(json.dumps(cfg), encoding="utf-8")
        restarted = self.engine(Extensions(root=self.work, skills=self.skills, jobs=self.jobs))
        await restarted.approve(run["id"], op["id"], op["fingerprint"], True)
        self.assertEqual(self.outcome()["error"], "tool_changed")
        self.runner.execute.assert_not_called()

    async def test_real_runner_uses_approved_script_and_persists_logs(self):
        filename = "测试 工程.blend"
        (self.work / filename).write_bytes(b"synthetic")
        logs = self.state / "jobs"
        self.runner = Runner(BINARY, self.work, logs, self.ext.profiles)
        self.addAsyncCleanup(self.runner.close)
        engine, run = await self.propose("bg_start", {"profile": "skill_blender_audit"})
        self.assertEqual(run["state"], "waiting")
        op = run["pending"]
        self.assertEqual(op["body"]["binding"]["args"][-1], self.check.read_text(encoding="utf-8"))
        self.assertFalse((logs / op["id"]).exists())
        self.check.write_text("raise RuntimeError('changed on disk')", encoding="utf-8")
        await engine.approve(run["id"], op["id"], op["fingerprint"], True)
        self.assertEqual(self.outcome()["result"]["job_id"], op["id"])
        query = {"name": "bg_status", "arguments": {"job_id": op["id"]}}
        async with asyncio.timeout(8):
            while True:
                result = (await self.runner.execute("poll", query, False))["result"]
                if result["state"] != "running":
                    break
                await asyncio.sleep(.025)
        self.assertEqual(result["state"], "succeeded", result)
        expected = {"files": [{"file": filename, "bytes": 9}]}
        self.assertEqual(json.loads(result["stdout_tail"]), expected)
        await self.runner.close()
        self.assertEqual((await self.runner.execute("reopened", query, False))["result"], result)
        self.assertEqual(json.loads((logs / op["id"] / "stdout.log").read_bytes()), expected)
