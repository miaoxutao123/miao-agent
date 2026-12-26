"""Release gate decisions with fake GitHub responses. Never use the runner's token."""
from hashlib import sha256
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / "scripts"), *sys.path]):
    import github_release as gate


class GitHubRelease(unittest.TestCase):
    tag = "v2.3.4"
    sha = "a" * 40

    def setUp(self):
        self.enterContext(patch.dict(os.environ, GITHUB_REF="refs/heads/main", GITHUB_SHA=self.sha,
                                     GITHUB_EVENT_NAME="workflow_dispatch"))
        self.enterContext(patch.object(gate, "tagged_commit", return_value=self.sha))
        self.enterContext(patch.object(gate, "api", side_effect=self.api))
        self.audit = self.enterContext(patch.object(gate.release_check, "check"))
        self.ci = "success"
        self.commit = self.sha
        self.main = iter((self.sha, self.sha))
        self.changes = []
        self.edited = False
        self.assets = [dict(id=i, name=n, state="uploaded", digest="sha256:" + sha256(n.encode()).hexdigest())
                       for i, n in enumerate(gate.release_check.asset_names(self.tag))]
        self.release = dict(id=42, tag_name=self.tag, name="Miao", body="tested", draft=True,
                            prerelease=False, assets=self.assets, html_url="local-fixture")

    def api(self, path, *args, output=None):
        if path.startswith("actions/workflows/check.yml/runs?"):
            return {"workflow_runs": [dict(head_sha=self.sha, conclusion=self.ci)]}
        if path == "git/ref/heads/main":
            return {"object": {"sha": next(self.main)}}
        if path == "commits/" + self.tag:
            return {"sha": self.commit}
        if path == "releases/tags/" + self.tag:
            return self.release | {"draft": False}
        if path.startswith("releases?"):
            return [[self.release]]
        if path.startswith("releases/assets/"):
            output.write_bytes(self.assets[int(path.rsplit("/", 1)[-1])]["name"].encode())
            return
        self.assertEqual(path, "releases/42")
        if not args:
            return self.release | {"body": "changed"} if self.edited else self.release
        self.changes.append(args)
        return self.release | {"draft": False}

    def test_verify_is_read_only(self):
        gate.run(self.tag)
        self.audit.assert_called_once()
        self.assertEqual(self.changes, [])

    def test_promotion_requires_successful_ci_on_same_commit(self):
        for self.ci, self.commit in (("failure", self.sha), (None, self.sha), ("success", "b" * 40)):
            with self.assertRaises(ValueError):
                gate.run(self.tag, True)
        self.audit.assert_not_called()
        self.assertEqual(self.changes, [])

    def test_changed_draft_or_attachment_cannot_be_published(self):
        self.edited = True
        with self.assertRaisesRegex(ValueError, "changed"):
            gate.run(self.tag, True)
        self.edited = False
        self.main = iter((self.sha,))
        self.assets[0]["digest"] = "sha256:" + "0" * 64
        with self.assertRaisesRegex(ValueError, "digest"):
            gate.run(self.tag, True)
        self.assertEqual(self.changes, [])

    def test_tag_or_branch_mismatch_stops_before_fetch(self):
        with self.assertRaises(ValueError):
            gate.run("../main")
        with patch.dict(os.environ, GITHUB_REF="refs/heads/other"), self.assertRaises(ValueError):
            gate.run(self.tag, True)
        gate.api.assert_not_called()

    def test_main_advances_during_download(self):
        self.main = iter((self.sha, "c" * 40))
        with self.assertRaisesRegex(ValueError, "remote main"):
            gate.run(self.tag, True)
        self.audit.assert_called_once()
        self.assertEqual(self.changes, [])

    def test_promotion_updates_only_the_verified_draft(self):
        gate.run(self.tag, True)
        self.audit.assert_called_once()
        self.assertEqual(self.changes, [("--method", "PATCH", "-F", "draft=false", "-F", "prerelease=false")])
