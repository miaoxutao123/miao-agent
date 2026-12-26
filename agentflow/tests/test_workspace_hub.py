"""The shared chooser contains approved local roots only, not per-project state."""
from pathlib import Path
from contextlib import closing
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from miao.store import Store
from miao.workspace_hub import Catalog, WorkspaceHub, DEFAULTS


class HubTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.catalog = self.base / "catalog.db"

    def open(self, name):
        root = self.base / name
        root.mkdir(exist_ok=True)
        store = Store(self.base / (name + ".db"), root, "project")
        self.addCleanup(store.db.close)
        return WorkspaceHub(store, root, self.catalog), store

    def test_recent_favorites_resolve_but_do_not_register_renderer_paths(self):
        a, _ = self.open("One & 一")
        key = a.view()["recent"][0]["id"]
        a.change({"action": "favorite", "id": key, "favorite": True})
        with self.assertRaises(ValueError):
            a.change({"action": "add", "path": str(self.base)})
        b, _ = self.open("其他")
        one, two = b.view()["recent"]
        self.assertTrue(one["favorite"] and two["current"])
        self.assertFalse(one["current"])
        self.assertEqual(Catalog(self.catalog).resolve(key), a.root)
        b.change({"action": "forget", "id": key})
        with self.assertRaises(ValueError):
            Catalog(self.catalog).resolve(key)
        self.assertTrue(a.root.exists())

    def test_no_grants_or_history_leak_across_projects(self):
        a, first = self.open("a")
        b, _ = self.open("b")
        prefs = {"test_profile":"pytest", "max_reworks":2, "isolated":True}
        a.change({"action":"preferences", "preferences":prefs})
        for extra in [{"approval_mode":"smart"}, {"max_reworks":True}, {"isolated":1}, {"test_profile":"exec"}]:
            with self.assertRaises(ValueError):
                a.change({"action":"preferences", "preferences":prefs | extra})
        rid, _ = first.create("one", "a", "first", "local")
        with first.db:
            first.state(rid, "waiting")
        self.assertEqual(a.view()["inbox"][0]["id"], rid)
        self.assertEqual(b.view()["inbox"], [])
        self.assertEqual(b.preferences(), DEFAULTS)
        first.db.close()
        self.assertEqual(self.open("a")[0].preferences(), prefs)

    def test_recent_limit_preserves_pinned_directory(self):
        a, _ = self.open("pinned")
        a.change({"action":"favorite", "id":a.view()["recent"][0]["id"], "favorite":True})
        for i in range(15):
            a.catalog.remember(self.base / str(i))
        self.assertEqual(len(a.view()["recent"]),13)
        self.assertTrue(a.view()["recent"][0]["current"])

    def test_refresh_keeps_live_inbox_while_shared_catalog_is_locked(self):
        a, first = self.open("A")
        b, _ = self.open("B")
        rid, _ = first.create("sample", "first", "test", "local")
        with first.db:
            first.state(rid, "waiting")
        with closing(sqlite3.connect(self.catalog)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            writer.execute("UPDATE projects SET favorite=1 WHERE path=?", (str(b.root),))
            snapshot = a.view()
            self.assertEqual([r["id"] for r in snapshot["inbox"]], [rid])
            self.assertEqual(next(r for r in snapshot["recent"] if r["current"])["pending"], 1)
            writer.commit()
            writer.execute("BEGIN EXCLUSIVE")
            snapshot = a.view()
            self.assertEqual([r["id"] for r in snapshot["inbox"]], [rid])
            self.assertEqual(snapshot["recent"], [])
            writer.rollback()
            self.assertEqual(writer.execute("SELECT pending FROM projects WHERE path=?", (str(a.root),)).fetchone()[0], 0)
            self.assertEqual(len(a.view()["recent"]), 2)
            self.assertEqual(writer.execute("SELECT pending FROM projects WHERE path=?", (str(a.root),)).fetchone()[0], 1)

    def test_badges_share_path_probe_but_refresh_after_expiry(self):
        hub, _ = self.open("tools")
        with patch("miao.workspace_hub.shutil.which", return_value=None) as which:
            self.assertFalse(any(item["available"] for item in hub.view()["environment"]))
            which.return_value = "new tool"
            self.assertFalse(any(item["available"] for item in hub.view()["environment"]))
            self.assertEqual(which.call_count, 5)
            hub._environment_until = 0
            self.assertTrue(all(item["available"] for item in hub.view()["environment"]))
            self.assertEqual(which.call_count, 10)
