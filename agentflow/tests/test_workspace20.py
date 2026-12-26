"""Pinned Git revisions, independent snapshots, durable one-use owner decisions."""
from pathlib import Path
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

from miao.isolation import git
from miao.store import Conflict, Store
from miao.workspace_hub import WorkspaceHub
from miao.workspace_joint import JointChecks, stage_files, unchanged


class WorkspacePair(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.up, self.down = self.base / "lib", self.base / "api"
        for repo in (self.up, self.down):
            repo.mkdir()
            git(repo, "init", "-q", "--template=", "-b", "main")
            (repo / "main.py").write_bytes(b"value=1\n")
            git(repo, "add", ".")
            git(repo, "commit", "-qm", "init")
        self.store = Store(self.base / "db", self.down, "local")
        self.addCleanup(self.store.db.close)
        self.hub = WorkspaceHub(self.store, self.down, self.base / "catalog")
        self.joint = JointChecks(self.hub, self.base / "unused")
        self.hub.catalog.remember(self.up)
        self.pin = dict(action="pin", id=self.hub.catalog.recent(self.down)[0]["id"])
        self.plan = dict(action="plan", upstream="python_unittest", downstream="python_unittest")

    def test_status_lifecycle(self):
        self.assertIsNone(self.hub.view()["dependency_status"])
        self.hub.change(self.pin)
        expected = self.hub.dependency()["head"]
        self.assertEqual(self.hub.view()["dependency_status"], {"head":expected, "state":"ready"})
        (self.up / "main.py").write_bytes(b"value=2\n")
        self.assertEqual(self.hub.view()["dependency_status"]["state"], "dirty")
        git(self.up, "commit", "-qam", "moved")
        current = self.hub.view()["dependency_status"]
        self.assertEqual(current["state"], "changed")
        self.assertNotEqual(current["head"], expected)
        self.hub.catalog.update({"action":"forget", "id":self.pin["id"]})
        self.assertEqual(self.hub.view()["dependency_status"], {"state":"unavailable", "head":""})

    def test_only_regular_committed_blobs_and_no_overlay(self):
        (self.up / "credentials.txt").write_bytes(b"fixture")
        git(self.up, "add", ".")
        git(self.up, "commit", "-qm", "filtered")
        self.hub.change(self.pin)
        revision = self.hub.dependency()["head"]
        (self.up / "main.py").write_bytes(b"working tree")
        work = self.base / "snapshot"
        files, result = stage_files(self.up, revision, work, None)
        self.assertEqual((work / "main.py").read_bytes(), b"value=1\n")
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(set(files), {"main.py"})
        self.assertTrue(unchanged(work, files))
        (work / "main.py").write_bytes(b"changed")
        self.assertFalse(unchanged(work, files))
        (self.down / "upstream").write_bytes(b"occupied")
        git(self.down, "add", ".")
        git(self.down, "commit", "-qm", "mount")
        head = git(self.down, "rev-parse", "HEAD").strip().decode()
        with self.assertRaises(Conflict):
            stage_files(self.down, head, self.base / "consumer", (self.up, revision, result["source"]))

    async def test_no_unpinned_command_or_implicit_execution(self):
        with self.assertRaises(Conflict):
            await self.joint.handle(self.plan)
        self.hub.change(self.pin)
        with self.assertRaises(Conflict):
            await self.joint.handle(self.plan | {"upstream":"custom shell"})
        key = (await self.joint.handle(self.plan))["id"]
        action = dict(action="run", id=key)
        with self.assertRaises(ValueError):
            await self.joint.handle(action | {"confirm":1})
        (self.down / "main.py").write_bytes(b"pending")
        with patch("miao.workspace_joint.stage", new_callable=AsyncMock) as stage:
            with self.assertRaises(Conflict):
                await self.joint.handle(action | {"confirm":True})
            stage.assert_not_awaited()
        result = await self.joint.handle({"action":"verify", "id":key})
        self.assertEqual(result["state"], "invalidated")
        self.assertFalse(result["valid"])

    async def test_change_during_upstream_aborts_consumer(self):
        self.hub.change(self.pin)
        key = (await self.joint.handle(self.plan))["id"]

        async def change(*args):
            self.hub.change({"action":"unpin"})
            return dict(passed=True, source="fixture")

        with patch("miao.workspace_joint.stage", side_effect=change) as execute:
            with self.assertRaises(Conflict):
                await self.joint.handle(dict(action="run", id=key, confirm=True))
            self.assertEqual(execute.await_count, 1)
        result = await self.joint.handle(dict(action="verify", id=key))
        self.assertEqual(result["state"], "invalidated")
        self.assertEqual(len(result["stages"]), 1)

    async def test_interrupted_plan_never_replays(self):
        self.hub.change(self.pin)
        key = (await self.joint.handle(self.plan))["id"]
        with self.store.db:
            self.store.db.execute("UPDATE joint_checks SET state='running' WHERE id=?", (key,))
        session = JointChecks(self.hub, self.base / "unused")
        self.assertEqual((await session.handle(dict(action="verify", id=key)))["state"], "interrupted")
        with self.assertRaises(Conflict):
            await session.handle(dict(action="run", id=key, confirm=True))

    async def test_mounted_package_tests_cannot_stand_in_for_consumer(self):
        (self.up / "__init__.py").write_bytes(b"")
        (self.up / "test_api.py").write_bytes(
            b"from unittest import TestCase\nclass API(TestCase):\n    def test_package(self): pass\n")
        git(self.up, "add", ".")
        git(self.up, "commit", "-qm", "upstream package tests")
        self.hub.change(self.pin)
        binary = Path(__file__).resolve().parents[2] / "bin" / ("miao-tools.exe" if os.name=="nt" else "miao-tools")
        joint = JointChecks(self.hub, binary)
        key = (await joint.handle(self.plan))["id"]
        report = await joint.handle(dict(action="run", id=key, confirm=True))
        self.assertFalse(report["valid"])
        self.assertTrue(report["stages"][0]["passed"])
        self.assertEqual(report["stages"][1]["error"], "no_downstream_tests")
