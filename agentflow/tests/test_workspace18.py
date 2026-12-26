import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from miao.engine import Engine
from miao.isolation import git
from miao.store import Conflict, Store
from miao.workspace_hub import WorkspaceHub, branch_status


class Projects(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.work = self.base / "demo"
        self.work.mkdir()
        self.store = Store(self.base / "owner.db", self.work, "strata")
        self.addCleanup(self.store.db.close)
        self.hub = WorkspaceHub(self.store, self.work)

    def test_branch_binds_head_and_current_activity(self):
        git(self.work, "init", "--template=", "-q", "-b", "main")
        file = self.work / "a.txt"
        file.write_bytes(b"initial")
        git(self.work, "add", "a.txt")
        git(self.work, "commit", "-m", "one")
        status = branch_status(self.work)
        self.assertEqual(status["branches"], ["main"])
        change = dict(action="branch", branch="topic/first", create=True, head=status["head"])
        self.hub.change(change)
        self.assertEqual(branch_status(self.work)["branch"], "topic/first")
        file.write_bytes(b"owner")
        back = change | dict(branch="main", create=False)
        with self.assertRaises(Conflict):
            self.hub.change(back)
        self.assertEqual(file.read_bytes(), b"owner")
        git(self.work, "commit", "-am", "two")
        with self.assertRaises(Conflict):
            self.hub.change(back)
        back["head"] = branch_status(self.work)["head"]
        for name in ("-f", "-C", "@", "HEAD", "x\0"):
            with self.assertRaises(ValueError):
                self.hub.change(change | dict(branch=name, head=back["head"]))
        run, _ = self.store.create("team", "one", "hello", "role:code")
        with self.assertRaises(Conflict):
            self.hub.change(back)
        with self.store.db:
            self.store.state(run, "completed")
        self.hub.change(back)
        self.assertEqual(branch_status(self.work)["branch"], "main")
        self.assertEqual(file.read_bytes(), b"initial")

    def test_legacy_catalog_inbox_is_an_aggregate(self):
        path = self.base / "catalog.db"
        with sqlite3.connect(path) as old:
            old.execute("CREATE TABLE projects(id TEXT PRIMARY KEY, path TEXT UNIQUE NOT NULL, favorite INTEGER DEFAULT 0, opened INTEGER)")
            old.execute("INSERT INTO projects VALUES('old',?,1,0)", (str(self.work),))
        old.close()
        hub = WorkspaceHub(self.store, self.work, path)
        rid, _ = self.store.create("one", "seed", "private summary", "role:main")
        with self.store.db:
            self.store.state(rid, "waiting")
        item, = hub.view()["recent"]
        self.assertTrue(item["favorite"])
        self.assertEqual((item["id"], item["pending"]), ("old", 1))
        self.assertGreater(item["observed_at"], 0)
        self.assertNotIn("private summary", str(item))

    def test_project_instructions_do_not_grant_or_change_active_runs(self):
        change = dict(action="instructions", instructions="use tabs")
        self.hub.change(change)
        args = ("s", "first", "do work", "model:qwen4")
        rid, _ = self.store.create(*args, project_instructions=self.hub.instructions())
        self.hub.change(change | {"instructions":""})
        self.assertFalse(self.hub.view()["instructions"])
        self.assertEqual(self.store.create(*args, project_instructions=self.hub.instructions()), (rid, False))
        self.assertIsNone(self.store.auto(rid))
        self.assertEqual(self.store.last(rid, "workspace_instructions"), "use tabs")
        for value in (None, True, "a" * 2001):
            with self.assertRaises(ValueError):
                self.hub.change(change | {"instructions":value})


class Routing(unittest.IsolatedAsyncioTestCase):
    async def test_preferences_only_reach_verified_local_context(self):
        messages = [dict(role="system", content="permissions"), dict(role="user",content="question")]
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            store = Store(root/"db", root, "s")
            try:
                rid, _ = store.create("s", "r", "request", "role:main")
                for alias, local in [("other", False), ("qwen4", False), ("qwen4", True)]:
                    count = dict(model=alias, count_method="strata", input_tokens=16, window_tokens=512, max_output_tokens=40)
                    gateway = SimpleNamespace(measure=AsyncMock(return_value=count),
                                              info=AsyncMock(return_value={alias:{"local_strata":local}}))
                    engine = SimpleNamespace(store=store, gateway=gateway, context_tokens=512, context_bytes=2048)
                    result, route = await Engine._fit_tokens(engine, store.run(rid), "r", messages, [], instructions="local note")
                    self.assertNotIn("local note", str(gateway.measure.await_args_list[0]))
                    self.assertEqual("local note" in result[0]["content"], local)
                    self.assertEqual(route, "model:"+alias)
                    self.assertEqual(gateway.measure.await_count, 1+int(local))
            finally:
                store.db.close()
