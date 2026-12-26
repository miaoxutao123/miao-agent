"""No model, network, or execution of submitted Python source."""
import asyncio
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import blind_beta2 as bench


class ScriptedGateway:
    """Supply deterministic fixture responses to the ordinary location and drafting functions."""
    def __init__(self, *answers):
        self.answers = iter(answers)
        self.messages = []

    async def info(self, _):
        return {"qwen4": {"local_strata": True}}

    async def measure(self, *_):
        return dict(input_tokens=2000, max_output_tokens=1000, window_tokens=32000)

    async def generate(self, rid, model, messages, tools):
        self.messages.append(messages)
        return {"content": json.dumps(next(self.answers))}, "qwen4", {}


class BlindBeta2(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures, cls.manifest = bench.freeze()

    def test_frozen_cases_and_independent_controls(self):
        self.assertEqual(self.manifest, bench.MANIFEST)
        self.assertEqual(len({m["repo"] for _, _, m in self.fixtures.values()}), 8)
        for result in bench.controls(self.fixtures):
            tests = result["controls"]
            self.assertEqual(tests["original"]["behavior_sha256"], tests["alternative"]["behavior_sha256"])
            self.assertIn("witness", tests["wrong"])
            self.assertFalse(tests["side_effect"]["ok"])

    def test_expression_boundary_and_types(self):
        fixture = self.fixtures["h11"]
        issue, files, _ = fixture
        for code in ("host_count > 1 # text", "host_count.real > 1", "host_count // 0",
                     "host_count ** 8", "host_count > 1\n        if True", "True", "int(host_count) > 1"):
            self.assertFalse(bench.score(fixture, bench.replacement(issue, files, code))["ok"], code)
        edit = bench.replacement(issue, files, issue.original)
        edit[0]["new"] += "        pass\n"
        self.assertEqual(bench.score(fixture, edit)["reason"], "outside_expression")
        self.assertFalse(bench.score(fixture, edit * 2)["ok"])
        edit[0]["line"] += 1
        self.assertEqual(bench.score(fixture, edit)["reason"], "stale_edit")
        fixture = self.fixtures["httpx"]
        issue, files, _ = fixture
        # In Python True == 1. Semantic scoring still requires the expected numeric type.
        result = bench.score(fixture, bench.replacement(issue, files, "self.status_code < 200"))
        self.assertEqual(result["checked"], 1)
        self.assertIs(result["witness"]["got"], True)

    def test_proposal_and_prompt_reconstruction(self):
        fixture = self.fixtures["h11"]
        issue, files, _ = fixture
        sites = bench.source_patch.symbols(files)
        site = next(i for i, s in enumerate(sites) if s.path == issue.path and s.first <= issue.line <= s.last)
        addresses, _ = bench.source_patch.windows(sites, [site], files, issue.task)
        number = next(n for n, (s, line) in addresses.items() if s.path == issue.path and line == issue.line)
        answer = {"edits": [{"first": number, "last": number, "code": "if host_count >= 2:"}]}
        for retry in (False, True):
            gateway = ScriptedGateway({"sites": [site]}, answer)
            with TemporaryDirectory() as folder:
                path = Path(folder) / "run.json"
                path.with_suffix(".drafts").mkdir()
                row = asyncio.run(bench.trial(gateway, fixture, path, retry))
                self.assertTrue(row["ok"])
                self.assertEqual(row["reason"], "equivalent")
                bench.check_prompts(issue, files, row["trace"], retry)
                self.assertEqual(bench.FEEDBACK in gateway.messages[-1][-1]["content"], retry)
                with self.assertRaisesRegex(ValueError, "blind prompt"):
                    bench.check_prompts(issue, files, row["trace"], not retry)

    def test_offline_replay_checks_artifacts_scores_and_parent(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "round.json"
            path.with_suffix(".drafts").mkdir()
            keys = [i.repo for i in bench.ISSUES]
            rows = [asyncio.run(bench.trial(ScriptedGateway({}), self.fixtures[k], path, False)) for k in keys]
            report = dict(schema="miao.blind.beta2", mutation="synthetic", iteration=1, manifest=self.manifest,
                          complete=True, mode="strata", planned=keys, samples=rows, passed=0)
            path.write_text(json.dumps(report), encoding="utf8")
            self.assertEqual(bench.schedule(path, self.fixtures), keys)
            with self.assertRaisesRegex(ValueError, "invalid blind cohort"):
                bench.replay(path, self.fixtures, partial=True)
            partial = report | {"samples": rows[:2], "complete": False}
            bench.checkpoint(path, partial)
            self.assertEqual(len(bench.replay(path, self.fixtures, partial=True)["samples"]), 2)
            with self.assertRaisesRegex(ValueError, "invalid blind cohort"):
                bench.schedule(path, self.fixtures)
            bench.checkpoint(path, partial | {"samples":rows[1:3]})
            with self.assertRaisesRegex(ValueError, "invalid blind cohort"):
                bench.replay(path, self.fixtures, partial=True)
            report["passed"] = 1
            path.write_text(json.dumps(report), encoding="utf8")
            with self.assertRaisesRegex(ValueError, "invalid score"):
                bench.replay(path, self.fixtures)
            bench.artifact(path, keys[0]).write_text("[]", encoding="utf8")
            with self.assertRaisesRegex(ValueError, "changed artifact"):
                bench.replay(path, self.fixtures)


if __name__ == "__main__":
    unittest.main()
