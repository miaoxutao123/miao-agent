"""Exercise offline snapshots in a disposable directory, without starting any services."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from local import ROOT, single_owner
from state import backup, restore

sys.path.insert(0, str(ROOT / "agentflow"))
from miao.store import Conflict, Store


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.work = self.base / "work"
        self.state = self.base / "state"
        self.snapshot = self.base / "快照 #1"
        self.target = self.base / "restored"
        self.work.mkdir()
        self.state.mkdir()
        (self.work / "project.txt").write_text("do not copy", encoding="utf-8")
        store = Store(self.state / "flow.db", self.work, "demo")
        with closing(store.db), store.db:
            self.done, _ = store.create("finished", "m1", "question", "role:main")
            store.event(self.done, "message", {"role": "assistant", "content": "original answer"})
            store.state(self.done, "completed")
            self.history = store.events(self.done)
            self.rid, _ = store.create("approval", "m2", "review", "role:main")
            store.plan(self.rid, {"name": "bg_start", "arguments": {"profile": "python_unittest"}, "binding": {}})
            self.op = store.pending(self.rid)
            store.db.execute("UPDATE operations SET state='waiting',expires=unixepoch()+300")
            store.state(self.rid, "waiting")
            self.ready, _ = store.create("future", "m3", "not yet started", "role:main")
            store.db.execute("INSERT INTO parallel_groups VALUES('g','mid','{}','open')")
            store.db.execute("""INSERT INTO parallel_watches VALUES('w','g','{}','active','',unixepoch()+600,5,1)""")
        with closing(sqlite3.connect(self.state / "gateway.db")) as db:
            db.executescript("""CREATE TABLE requests (id TEXT, state TEXT, reserved_micros INTEGER);
                                INSERT INTO requests VALUES ('request','running',17);""")
        for key in ["launch.json", "trusted.json", "jobs/id/secret.cfg", "changes/id/owner.key",
                    "jobs/id/stdout.log", "jobs/id/stderr.log", "jobs/id/status.json",
                    "changes/id/manifest.json", "changes/id/applied", "changes/id/rolled_back"]:
            path = self.state / key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(key, encoding="utf-8")

    def test_cli_roundtrip_invalidates_pending_grants_and_preserves_history(self):
        for args in (["backup", self.state, self.snapshot], ["restore", self.snapshot, self.target]):
            subprocess.run([sys.executable, ROOT / "scripts/state.py", *args], check=True)
        for root in (self.snapshot, self.target):
            self.assertEqual((root / "jobs/id/stdout.log").read_text(), "jobs/id/stdout.log")
            self.assertEqual((root / "changes/id/manifest.json").read_text(), "changes/id/manifest.json")
            for key in ("launch.json", "trusted.json", "jobs/id/secret.cfg", "changes/id/owner.key", "instance.lock"):
                self.assertFalse((root / key).exists())
        self.assertEqual([p.name for p in self.work.iterdir()], ["project.txt"])
        with closing(sqlite3.connect(self.target / "gateway.db")) as db:
            self.assertEqual(db.execute("SELECT state, reserved_micros FROM requests").fetchone(), ("unknown", 17))
        restored = Store(self.target / "flow.db", self.work, "demo")
        with closing(restored.db):
            self.assertEqual(restored.db.execute("SELECT state FROM parallel_watches").fetchone()[0], "stopped")
            self.assertEqual(restored.events(self.done), self.history)
            self.assertEqual(restored.view(self.done)["answer"], "original answer")
            self.assertEqual(restored.view(self.ready)["state"], "unknown")
            self.assertEqual(restored.view(self.rid)["failure"]["reason"], "restored_snapshot")
            self.assertEqual(restored.pending(self.rid)["state"], "unknown")
            with self.assertRaises(Conflict):
                restored.decide(self.rid, self.op["id"], self.op["fingerprint"], True)
            self.assertEqual(restored.close_unknown(self.rid, "verified offline")["state"], "blocked")
            restored.create("approval", "new", "new question", "role:main")
        with closing(sqlite3.connect(self.state / "flow.db")) as db:
            self.assertEqual(db.execute("SELECT state FROM operations").fetchone(), ("waiting",))

    def test_refuse_live_backup_and_reused_or_unsafe_destinations(self):
        with single_owner(self.state), self.assertRaises(SystemExit):
            backup(self.state, self.snapshot)
        with self.assertRaises(ValueError):
            backup(self.state, self.work / "bad")
        backup(self.state, self.snapshot)
        for target in [self.state, self.snapshot / "nested", self.work / "bad"]:
            with self.assertRaises(ValueError):
                restore(self.snapshot, target)
        self.assertFalse((self.work / "bad").exists())

    def test_checksum_and_schema_checks_leave_no_half_restore(self):
        backup(self.state, self.snapshot)
        manifest = self.snapshot / "manifest.json"
        data = json.loads(manifest.read_text())
        self.assertEqual(data["schema"], {"flow.db": 1, "gateway.db": 0})
        data["schema"]["flow.db"] = 99
        manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "schema"):
            restore(self.snapshot, self.target)
        (self.snapshot / "jobs/id/stdout.log").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            restore(self.snapshot, self.target)
        self.assertFalse(self.target.exists())

    def test_legacy_wal_database_and_future_schema(self):
        # Keep a WAL reader open so the newest committed page is outside the main file.
        with closing(sqlite3.connect(self.state / "flow.db")) as db:
            db.execute("PRAGMA user_version=0")
            backup(self.state, self.snapshot)
            self.assertEqual(json.loads((self.snapshot / "manifest.json").read_text())["schema"]["flow.db"], 0)
            db.execute("PRAGMA user_version=99")
            newer = self.base / "newer"
            with self.assertRaisesRegex(ValueError, "unsupported"):
                backup(self.state, newer)
            self.assertFalse(newer.exists())
        restore(self.snapshot, self.target)
        migrated = Store(self.target / "flow.db", self.work, "demo")
        with closing(migrated.db):
            self.assertEqual(migrated.db.execute("PRAGMA user_version").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
