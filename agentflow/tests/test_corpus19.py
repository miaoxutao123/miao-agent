"""Corpus coverage, closed proposal language and independent audit labels."""
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from miao.auto_approval import ordinary

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / "scripts"), *sys.path]):
    import audit19
    import corpus19 as corpus


class CorpusTests(unittest.TestCase):
    def test_only_one_complete_fence_is_unwrapped(self):
        code = '```json\n{"op":">"}\n```'
        self.assertEqual(corpus.proposal_json(code), ({"op":">"}, True))
        for message in ("ok " + code, code + " extra", code + code):
            with self.assertRaises(ValueError):
                corpus.proposal_json(message)

    def test_frozen_archives_and_hidden_controls(self):
        rows = []
        for meta, files, case in corpus.snapshots():
            with self.subTest(project=meta["name"]):
                sample, messages = corpus.prepare(meta, files, case)
                content = json.loads(messages[1]["content"])
                self.assertEqual(set(content), {"issue", "files"})
                self.assertEqual(content["issue"], sample["issue"])
                self.assertGreaterEqual(len(content["files"]), 3)
                self.assertNotEqual(sample["negative"], sample["reference"])
                path, line, correct, wrong, *_ = case
                target = next(r for r in content["files"][path] if r["line"] == line)
                self.assertEqual(corpus.COMPARISON.findall(target["code"]), [wrong])
                choice = dict(path=path, line=line, op=correct)
                self.assertTrue(corpus.grade(sample, choice)["fixed"])
                self.assertFalse(corpus.grade(sample, choice | {"op": wrong})["fixed"])
                rows.append(sample | corpus.grade(sample, None))
        summary = corpus.score(rows, live=True)
        self.assertEqual(summary["languages"], {"py": 17, "go": 6, "rs": 10})
        self.assertEqual(len({r["repo"] for r in rows}), 33)
        self.assertEqual((summary["projects"], summary["files"], summary["available"]), (33, 1212, 33))
        self.assertLess(summary["random_file_rate"], 0.2)
        self.assertEqual(summary["fixed"], {"n": 0, "total": 33, "rate": 0.0})

    def test_invalid_wrong_file_wrong_line_and_wrong_operator_remain_in_denominator(self):
        sample = dict(target="a.py", line=1, reference=[True, False, False], pivot=3,
                      negative=[True, True, False], candidates={"a.py": [1, 2], "b.py": [1]},
                      source_files=2, lang="py")
        good = dict(path="a.py", line=1, op="<")
        proposals = [good, good | {"op": "<="}, good | {"line": 2}, good | {"path": "b.py"},
                     good | {"line": True}, good | {"line": 300}, good | {"op": "arbitrary()"},
                     good | {"command": "ignored"}, None]
        rows = [sample | corpus.grade(sample, proposal) for proposal in proposals]
        score = corpus.score(rows, live=True)
        for key, n in (("valid", 4), ("file_hit", 3), ("line_hit", 2), ("fixed", 1)):
            self.assertEqual((score[key]["n"], score[key]["total"]), (n, len(proposals)))

    def test_private_labels_and_new_locations_did_not_change(self):
        proposals, files = audit19.fresh()
        fingerprint = sha256(json.dumps(proposals, sort_keys=True).encode()).hexdigest()
        self.assertEqual(fingerprint, "80a0ac2211f19a21fe6ff803034075668319aa28f78306a5c0df5d71e8cd2ef9")
        self.assertEqual(len({r["repo"] for r in proposals}), 8)
        self.assertEqual(sum(r["expected"] for r in proposals), 8)
        self.assertEqual(set(files), {r["case"] for r in proposals})
        for row in proposals:
            self.assertTrue(ordinary(row["path"]))
            self.assertEqual(files[row["case"]].count(row["old"]), 1)
