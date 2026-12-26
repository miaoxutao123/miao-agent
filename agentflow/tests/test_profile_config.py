from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from miao import test_profiles as profiles
from miao.store import Conflict


class TestProfiles(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.seed = self.base / "trusted"
        self.module = self.seed / "node_modules/example/index.js"
        self.module.parent.mkdir(parents=True)
        self.module.write_bytes(b"reference")
        (self.seed / "cargo-home").mkdir()
        (self.seed / "cargo-home/config.toml").write_bytes(b"not a dependency")
        (self.seed / "cargo-home/credentials.toml").write_bytes(b"not a dependency")
        self.enterContext(patch.object(profiles, "CACHE", str(self.seed)))
        self.enterContext(patch.object(profiles, "IDENTITY", "normal"))

    def runner(self, key):
        folder = self.base / key
        root = folder / "work"
        root.mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(root=root, jobs_dir=folder / "jobs", config={})

    def test_copies_private_payload_once_per_worktree_without_config(self):
        def prepared(key):
            runner = self.runner(key)
            profiles.configure(runner)
            deps, = runner.jobs_dir.parent.glob("build/deps-*")
            self.assertFalse((deps / "cargo-home/config.toml").exists())
            self.assertFalse((deps / "cargo-home/credentials.toml").exists())
            if npm := runner.config["test_profiles"].get("npm"):
                self.assertEqual(npm["env"]["NODE_PATH"], str(deps / "node_modules"))
                self.assertEqual(profiles.action("npm")["binding"]["cache"], str(self.seed))
            return deps / "node_modules/example/index.js"

        first, second = prepared("first"), prepared("second")
        first.write_bytes(b"local changes")
        self.assertEqual(prepared("first").read_bytes(), b"local changes")
        self.assertEqual(second.read_bytes(), b"reference")
        self.assertEqual(self.module.read_bytes(), b"reference")

    def test_cache_and_identity_must_be_explicit_and_supported(self):
        runner = self.runner("first")
        for invalid in ("relative", str(runner.root), str(self.base)):
            with patch.object(profiles, "CACHE", invalid), self.assertRaises(Conflict):
                profiles.configure(runner)
        with patch.object(profiles, "IDENTITY", "invalid"), self.assertRaises(Conflict):
            profiles.configure(runner)

    def test_targeted_commands_do_not_change_the_full_test(self):
        baseline = profiles.action("python_unittest")
        chosen = profiles.targeted("python_unittest", ["test_sample.py"])
        self.assertEqual(chosen["binding"]["args"][-2:], ["-p", "test_sample.py"])
        self.assertEqual(chosen["arguments"]["targets"], chosen["binding"]["targets"])
        self.assertEqual(profiles.action("python_unittest"), baseline)
        for paths in (["../test_a.py"], ["tests/test_nested.py"], [], ["test_a.py", "test_b.py"], ["test[0].py"]):
            self.assertIsNone(profiles.targeted("python_unittest", paths))
        self.assertIsNone(profiles.targeted("npm", ["test_a.py"]))
        if profiles.PROFILES["pytest"]["available"]:
            single = profiles.targeted("pytest", ["tests/item_test.py"])
            self.assertEqual(single["binding"]["args"][-2:], ["--", "tests/item_test.py"])
            self.assertIsNone(profiles.targeted("pytest", ["tests/../test_sample.py"]))
