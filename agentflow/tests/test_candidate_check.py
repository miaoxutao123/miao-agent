"""Public-only selection, exact content identities and post-selection grading."""
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from miao.candidates import changed_lines, patch_sha256, rank
from miao.contest import inspect
from miao.isolation import Isolation, git
from miao.store import Conflict

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / "scripts"), *sys.path]):
    import candidate_check as check
    import candidate_report as report


def approved(key, **updates):
    return {"id": key, "files": {"a.py": "a" * 64}, "approved": True,
            "test": "pass", "review": "pass", "changed_lines": 1} | updates


class CandidateEvidence(unittest.TestCase):
    def test_count_replacements_insertions_deletions_and_line_endings(self):
        self.assertIs(check.changed_lines, changed_lines)
        for before, after, expected in (("a\nb\n", "a\nc\n", 1), ("old\n", "first\nsecond\n", 2),
                                        ("x\ny\nz\n", "x\nz\n", 1), ("same", "same", 0),
                                        ("", "new\nnext", 2), ("x\r\n", "x\n", 1), ("x", "x\n", 1)):
            self.assertEqual(changed_lines(before, after), expected)
            self.assertEqual(changed_lines(after, before), expected)
        repeat = "line\n" * 20_000
        self.assertEqual(changed_lines(repeat + "a\n" + repeat, repeat + "b\n" + repeat), 1)
        self.assertIsNone(changed_lines(repeat, "other\n" * 20_000))

    def test_comparison_and_benchmark_measure_same_text_beyond_diff_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root = base / "src"
            root.mkdir()
            git(root, "init", "-q", "--template=")
            before = {"a.py": "x" * 9500 + "\r\n", "b.py": "keep\nchange\n"}
            after = {"a.py": "y" * 9500 + "\r\n", "b.py": "keep\nfirst\nsecond\n"}
            for path, text in before.items():
                (root / path).write_bytes(text.encode())
            iso = Isolation(root, base / "state")
            rid = "f" * 32
            iso.create(rid)
            work = iso.workspace(rid)
            for path, text in after.items():
                (work / path).write_bytes(text.encode())
            bench = check.Contest(SimpleNamespace(seed=lambda: before))
            bench.strategy = "baseline"
            sample = {}
            bench.reserve(sample, after)
            versions = sample["patch"]["files"]
            ordinary = iso.preview(rid, versions, recorded_only=True)
            self.assertTrue(ordinary["truncated"])
            self.assertTrue(ordinary["diff"])
            row = {"id": rid, "files": versions}
            with patch("miao.isolation.diff_text", side_effect=AssertionError("no display diff for metrics")):
                inspect(iso, [row])
            self.assertEqual(row["changed_lines"], 3)
            self.assertEqual(row["changed_lines"], sample["patch"]["changed_lines"])
            self.assertEqual(iso.preview(rid, versions, recorded_only=True), ordinary)
            (root / "b.py").write_bytes(b"owner update\n")
            changed = {"id": rid, "files": versions}
            inspect(iso, [changed])
            self.assertEqual(changed["issue"], "source_changed")
            (work / "a.py").write_bytes(b"altered after receipt\n")
            with self.assertRaises(Conflict):
                inspect(iso, [{"id": rid, "files": versions}])

    def test_all_names_and_digests_participate_in_patch_identity(self):
        files = {"a.py": "a" * 64, "路径/b.py": "b" * 64}
        self.assertEqual(patch_sha256(files), patch_sha256(dict(reversed(files.items()))))
        for other in ({"a.py": "a" * 64}, files | {"路径/b.py": "c" * 64},
                      {"a.py": "a" * 64, "b.py": "b" * 64}):
            self.assertNotEqual(patch_sha256(files), patch_sha256(other))
        self.assertIsNone(patch_sha256({}))
        with self.assertRaises(ValueError):
            patch_sha256({"a.py": "short"})

    def test_unknown_evidence_cannot_inherit_from_another_run(self):
        individually_invalid = [approved("first", review="unknown"), approved("second", test="unknown"),
                                approved("no", approved=False), approved("empty", files={}),
                                approved("blocked", issue="uncertain"), approved("red", test="fail"),
                                approved("returned", review="changes_requested")]
        out = rank(individually_invalid)
        self.assertIsNone(out["selected"])
        self.assertFalse(any(x["eligible"] for x in out["ranked"]))
        out = rank(individually_invalid + [approved("accepted")])
        self.assertEqual(out["selected"], "accepted")
        self.assertEqual([x["id"] for x in out["ranked"] if x["eligible"]], ["accepted"])
        self.assertEqual((out["distinct"], out["duplicates"]), (1, 6))

    def test_public_ranking_ignores_hidden_labels_and_prefers_small_complete_changes(self):
        items = [approved("large", files={"b.py": "b" * 64}, changed_lines=8),
                 approved("small"), approved("later"), approved("equal", files={"a.py": "c" * 64})]
        decision = rank(items)
        self.assertEqual(decision["selected"], "small")
        self.assertEqual(decision, rank([item | {"oracle_ok": item["id"] == "large", "truth": True}
                                         for item in items]))
        duplicate = next(x for x in decision["ranked"] if x["id"] == "later")
        self.assertEqual((duplicate["duplicate_of"], duplicate["eligible"]), ("small", False))

    def test_invalid_evidence_fails_before_ranking(self):
        for update in ({"approved": 1}, {"test": "ok"}, {"changed_lines": -1}, {"review": "maybe"}):
            with self.assertRaises(ValueError):
                rank([approved("bad", **update)])
        with self.assertRaises(ValueError):
            rank([approved("x"), approved("x")])


class ProposalEvidence(unittest.TestCase):
    def setUp(self):
        self.case = check.fixture("pointer_index")
        self.round = check.Contest(self.case)
        self.path, = self.case.faults
        self.original = self.case.seed()[self.path]
        self.old = self.case.faults[self.path].broken

    def body(self, old, new):
        return {"name": "edit_files", "arguments": {"edits": [{
            "path": self.path, "old": old, "new": new, "expected_sha256": sha256(self.original.encode()).hexdigest()}]}}

    def test_refused_equivalent_ranges_are_deduplicated_without_saving_content(self):
        row = next(line for line in self.original.splitlines() if self.old in line)
        marker = "unknown_expression"
        proposals = [self.body(self.old, marker), self.body(row, row.replace(self.old, marker))]
        for key, body in zip(("baseline", "caller"), proposals):
            self.round.strategy = key
            sample = {}
            self.round.note(sample, body)
            with self.assertRaisesRegex(check.bench.Mismatch, "unapproved_variant"):
                check.bench.select(self.case, body)
            self.assertNotIn(marker, json.dumps(sample))
            self.assertNotIn(self.path, json.dumps(sample))
        self.assertEqual(sample["proposal"], {"basis": "content", "duplicate_of": "baseline"})
        self.assertFalse(self.round.images)

    def test_ambiguous_request_can_never_claim_an_approved_image(self):
        body = self.body("unmatched", "other")
        for key in ("baseline", "caller"):
            self.round.strategy = key
            sample = {}
            self.round.note(sample, body)
        self.assertEqual(sample["proposal"], {"basis": "request", "duplicate_of": "baseline"})
        self.assertTrue(self.round.reserve({}, self.case.originals))

    def test_only_one_identical_approval_and_no_shared_receipts(self):
        self.round.strategy = "baseline"
        self.assertTrue(self.round.reserve({}, self.case.originals))
        self.round.strategy = "caller"
        second = {"id": "caller", "candidates": [], "ok": False, "phase": "duplicate"}
        self.assertFalse(self.round.reserve(second, self.case.originals))
        view = check.evidence(second)
        self.assertEqual((view["approved"], view["test"], view["review"]), (False, "unknown", "unknown"))
        self.assertEqual(second["duplicate_of"], "baseline")


class ContestFlow(unittest.IsolatedAsyncioTestCase):
    async def simulate(self, *, reject_first=False, hidden_fail=False):
        case = check.fixture("pointer_index")
        keys, requests = [], []

        async def public(key, current, *args, contest):
            requests.append(current.prompt)
            row = {"id": key, "read_files": [], "usage": check.quality.meter([]), "elapsed_s": 1,
                   "phase": "complete", "ok": True, "candidates": [], "variants": {}}
            if reject_first and key == "baseline":
                return row | {"ok": False, "phase": "approval", "error": "unapproved_variant",
                              "proposal": {"basis": "content", "duplicate_of": None}}
            path, = case.faults
            index = int(key == "caller")
            self.assertTrue(contest.reserve(row, case.originals | {path: case.images(path)[index + 1]}))
            row["variants"][path] = index
            row["candidates"].append({"full_passed": True, "checks": [{"scope": "full", "passed": True}],
                                      "verdict": "pass", "oracle_ok": None})
            return row

        def choose(rows):
            self.assertTrue(all("truth" not in r and "oracle_ok" not in r and "variants" not in r for r in rows))
            keys.append("rank")
            return rank(rows)

        async def oracle(runner, case, image, job):
            self.assertEqual(keys[:2], ["rank", "rank"])
            keys.append(job)
            fail = hidden_fail and job == "truth-baseline"
            return {"passed": not fail, "triggered": ["INDEX"] if fail else [], "state": "failed" if fail else "succeeded"}

        with (patch.object(check.bench, "one", public), patch.object(check.bench, "verify_fixture", AsyncMock()),
              patch.object(check.bench, "probe", oracle), patch.object(check, "rank", choose)):
            result = await check.compete("pointer_index", case, check.STRATEGIES[:2], False, False)
        self.assertEqual(result["phase"], "complete")
        self.assertEqual(requests[0], case.prompt)
        self.assertNotEqual(requests[0], requests[1])
        for prompt in requests:
            for sensitive in ("jsonpointer.py", "get_part", "PROBE_", "fullmatch"):
                self.assertNotIn(sensitive, prompt)
        return result

    async def test_later_candidate_can_rescue_a_refusal(self):
        result = await self.simulate(reject_first=True)
        self.assertEqual(result["ranking"]["selected"], "caller")
        metrics = check.metrics([result])
        self.assertEqual((metrics["rescued"], metrics["single_passed"], metrics["selected_passed"]), (1, 0, 1))
        result["attempts"][0]["error"] = "<script>unsafe()</script>"
        meta = check.identity([("pointer_index", check.fixture("pointer_index"))], check.STRATEGIES[:2], False)
        html = report.render(meta | {"rounds": [result], "expected": 1, "finished": True,
                                     "strategies": ["baseline", "caller"]})
        self.assertNotIn("<script>", html)
        self.assertNotIn("PROBE_", html)
        self.assertIn("选中调用链", html)

    async def test_hidden_failure_does_not_change_the_winner(self):
        result = await self.simulate(hidden_fail=True)
        self.assertEqual(result["ranking"]["selected"], "baseline")
        self.assertFalse(result["selected_passed"])
        self.assertEqual(check.metrics([result])["missed"], 1)

    def test_setup_error_is_not_a_model_attempt(self):
        summary = check.metrics([{"phase": "reference", "error": "probe_not_started", "attempts": [], "elapsed_s": 1}])
        self.assertEqual(summary["evaluated"], 0)
        self.assertIsNone(summary["single_rate"])
        self.assertEqual(summary["fixture_errors"]["probe_not_started"], 1)
