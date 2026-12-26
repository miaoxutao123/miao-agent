"""Exercise the read-only inspector against manifests produced by the Rust Runner."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from miao.clients import Runner
from miao.isolation import git
from miao.recovery import reconcile
from miao.store import Store
from miao.workspaces import Workspaces


BINARY = Path(__file__).resolve().parents[2] / "bin" / ("miao-tools.exe" if os.name == "nt" else "miao-tools")


@unittest.skipUnless(BINARY.is_file(), "run scripts/build.py for Runner tests")
class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "work"
        self.root.mkdir()
        self.changes = self.base / "changes"
        self.runner = Runner(BINARY, self.root, self.base / "jobs")
        self.addAsyncCleanup(self.runner.close)
        self.old = b"one\r\ntwo\r\n"
        self.file = self.root / "sample.txt"
        self.file.write_bytes(self.old)
        self.created = self.root / "created.txt"
        self.edit = {"path": self.file.name, "expected_sha256": sha256(self.old).hexdigest(),
                     "old": "one\ntwo\n", "new": "three\nfour\n"}
        self.op = {"id": "apply", "body": {"name": "edit_files", "arguments": {"edits": [
            self.edit, {"path": self.created.name, "expected_sha256": "new", "old": "", "new": "文件"}]}}}

    async def execute(self, op):
        result = await self.runner.execute(op["id"], op["body"], True)
        self.assertEqual(result["status"], "ok", result)
        return result["result"]

    def read(self, op=None):
        return reconcile(self.root, self.changes, op or self.op)

    async def test_lost_receipt_and_partial_batch_do_not_replay(self):
        self.assertEqual(self.read()["reason"], "manifest_missing")
        await self.execute(self.op)
        await self.runner.close()
        result = self.read({"id": "apply", "body": json.dumps(self.op["body"])})
        self.assertTrue(result["applied"])
        self.assertEqual(result["state"], "after")
        (self.changes / "apply/applied").unlink()
        self.created.unlink()
        partial = self.read()
        self.assertFalse(partial["applied"])
        self.assertEqual(partial["state"], "mixed")
        self.assertEqual([x["state"] for x in partial["files"]], ["after", "before"])
        self.assertEqual(self.file.read_bytes(), b"three\r\nfour\r\n")
        self.assertFalse(self.created.exists())
        self.file.write_bytes(b"user edits")
        self.assertEqual(self.read()["state"], "diverged")
        self.assertEqual(self.file.read_bytes(), b"user edits")
        self.file.write_bytes(self.old)
        self.assertEqual(self.read()["state"], "before")

    async def test_rollback_uses_original_images_and_reverse_marker(self):
        receipt = await self.execute(self.op)
        undo = {"id": "undo", "body": {"name": "rollback_changes", "arguments": {"change_id": "apply"},
                                      "binding": {"files": receipt["files"]}}}
        self.assertEqual(self.read(undo)["state"], "after")
        await self.execute(undo)
        result = self.read(undo)
        self.assertTrue(result["rolled_back"])
        self.assertEqual(result["state"], "before")
        self.assertEqual(result["change_id"], "apply")
        undo["body"]["binding"]["files"][0]["sha256"] = "0" * 64
        self.assertEqual(self.read(undo)["reason"], "manifest_mismatch")

    async def test_reject_different_workspace_nonfiles_and_modified_manifest(self):
        await self.execute(self.op)
        other = self.base / "other"
        other.mkdir()
        self.assertEqual(reconcile(other, self.changes, self.op)["reason"], "wrong_workspace")
        self.file.unlink()
        self.file.mkdir()
        self.assertEqual(self.read()["reason"], "file_unavailable")
        self.assertEqual(self.read()["files"][1]["state"], "after")
        self.edit["new"] = "changed"
        self.assertEqual(self.read()["reason"], "manifest_mismatch")
        manifest = self.changes / "apply/manifest.json"
        manifest.write_bytes(b"{")
        self.assertEqual(self.read()["reason"], "invalid_manifest")

    async def test_single_file_tools(self):
        for name, arguments in (("apply_patch", self.edit), ("write_file", {"path": "new", "content": "data"})):
            op = {"id": name, "body": {"name": name, "arguments": arguments}}
            await self.execute(op)
            self.assertEqual(self.read(op)["state"], "after")

    @unittest.skipUnless(shutil.which("git"), "needs Git")
    async def test_isolated_restart_inspects_private_work_without_running_another_tool(self):
        git(self.root, "init", "-q", "--template=")
        db = self.base / "flow.db"
        store = Store(db, self.root, "local")
        spaces = Workspaces(store, self.runner)
        rid, _ = store.create("session", "message", "synthetic", "local", "isolated",
                              action=self.op["body"] | {"binding": {}})
        op = store.pending(rid)
        try:
            await spaces.open(rid)
            with store.db:
                store.db.execute("UPDATE operations SET state='dispatching' WHERE id=?", (op["id"],))
            receipt = await spaces.active[rid].execute(op["id"], self.op["body"], True)
            self.assertEqual(receipt["status"], "ok", receipt)
        finally:
            await spaces.close(rid)
            store.db.close()
        restarted = Store(db, self.root, "local")
        self.addCleanup(restarted.db.close)
        spaces = Workspaces(restarted, self.runner)
        before = restarted.view(rid)
        self.assertEqual(before["state"], "unknown")
        self.assertEqual((await spaces.reconcile(rid))["state"], "after")
        (spaces.root(rid) / self.created.name).unlink()
        self.assertEqual((await spaces.reconcile(rid))["state"], "mixed")
        self.assertEqual(restarted.view(rid), before)
        self.assertFalse(spaces.active)
        self.assertEqual(self.file.read_bytes(), self.old)
        self.assertFalse(self.created.exists())
