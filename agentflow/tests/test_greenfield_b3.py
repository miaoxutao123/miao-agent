"""Offline tests of evidence handling. The fixture source is never imported."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import greenfield_b3 as g
import greenfield_b3_rework as rework
import greenfield_b3_ui as ui
import greenfield_b3_verify as verifier


class Scripted:
    def __init__(self):
        self.calls = []
        self.invalid = None
        self.models = {g.QWEN: dict(local_strata=True),
                       **{m: dict(via_proxy=True) for m in (g.KIMI, g.SOL, g.TERRA)}}

    def __call__(self, path, body=None):
        if path == "models":
            return self.models
        assert path == "project/propose"
        stage = next(s for s, task in g.TASKS.items() if task in body["prompt"])
        model = next(m for s, _, m in g.STAGES if s == stage) if body["synthetic"] else g.QWEN
        source = {"plan": "opaque-plan", "cases": "opaque-test", "review": "FIX\nverify GUI",
                  "conversations.py": "```python\nraise Exception('never import')\ndef parse(data): pass\n```",
                  "archive.py": "\n".join(f"def {x}(): pass" for x in ("search", "delete", "set_favorite", "import_data")),
                  "app.py": "def main(db): pass"}
        self.calls.append((stage, model, body))
        return dict(model=model, via_proxy=model != g.QWEN, request=str(len(self.calls)), usage={},
                    text="bad python !?" if self.invalid == stage else source[stage])


class Greenfield(unittest.TestCase):
    def setUp(self):
        runtime = g.ROOT / ".runtime"
        runtime.mkdir(exist_ok=True)
        g.safe(runtime, True)
        tmp = self.enterContext(tempfile.TemporaryDirectory(dir=runtime))
        self.enterContext(patch.object(g, "ROOT", Path(tmp).resolve()))
        self.enterContext(redirect_stdout(StringIO()))
        self.api = Scripted()

    def test_four_models_and_review_context(self):
        base = g.setup("sample", True, True)
        data, checkpoint = g.drive(base, self.api, stop_after="cases")
        self.assertEqual(list(data), ["plan", "cases"])
        self.assertFalse(list((base / "repo").iterdir()))
        self.assertEqual(g.replay(base)[3], checkpoint)
        data, chain = g.drive(base, self.api)
        payload = g.materialize(base, data, chain, write=True)
        self.assertFalse(payload["executed"])
        self.assertEqual(set(payload["files"]), set(g.FILES))
        self.assertEqual([m for _, m, _ in self.api.calls], [g.SOL, g.KIMI, g.QWEN, g.QWEN, g.QWEN, g.TERRA])
        self.assertIn("opaque-test", self.api.calls[2][2]["prompt"])
        review = self.api.calls[-1][2]["prompt"]
        self.assertIn("never import", review)
        self.assertNotIn("opaque-test", review)
        self.assertNotIn("opaque-plan", review)
        self.assertEqual(payload, g.materialize(base, data, chain))
        source, pin = verifier.checked(base, payload["bundle_sha256"])
        self.assertEqual(pin, chain)
        self.assertEqual(source["archive.py"], data["archive.py"].encode())
        with patch.object(verifier, "invoke") as invoke:
            with self.assertRaises(ValueError):
                verifier.verify(base, "0"*64)
            invoke.assert_not_called()
        (base / "repo" / "archive.py").write_text("x", encoding="utf8")
        with self.assertRaises(ValueError):
            g.materialize(base, data, chain)

    def test_local_only_and_retry(self):
        base = g.setup("local", False, False)
        self.api.invalid = "archive.py"
        with self.assertRaises(ValueError):
            g.drive(base, self.api)
        with self.assertRaises(ValueError):
            g.drive(base, self.api)
        self.assertEqual(len(self.api.calls), 4)
        self.api.invalid = None
        g.drive(base, self.api, retry=True)
        self.assertTrue(all(m == g.QWEN and not b["synthetic"] for _, m, b in self.api.calls))
        self.assertEqual(g.replay(base)[2], 7)
        self.assertIn(b"bad python", (base / "events/04.response.json").read_bytes())

    def test_rejects_receipt_changes_and_wrong_routes(self):
        base = g.setup("resume", True, True)
        self.api.models[g.SOL]["via_proxy"] = False
        with self.assertRaises(ValueError):
            g.drive(base, self.api)
        self.assertFalse(self.api.calls)
        self.api.models[g.SOL]["via_proxy"] = True
        g.drive(base, self.api, stop_after="cases")
        prior = base / "events" / "01.response.json"
        prior.write_bytes(prior.read_bytes().replace(b"opaque-plan", b"changed"))
        with self.assertRaises(ValueError):
            g.drive(base, self.api)
        self.assertEqual(len(self.api.calls), 2)

    def test_interrupted_call_does_not_auto_replay(self):
        base = g.setup("restart", False, False)
        request = g.request(*g.replay(base)[:2], False)
        g.fresh(base / "events" / "01.request.json", g.encode(dict(previous=g.replay(base)[3], **request)))
        self.assertEqual(g.replay(base)[4], "unknown outcome")
        with self.assertRaises(ValueError):
            g.drive(base, self.api)
        self.assertFalse(self.api.calls)
        g.drive(base, self.api, retry=True, stop_after="plan")
        self.assertEqual(len(self.api.calls), 1)
        self.assertFalse((base / "events/01.response.json").exists())
        self.assertTrue((base / "events/02.response.json").is_file())

    def test_error_record_excludes_untrusted_message(self):
        base = g.setup("error", False, False)

        def failing(path, body=None):
            if path == "models":
                return self.api(path)
            raise RuntimeError("untrusted exception text")

        with self.assertRaises(ValueError):
            g.drive(base, failing)
        raw = (base / "events/01.response.json").read_bytes()
        self.assertNotIn(b"untrusted", raw)
        self.assertIn(b"RuntimeError", raw)
        self.assertEqual(g.replay(base)[4], "gateway outcome uncertain")

    def test_verifier_negative_controls(self):
        cases = verifier.assess(lambda ops: [[] for _ in ops], lambda: False, True)
        self.assertEqual(len(cases), 11)
        self.assertEqual([c["name"] for c in cases if c["passed"]], ["empty_database"])
        item = dict(id="x", source="claude", title="", text="", favorite=False)
        self.assertIn(("claude", "x"), verifier.results([item]))
        with self.assertRaises(ValueError):
            verifier.results([item, item])
        with self.assertRaises(ValueError):
            verifier.results([item | {"favorite": 0}])
        self.assertFalse(verifier.ordered("assistant user", "user", "assistant"))

    def test_unexpected_file_and_link(self):
        base = g.setup("evidence", False, False)
        answers, chain = g.drive(base, self.api)
        payload = g.materialize(base, answers, chain, write=True)
        target = base / "repo" / "app.py"
        # Some Windows volumes cannot create hard links. Exercise the same lstat rejection there.
        stat = target.lstat()
        for metadata in (dict(st_nlink=2), dict(st_nlink=1, st_file_attributes=g.stat.FILE_ATTRIBUTE_REPARSE_POINT)):
            with patch.object(Path, "lstat", return_value=SimpleNamespace(st_mode=stat.st_mode, **metadata)):
                with self.assertRaises(ValueError):
                    g.safe(target)
        (base / "repo/unexpected.py").touch()
        with self.assertRaises(ValueError):
            verifier.checked(base, payload["bundle_sha256"])

    def test_edit_parser_uses_original_offsets_and_rejects_overlaps(self):
        code = "def main(db):\n    x = 3\n    y = 4\n    return y\n"
        patch_text = "@@ 2 2\n    x = 5\n    z = 0\n@@ 4 4\n    return x + y + z"
        changed = rework.apply_edits("app.py", code, patch_text)
        self.assertIn("    z = 0\n    y = 4\n    return x + y + z", changed)
        for invalid in ("@@ 0 1\npass", "@@ 3 2\npass", "@@ 2 5\npass",
                        "@@ 2 2\n    pass\n@@ 2 3\n    pass", "@@ 1 4\npass",
                        "@@ 1 1\n    illegal indent", "a preface\n@@ 1 1\ndef main():"):
            with self.assertRaises((ValueError, SyntaxError)):
                rework.apply_edits("app.py", code, invalid)

    def test_rework_is_pinned_local_and_separate(self):
        before = {"plan": "unused-plan", "cases": "unused-cases",
                  "app.py": "def main(db):\n    pass\n", "archive.py": "# unchanged\n",
                  "conversations.py": "def parse(data): pass\n",
                  "review": "FIX\n**app.py**\nui note\n**conversations.py**\nparse note\n**archive.py**\ndb note"}
        base = g.folder("repair", True)
        (base / "repo").mkdir()
        (base / "events").mkdir()
        g.fresh(base / "rework.json", g.encode(rework.header("repair", ["app.py", "conversations.py"])))
        prompts = []

        def local(path, body=None):
            if path == "models":
                return self.api(path)
            self.assertFalse(body["synthetic"])
            prompts.append(body["prompt"])
            return dict(model="qwen4", request=str(len(prompts)), via_proxy=False, usage={},
                        text="@@ 2 2\n    return None" if len(prompts) == 1 else "@@ 0 0\ninvalid")

        with patch.object(rework, "original", return_value=before):
            answers, chain, rejected = rework.process(base, api=local)
            self.assertIn("conversations.py", rejected)
            self.assertIn("ui note", prompts[0])
            self.assertNotIn("parse note", prompts[0])
            self.assertNotIn("unused-plan", prompts[0])
            self.assertEqual(before["app.py"], "def main(db):\n    pass\n")
            payload = g.materialize(base, answers, chain, write=True)
            source, checked_chain = verifier.checked(base, payload["bundle_sha256"])
            self.assertEqual(chain, checked_chain)
            self.assertEqual(source["app.py"], b"def main(db):\n    return None\n")
            self.assertEqual(source["conversations.py"], before["conversations.py"].encode())
            evidence = base / "events/01.response.json"
            evidence.write_bytes(evidence.read_bytes().replace(b"return None", b"return True"))
            with self.assertRaises(ValueError):
                verifier.checked(base, payload["bundle_sha256"])

    def test_scope(self):
        for run in ("../../other", "a\\b", "a:b", ".", "con", "aux", "com1", "D:/elsewhere"):
            with self.assertRaises(ValueError):
                g.setup(run, False, False)
        base = g.setup("same", False, False)
        with self.assertRaises(FileExistsError):
            g.setup("same", False, False)
        (base / "repo" / "different.py").touch()
        with self.assertRaises(ValueError):
            g.drive(base, self.api)
        self.assertFalse(self.api.calls)

    def test_library_inspection_only_hashes_three_source_files(self):
        library = g.ROOT / "library"
        library.mkdir()
        for name in (*g.FILES, "extras.py"):
            (library / name).write_bytes(b"raise Exception()\r\n")
        source, hashes, pin = ui.library_source()
        self.assertEqual(set(source), set(g.FILES))
        self.assertEqual(hashes["app.py"], g.digest(b"raise Exception()\r\n"))
        self.assertEqual(pin, g.digest(g.encode(hashes)))
        with patch.object(ui, "run_ui") as launch:
            with self.assertRaises(ValueError):
                ui.assess_reviewed(source, "0"*64, library, "library", False)
            launch.assert_not_called()
        g.ast.parse(ui.DRIVER)

    def test_ui_assertions_detect_stale_or_empty_text(self):
        marked = dict(claude=True, chatgpt=False)
        selected = dict(labels=["Orchid"], detail="北岸 第二段", stored=marked)
        blank = dict(labels=[], detail="", stored={"chatgpt": False})
        snapshots = {"import": dict(labels=["Orchid", "行程"], stored=dict(claude=False, chatgpt=False)),
                     "search": selected, "favorite": selected, "cancel": selected,
                     "delete": blank, "empty": blank, "remaining": dict(labels=["行程"], detail="海风")}
        result = dict(snapshots=snapshots, confirms=[False, True], errors=[])
        self.assertEqual([r["passed"] for r in ui.evaluate(result)], [True]*8)
        snapshots["empty"] = blank | {"detail": "old text"}
        snapshots["search"] = selected | {"detail": ""}
        result["confirms"] = [True, True]
        self.assertEqual({r["name"] for r in ui.evaluate(result) if not r["passed"]},
                         {"ui_query_read", "ui_clear_stale", "ui_cancel_delete", "ui_confirm_delete"})
