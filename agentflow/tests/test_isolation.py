"""Only disposable local Git repositories. Never use the user's checkout."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from miao.isolation import Isolation, git
from miao.store import Conflict


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class IsolationTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root, self.state = base / "src", base / "state"
        self.root.mkdir()
        git(self.root, "init", "-q", "--template=")
        self.iso = Isolation(self.root, self.state)
        self.key = "c" * 32

    def create(self):
        self.iso.create(self.key)
        return self.iso.workspace(self.key)

    def test_external_hardlink_is_not_copied(self):
        external = self.root.parent / "outside.py"
        external.write_bytes(b"private")
        try:
            (self.root / "inside.py").hardlink_to(external)
        except OSError as exc:
            self.skipTest(str(exc))
        self.assertFalse((self.create() / "inside.py").exists())

    def test_staged_dirty_deleted_and_untracked_without_inheriting_local_config(self):
        source = self.root / "calc.py"
        removed = self.root / "removed"
        source.write_bytes(b"value = 1\n")
        removed.write_bytes(b"old")
        (self.root / ".gitignore").write_bytes(b"ignored.log\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "base")
        source.write_bytes(b"value = 2\n")
        git(self.root, "add", "calc.py")
        source.write_bytes(b"value = 3\n")
        removed.unlink()
        (self.root / "中文 file.py").write_bytes(b"new")
        (self.root / "ignored.log").write_bytes(b"ignored")
        (self.root / ".gitattributes").write_bytes(b"*.py filter=test\n")
        for key in ("core.fsmonitor", "filter.test.clean", "filter.test.process"):
            git(self.root, "config", key, "echo wrong > unexpected")
        index = self.root / ".git/index"
        config = self.root / ".git/config"
        before = (digest(index), digest(config))
        work = self.create()
        self.assertTrue((work / ".git").is_file())
        self.assertFalse((self.root / ".git/worktrees").exists())
        self.assertEqual(git(work, "show", "HEAD:calc.py"), b"value = 1\n")
        self.assertEqual(git(work, "show", ":calc.py"), b"value = 2\n")
        self.assertEqual((work / "calc.py").read_bytes(), b"value = 3\n")
        self.assertEqual((work / "中文 file.py").read_bytes(), b"new")
        self.assertFalse((work / "removed").exists())
        self.assertFalse((work / "ignored.log").exists())
        self.assertEqual(self.iso.preview(self.key, {})["files"], [])
        self.assertEqual((digest(index), digest(config)), before)
        self.assertFalse((self.root / "unexpected").exists())
        self.assertNotIn("filter", (work.parent / "repo/.git/config").read_text())

    def test_secrets_build_outputs_and_nested_repos_are_absent_even_from_private_history(self):
        for name in [".env", "credentials.json", "secrets.yaml", "key.pem", "node_modules/a.js", "dist/app"]:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"private")
        git(self.root, "add", "-f", "-A")
        git(self.root, "commit", "-qm", "private paths")
        nested = self.root / "nested"
        nested.mkdir()
        git(nested, "init", "-q", "--template=")
        (nested / "source.py").write_bytes(b"nested")
        try:
            (self.root / "linked").symlink_to(self.root / "key.pem")
        except OSError:
            pass  # Windows without Developer Mode may prohibit symlink creation.
        work = self.create()
        self.assertEqual([p.name for p in work.iterdir()], [".git"])
        self.assertEqual(git(work, "ls-tree", "-r", "HEAD"), b"")
        reasons = {f["path"]: f["reason"] for f in self.iso.info(self.key)["skipped"]}
        self.assertEqual(reasons[".env"], "private")
        self.assertEqual(reasons["node_modules/a.js"], "dependency_or_build")
        self.assertEqual(reasons["nested"], "nested_repository")
        if (self.root / "linked").is_symlink():
            self.assertEqual(reasons["linked"], "link")

    def test_unborn_repository_and_reopened_worktree_publish_receipted_changes_only(self):
        existing = self.root / "main.py"
        existing.write_bytes(b"x = 1\r\n")
        work = self.create()
        self.assertIsNone(self.iso.info(self.key)["head"])
        (work / "main.py").write_bytes(b"x = 2\r\n")
        (work / "test_main.py").write_bytes(b"pass\n")
        (work / "other").write_bytes(b"test side effect")
        (work / "build").mkdir()
        (work / "build/bin").write_bytes(b"artifact")
        allowed = {p: digest(work / p) for p in ("main.py", "test_main.py")}
        opened = Isolation(self.root, self.state)
        self.assertEqual(opened.workspace(self.key), work)
        self.assertEqual(opened.list(), [opened.info(self.key)])
        preview = opened.preview(self.key, allowed)
        entries = {f["path"]: f for f in preview["files"]}
        self.assertEqual(set(entries), {"main.py", "test_main.py", "other"})
        self.assertEqual(entries["other"]["reason"], "unrecorded")
        review = opened.preview(self.key, allowed, recorded_only=True)
        self.assertNotIn("other", [f["path"] for f in review["files"]])
        self.assertNotIn("b/other", review["diff"])
        self.assertTrue(entries["main.py"]["eligible"])
        self.assertIn("-x = 1", preview["diff"])
        self.assertEqual(opened.edits(self.key, allowed), [
            {"path": "main.py", "expected_sha256": digest(existing), "old": "x = 1\r\n", "new": "x = 2\r\n"},
            {"path": "test_main.py", "expected_sha256": "new", "old": "", "new": "pass\n"}])
        self.assertEqual(existing.read_bytes(), b"x = 1\r\n")
        self.assertFalse((self.root / "test_main.py").exists())

    def test_changed_source_or_edited_receipt_cannot_be_published(self):
        original = self.root / "file.txt"
        original.write_bytes(b"before\n")
        work = self.create()
        file = work / "file.txt"
        file.write_bytes(b"after\n")
        allowed = {"file.txt": digest(file)}
        file.write_bytes(b"test process changed it")
        with self.assertRaisesRegex(Conflict, "version_changed"):
            self.iso.edits(self.key, allowed)
        file.write_bytes(b"after\n")
        original.write_bytes(b"user edit\n")
        with self.assertRaisesRegex(Conflict, "source_changed"):
            self.iso.edits(self.key, allowed)
        original.write_bytes(b"before\n")
        (work.parent / "base/file.txt").write_bytes(b"modified")
        with self.assertRaisesRegex(Conflict, "baseline changed"):
            self.iso.edits(self.key, allowed)

    def test_new_files_must_respect_source_exclusions_and_existing_directories(self):
        info = self.root / ".git/info"
        info.mkdir(exist_ok=True)
        (info / "exclude").write_bytes(b"ignored.log\n")
        work = self.create()
        (work / "ignored.log").write_bytes(b"do not publish")
        (work / "fresh").mkdir()
        (work / "fresh/tool.py").write_bytes(b"pass")
        allowed = {name: digest(work / name) for name in ("ignored.log", "fresh/tool.py")}
        preview = self.iso.preview(self.key, allowed)
        self.assertNotIn("do not publish", preview["diff"])
        self.assertEqual(preview["files"][0]["reason"], "missing_parent")
        for path, version in allowed.items():
            with self.assertRaises(Conflict):
                self.iso.edits(self.key, {path: version})

    def test_newline_only_change_and_replaced_source_are_checked(self):
        target = self.root / "main.py"
        target.write_bytes(b"x = 1\r\n")
        work = self.create()
        (work / "main.py").write_bytes(b"x = 1\n")
        allowed = {"main.py": digest(work / "main.py")}
        diff = self.iso.preview(self.key, allowed)["diff"]
        self.assertIn("-x = 1\r\n+x = 1\n", diff)
        target.unlink()
        target.mkdir()
        with self.assertRaisesRegex(Conflict, "source_changed"):
            self.iso.edits(self.key, allowed)

    def test_limited_preview_and_single_batch_publication(self):
        work = self.create()
        (work / "large").write_bytes(b"x" * 70000)
        allowed = {"large": digest(work / "large")}
        preview = self.iso.preview(self.key, allowed)
        self.assertTrue(preview["truncated"])
        self.assertLessEqual(len(preview["diff"].encode()), 8192)
        with self.assertRaisesRegex(Conflict, "one edit_files"):
            self.iso.edits(self.key, allowed)
        with self.assertRaises(Conflict):
            self.iso.edits(self.key, {"../manifest.json": "x"})

    def test_cleanup_requires_own_marker_and_never_reuses_existing_directory(self):
        work = self.create()
        other = work.parent.parent / "other"
        other.mkdir()
        marker = other / "manifest.json"
        copied = json.loads((work.parent / "manifest.json").read_text(encoding="utf-8"))
        marker.write_text(json.dumps(copied))
        with self.assertRaises(Conflict):
            self.iso.create(self.key)
        for key in ["..", "other", "../src", self.key + "/work"]:
            with self.assertRaises(Conflict):
                self.iso.discard(key)
        self.assertTrue(self.iso.discard(self.key)["discarded"])
        self.assertFalse(work.parent.exists())
        self.assertTrue(marker.is_file())
        self.assertTrue((self.root / ".git/config").is_file())
