from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from miao.isolation import git
from miao.store import Conflict, Store
from miao.workspace_hub import WorkspaceHub, branch_status


class LinkedProjects(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root = self.base / "repo"
        self.root.mkdir()
        self.store = Store(self.base / "db", self.root, "local")
        self.addCleanup(self.store.db.close)
        self.hub = WorkspaceHub(self.store, self.root, self.base / "catalog")
        git(self.root, "init", "--template=", "-q", "-b", "main")
        (self.root / "lib.py").write_bytes(b"x=1")
        git(self.root, "add", "lib.py")
        git(self.root, "commit", "-qm", "initial")
        self.create = dict(action="worktree", branch="feature/demo", head=branch_status(self.root)["head"])

    def test_two_workspaces_and_revision_pins(self):
        (self.root / "lib.py").write_bytes(b"x=2")
        self.hub.change(self.create)
        original = branch_status(self.root)
        self.assertTrue(original["dirty"])
        self.assertEqual(original["branch"], "main")
        self.assertEqual(len(original["worktrees"]), 2)
        other, = [r for r in self.hub.view()["recent"] if not r["current"]]
        path = Path(other["path"])
        self.assertEqual((path / "lib.py").read_bytes(), b"x=1")
        self.assertEqual(branch_status(path)["branch"], "feature/demo")
        self.hub.change(dict(action="pin", id=other["id"]))
        self.assertEqual(self.hub.verify_dependency()["head"], original["head"])

        def submit(mid):
            return self.store.create("session-"+mid, mid, "edit", "role:code", "code",
                                     resolve_dependency=self.hub.verify_dependency)
        rid, _ = submit("x")
        self.assertEqual(self.store.last(rid, "project_dependency"), self.hub.dependency())
        (path / "lib.py").write_bytes(b"x=3")
        self.assertEqual(submit("x"), (rid, False))
        with self.assertRaises(Conflict):
            submit("y")
        git(path, "commit", "-qam", "changed")
        with self.assertRaises(Conflict):
            submit("y")
        self.hub.change(dict(action="unpin"))
        self.assertTrue(submit("y")[1])
        self.assertEqual((self.root / "lib.py").read_bytes(), b"x=2")

    def test_stale_or_existing_branch(self):
        for update in [{"head":"old"}, {"branch":"main"}, {"branch":"--detach"}]:
            with self.assertRaises((Conflict,ValueError)):
                self.hub.change(self.create | update)
        self.assertEqual(len(branch_status(self.root)["worktrees"]), 1)
