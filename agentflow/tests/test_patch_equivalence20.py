from hashlib import sha256
from pathlib import Path
import tempfile
from unittest.mock import AsyncMock
import sys
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

from miao.patch_equivalence import Variant, VerifiedImages, tree_digest, queue_proposal

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / "scripts"), *sys.path]):
    import repair20_check as repair
    import engineering_check as bench


def edit(case, changes):
    seed = case.seed()
    return dict(name="edit_files", arguments={"edits": [
        dict(path=path, old=old, new=new, expected_sha256=sha256(seed[path].encode()).hexdigest())
        for path, (old, new) in changes.items()]})


class Scope(TestCase):
    def test_removed_arithmetic_branch_evidence(self):
        from miao.guard_changes import removed_branches
        from miao.project_index import GRAMMARS, Parser
        parser = Parser(GRAMMARS["go"])
        def parse(code):
            return parser.parse(("package p\nfunc f(x int) int {\n" + code + "\nreturn x\n}").encode()).root_node

        seed = parse("if x == 0 { x = 12 } else if x >= 12 { x -= 12 }")
        after = parse("x = (x + 11) % 12 + 1")
        old = list(removed_branches("src.go", seed, after))
        self.assertEqual([r["old_result"]["x"] for r in old], [12, 0])
        self.assertEqual(old[1]["when_reached"], {"x": 12})
        self.assertFalse(list(removed_branches("src.go", seed, seed)))
        for ignored in ("if x > 5 { x -= 1 }", "if x >= 4 { x -= y }", "// if x == 1 { x = 0 }"):
            self.assertFalse(list(removed_branches("src.go", parse(ignored), after)))

    def test_go_all_hours_and_negatives(self):
        case = repair.noon()
        policy = repair.policy_for(case)
        patch, = repair.control_case(case, policy).patches
        body = edit(case, patch)
        with self.assertRaisesRegex(bench.Mismatch, "unapproved_variant"):
            bench.select(case, body)
        diagnostic = {}
        approved, _ = bench.select(case, body, policy=policy, diagnostic=diagnostic)
        info = diagnostic["equivalence"]["strftime.go"]
        self.assertEqual((info["kind"], info["count"]), ("hour_modulo", 24))
        self.assertIn("% 12", approved["strftime.go"])
        body["arguments"]["edits"][0]["new"] = patch["strftime.go"][1].replace("+ 11", "+ 10")
        with self.assertRaisesRegex(bench.Mismatch, "unapproved_variant"):
            bench.select(case, body, policy=policy, diagnostic=diagnostic)
        self.assertEqual(diagnostic["equivalence"]["strftime.go"]["example"]["input"], 0)

    def test_index_anchors_and_trailing_input(self):
        case = repair.discovery_cases.fixture("pointer_index")
        policy = repair.policy_for(case)
        patch, = repair.control_case(case, policy).patches
        file, = patch
        body = edit(case, patch)
        evidence = {}
        bench.select(case, body, policy=policy, diagnostic=evidence)
        self.assertEqual(evidence["equivalence"][file]["count"], 585)
        body["arguments"]["edits"][0]["new"] = r"re.compile('0|[1-9][0-9]*\Z')"
        with self.assertRaisesRegex(bench.Mismatch, "unapproved_variant"):
            bench.select(case, body, policy=policy, diagnostic=evidence)
        self.assertEqual(evidence["equivalence"][file]["example"]["input"], "00")

    def test_factory_extra_method_or_source_drift(self):
        case = repair.discovery_cases.fixture("pointer_join")
        policy = repair.policy_for(case)
        patch, = repair.control_case(case, policy).patches
        body = edit(case, patch)
        line = body["arguments"]["edits"][0]
        bench.select(case, body, policy=policy)
        line["new"] += "\n    def __rtruediv__(self, other): return self"
        with self.assertRaisesRegex(bench.Mismatch, "unapproved_variant"):
            bench.select(case, body, policy=policy)
        line["expected_sha256"] = "0" * 64
        with self.assertRaisesRegex(bench.Mismatch, "stale_version"):
            bench.select(case, body, policy=policy)

    def test_table_ambiguous_condition(self):
        case = repair.multifile_check.CASES["tomlkit_tables"]()[0]
        policy = repair.policy_for(case)
        patch, = repair.control_case(case, policy).patches
        body = edit(case, patch)
        bench.select(case, body, policy=policy)
        line = next(e for e in body["arguments"]["edits"] if e["path"].endswith("container.py"))
        line["new"] = "if item.name != key.key or not self._parsed:"
        evidence = {}
        with self.assertRaisesRegex(bench.Mismatch, "unapproved_variant"):
            bench.select(case, body, policy=policy, diagnostic=evidence)
        self.assertEqual(evidence["equivalence"][line["path"]]["example"],
                         dict(input=(True, True), expected=False, actual=True))

    def test_locate_uses_public_names_and_unique_text(self):
        case = repair.multifile_check.CASES["tomlkit_tables"]()[0]
        sources = case.seed()
        choices = repair.edit_anchors(case.prompt, sources)
        self.assertEqual(set(choices), set(case.faults))
        for path, group in choices.items():
            self.assertGreaterEqual(len(group), 2)
            self.assertTrue(any(case.faults[path].broken in r["old"] for r in group))
            for row in group:
                self.assertEqual(sources[path].count(row["old"]), 1)
                self.assertEqual(sources[path].splitlines()[row["line"]-1].strip(), row["old"])
        self.assertFalse(repair.edit_anchors("fix other.py", sources))
        self.assertFalse(repair.edit_anchors(case.prompt, {k: v+v for k, v in sources.items()}))

    def test_state_context_reads_only_owner_pairs_and_named_source(self):
        sources = {"ops.py": "def save():\n    if keep:\n        record()\n"}
        issue = "ops.py 的 save 中，手动时应写入，导入时保留。仅调整 record 之前的 if 条件。"
        groups = repair.state_context(issue, sources, repair.edit_anchors(issue, sources))
        self.assertEqual(groups["ops.py"]["states"], [
            {"when":"手动", "consequence":"应写入"}, {"when":"导入", "consequence":"保留"}])
        self.assertEqual(groups["ops.py"]["choices"][0]["line"], 2)
        with self.assertRaisesRegex(ValueError, "no public pair"):
            repair.contract_prompt("ops.py 的 save 修改 record 前面的 if 条件。", sources)

    def test_source_only_truth_and_receiver_choices(self):
        task = ("在 ops.py 的 save 中，手动时写入，导入时保留。只改 write 之前的 if 条件。"
                "在 fields.py 的 convert 中，转换子字段时修正 _owner 参数。")
        src = {"ops.py":"def save():\n    if previous:\n        write()\n    if valid and not importing:\n        write()\n",
               "fields.py":("def convert():\n    same[k] = convert(z, _owner=same)\n"
                            "    value = convert(v, _owner=other)\n    parent[k] = value\n")}
        table = dict(choice=0, when_true=False, when_false=True, edge=1, receiver="parent")
        edits, adjusted = repair.reconstruct(task, src, table)
        self.assertFalse(adjusted)
        self.assertEqual(edits[0]["new"], "if not importing:")
        self.assertEqual(edits[1]["new"], "value = convert(v, _owner=parent)")
        changed, adjusted = repair.reconstruct(task, src, table | dict(edge=0, receiver="untrusted()"))
        self.assertTrue(adjusted)
        self.assertEqual(changed, edits)
        for invalid in [dict(choice=-1), dict(when_true="false"), dict(when_false=False)]:
            with self.assertRaises(ValueError):
                repair.reconstruct(task, src, table | invalid)

    def test_wrong_condition_direction_and_location_stay_outside_executable_images(self):
        case = repair.multifile_check.CASES["tomlkit_tables"]()[0]
        seed = case.seed()
        policy = repair.policy_for(case)
        correct = dict(choice=0, when_true=False, when_false=True, edge=1, receiver="table")
        for table in (correct | dict(when_true=True, when_false=False), correct | dict(choice=1)):
            edits, _ = repair.reconstruct(case.prompt, seed, table)
            body = edit(case, {e["path"]:(e["old"],e["new"]) for e in edits})
            with self.assertRaisesRegex(bench.Mismatch, "unapproved_variant"):
                bench.select(case, body, policy=policy)

    def test_retry_follows_failure_type_without_copying_prior_evidence(self):
        case = repair.multifile_check.CASES["tomlkit_tables"]()[0]
        rejected = {"error":"ambiguous_match", "private":"PRIVATE_MARKER"}
        mode, task = repair.strategy_for(case, False, False, rejected)
        self.assertEqual(mode, "locate")
        self.assertNotIn("PRIVATE_MARKER", task)
        self.assertEqual(repair.strategy_for(case, False, False, rejected, False)[0], "reconsider")
        self.assertEqual(repair.strategy_for(case, False, False, {"error":"review_rejected"})[0], "reconsider")
        pointer = repair.discovery_cases.fixture("pointer_index")
        self.assertEqual(repair.strategy_for(pointer, False, False, rejected)[0], "narrow")

    def test_preflight_and_domain_identity(self):
        with self.assertRaisesRegex(ValueError, "empty comparison"):
            Variant.compare("a", "b", "test", [], int, int)
        v = Variant.compare("a", "b", "test", [1], int, bool)
        self.assertIsNotNone(v.witness)
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            v.image("aa")
        self.assertNotEqual(tree_digest({"x": "ab"}), tree_digest({"xa": "b"}))
        self.assertEqual(tree_digest({"x": "1", "y": "2"}), tree_digest({"y": "2", "x": "1"}))


class Isolation(IsolatedAsyncioTestCase):
    async def test_assembled_batch_needs_approval_and_distinct_review(self):
        from miao.server import build_app
        from miao.isolation import git
        from miao.coding import read_versions
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        root = tmp / "work"
        root.mkdir()
        git(root, "init", "-q", "--template=")
        files = {"a.py":"n = 1\n", "b.py":"k = 3\n",
                 "test_pair.py":"import unittest, a, b\nclass Checks(unittest.TestCase):\n"
                                 "    def test_pair(self): self.assertEqual((a.n,b.k),(2,4))\n"}
        bench.write_tree(root, files)
        app = build_app(root, tmp/"db", bench.BINARY, "http://127.0.0.1", "test", "G"*32, "A"*32, context_tokens=0)
        await self.enterAsyncContext(app.router.lifespan_context(app))
        engine = app.state.engine
        engine.max_steps = 1
        model = engine.gateway.generate = AsyncMock(return_value=(
            {"role":"assistant", "content":"PASS", "tool_calls":[]}, "offline", None))
        store = engine.store
        key, _ = store.create("s", "m", "edit two values", "role:code", "isolated", max_reworks=0)
        edits = [dict(path="a.py", line=1, old="n = 1", new="n = 2"),
                 dict(path="b.py", line=1, old="k = 3", new="k = 4")]
        with self.assertRaises(ValueError):
            queue_proposal(store, key, files, [edits[0], edits[0]])
        with self.assertRaises(ValueError):
            queue_proposal(store, key, files, [edits[0] | {"line": 2}])
        versions = queue_proposal(store, key, files, edits)
        run = await engine.advance(key)
        self.assertEqual(run["state"], "waiting")
        self.assertEqual(read_versions(store, key), versions)
        self.assertEqual(run["pending"]["body"]["name"], "edit_files")
        self.assertFalse(model.await_count)
        with self.assertRaises(ValueError):
            queue_proposal(store, key, files, edits)
        for expected in ("edit_files", "bg_start"):
            op = run["pending"]
            self.assertEqual(op["body"]["name"], expected)
            run = await engine.approve(key, op["id"], op["fingerprint"], True)
        self.assertEqual(run["state"], "completed")
        self.assertEqual(run["review"]["verdict"], "pass")
        self.assertEqual(model.await_count, 1)
        self.assertFalse(run["published"])
        bench.verify_tree(root, files)

    async def test_candidate_rebuilt_before_dispatch(self):
        seed = {"data.py": "a = 3", "test_data.py": "# public"}
        scope = VerifiedImages(seed, {"data.py": [Variant("3", "4", "literal")]}, "python_unittest")
        expected = seed | {"data.py": "a = 4"}
        calls = []

        async def probe(runner, files):
            self.assertIsNot(files, expected)
            self.assertEqual(files, expected)
            self.assertEqual(list(runner.root.iterdir()), [])
            calls.append(runner.root)
            return {"passed": True}

        for candidate in [seed, expected | {"test_data.py": "pass"}, expected | {"extra.py": ""}]:
            with self.assertRaises(ValueError):
                await scope.verify(candidate, bench.BINARY, probe)
        self.assertFalse(calls)
        for _ in range(2):
            result, proof = await scope.verify(expected, bench.BINARY, probe)
            self.assertTrue(result["passed"])
            self.assertEqual(proof["image_sha256"], tree_digest(expected))
        self.assertEqual(len(set(calls)), 2)
        self.assertFalse(any(p.exists() for p in calls))
