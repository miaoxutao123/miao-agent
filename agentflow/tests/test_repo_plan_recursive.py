"""Verify recursive planning, retry bounds, cache freshness and policy isolation."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from miao import recursive_plan, repo_plan
from miao.project_index import ProjectIndex
from miao.store import Conflict, Store
from miao.study import Study


class RecursiveTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
        return path

    def test_restricted_go_stdlib_keeps_normal_private_rules(self):
        self.write("go/ast/ast.go", "package ast")
        self.write("go/scanner/scanner.go", 'package scanner\nimport "go/token"')
        self.write("go/token/token.go", "package token\ntype Token int")
        self.write("go/token/token_test.go", 'package token_test\nimport "go/scanner"')
        self.write("go/build/constraint/expr.go", "package constraint")
        self.write("go/build/build.go", 'package build\nimport "go/build/constraint"')
        for path in ("go/token/token.py", "go/token/other.go", "go/token/private.go", "go/token/secret_key.go",
                     "go/token/ignore.go", "go/token/sub/read.go", "go/build/main.c", "token/token.go",
                     "go/build/testdata/fixture.go", "go/build/.env.go", "cmd/go/token/token.go", "build/main.go"):
            self.write(path, "package wrong" if path.endswith("other.go") else "package token")
        self.write(".gitignore", "go/token/ignore.go\n")
        report = repo_plan.plan(self.root)
        self.assertEqual({f["path"] for f in report["files"]}, {
            "go/ast/ast.go", "go/scanner/scanner.go", "go/token/token.go", "go/token/token_test.go",
            "go/build/constraint/expr.go", "go/build/build.go"})
        self.assertEqual(report["summary"]["cycles"], 0)
        imports = {(edge["from"], edge["to"]) for edge in report["edges"]}
        self.assertIn(("go/scanner/scanner.go", "go/token/token.go"), imports)
        self.assertNotIn(("go/scanner/scanner.go", "go/token/token_test.go"), imports)
        self.assertIn(("go/token/token_test.go", "go/scanner/scanner.go"), imports)
        normal = ProjectIndex(self.root)
        normal.refresh()
        self.assertNotIn("go/token/token.go", normal.files)
        self.assertNotIn("go/build/build.go", normal.files)

    def test_same_go_directory_without_stdlib_is_excluded(self):
        self.write("go/token/token.go", "package token")
        self.write("go/build/build.go", "package build")
        self.write("go/ast/ast.go", "package notast")
        self.write("go/scanner/scanner.go", "package notscanner")
        self.assertEqual(repo_plan.plan(self.root)["summary"]["files"], 2)
        with patch.object(repo_plan.Inventory, "_package", side_effect=PermissionError):
            self.assertEqual(repo_plan.plan(self.root)["summary"]["files"], 2)

    def test_unreadable_or_tampered_leaf_is_not_an_outcome(self):
        self.write("a.h", "int a;")
        leaf, = recursive_plan.plan(self.root)["leaves"]
        with patch.object(Path, "open", side_effect=PermissionError):
            with self.assertRaises(Conflict):
                recursive_plan.read_leaf(self.root, leaf)
        for fields in ({"offset": -1}, {"bytes": -1}, {"path": "../outside.h"},
                       {"path": str((self.root / "a.h").absolute())}):
            with self.assertRaises(ValueError):
                recursive_plan.read_leaf(self.root, leaf | fields)
        self.write(".env.h", "int a;")
        for fields in ({"bytes": 0}, {"offset": 1}, {"sha256": "bad"}, {"path": ".env.h"}):
            with self.assertRaises(Conflict):
                recursive_plan.read_leaf(self.root, leaf | fields)

    def test_cached_bad_ranges_or_cycles_cannot_release_work(self):
        self.write("a.inc", "a" * 16000)
        for changes in ({"start_line": 0}, {"sha256": "bad"}, {"offset": 1}, {"path": "unknown.inc"}):
            graph = repo_plan.plan(self.root)
            graph["tasks"][0]["slices"][0].update(changes)
            with self.assertRaises(Conflict):
                recursive_plan.plan(self.root, report=graph)
        graph = repo_plan.plan(self.root)
        graph["tasks"][0]["slices"].pop()
        with self.assertRaises(Conflict):
            recursive_plan.plan(self.root, report=graph)
        graph = repo_plan.plan(self.root)
        graph["tasks"][0]["depends_on"] = [graph["tasks"][0]["id"]]
        with self.assertRaises(Conflict):
            recursive_plan.plan(self.root, report=graph)

    def test_terminal_failure_keeps_downstream_blocked(self):
        self.write("a.c", "int f(){return 0;}")
        self.write("b.c", "int g(){return f();}")
        tree = recursive_plan.plan(self.root)
        event = {"id": tree["ready"][0], "status": "failed"}
        out = recursive_plan.plan(self.root, {"feedback": [event]})
        self.assertFalse(out["ready"])
        self.assertEqual(out["summary"]["failed"], 1)
        self.assertEqual(out["summary"]["blocked"], 1)
        with self.assertRaises(Conflict):
            recursive_plan.plan(self.root, {"checkpoint": out["checkpoint"],
                                             "feedback": [{"id": out["leaves"][-1]["id"], "status": "ok"}]})

    def test_scc_feedback_and_restart_unlock_only_after_every_child(self):
        self.write("api/a.c", "int a(){return b();}\n" + "// evidence\n" * 60)
        self.write("api/b.c", "int b(){return a();}\n")
        self.write("client/main.c", "int main(){return a();}")
        graph = repo_plan.plan(self.root)
        self.assertEqual(len(graph["tasks"]), 2)
        tree = recursive_plan.plan(self.root, report=graph)
        scheduler, client = tree["tasks"]
        self.assertTrue(scheduler["cyclic"])
        self.assertEqual(client["depends_on"], [scheduler["id"]])
        self.assertEqual(tree["subsystems"][1]["requires"], [scheduler["id"]])
        a, b, main = tree["leaves"]
        self.assertEqual(main["status"], "blocked")
        self.assertEqual(tree["ready"], [a["id"], b["id"]])
        self.assertEqual(tree["summary"]["subsystems"], 2)
        with self.assertRaises(Conflict):
            recursive_plan.plan(self.root, {"feedback": [{"id": main["id"], "status": "ok"}]}, report=graph)
        feedback = [{"id": a["id"], "status": "failed", "result": "oversize"},
                    {"id": b["id"], "status": "ok", "result": b["sha256"]}]
        after = recursive_plan.plan(self.root, {"feedback": feedback}, report=graph)
        ids = after["ready"]
        self.assertEqual(len(ids), 2)
        children = [l for l in after["leaves"] if l["id"] in ids]
        self.assertTrue(all(l["parent"] == a["id"] and l["diagnostic"] == "oversize" for l in children))
        self.assertEqual("".join(recursive_plan.read_leaf(self.root, l) for l in children),
                         recursive_plan.read_leaf(self.root, a))
        cp = json.loads(json.dumps(after["checkpoint"]))
        ack = [{"id": i, "status": "ok"} for i in ids]
        with patch.object(repo_plan, "_read", side_effect=AssertionError("graph re-parsed")):
            again = recursive_plan.plan(self.root, {"checkpoint": cp, "feedback": feedback + ack[:1]}, report=graph)
        self.assertEqual(again["summary"]["reused"], 1)
        self.assertEqual(again["ready"], ids[1:])
        self.assertEqual(again["summary"]["feedback_splits"], 1)
        final = recursive_plan.plan(self.root, {"checkpoint": again["checkpoint"], "feedback": ack[1:]})
        self.assertEqual(final["ready"], [main["id"]])
        self.assertEqual(final["summary"]["completed"], 3)
        self.assertEqual(next(l for l in final["leaves"] if l["id"] == b["id"])["result"], b["sha256"])

    def test_unicode_crlf_long_lines_symbol_and_byte_boundaries(self):
        self.write("blank.h", "")
        self.write("long.inc", "界🙂" * 2000 + "\r\n" * 50)
        self.write("calc.py", ("def first():\n    return 1\n" + "# filler\n" * 100) +
                   ("def second():\n    return 2\n" + "# filler\n" * 100))
        result = recursive_plan.plan(self.root, {"budget": 256})
        self.assertEqual({s["boundary"] for s in result["splits"]}, {"symbol", "line", "byte"})
        ids = {row["id"] for row in result["splits"] + result["leaves"]}
        self.assertEqual(len(ids), len(result["splits"]) + len(result["leaves"]))
        for row in result["splits"]:
            self.assertTrue(set(row["children"]) <= ids)
        for task in result["tasks"]:
            for source in task["sources"]:
                path = source["path"]
                self.assertTrue(all(group["root"] in ids for group in source["groups"]))
                data = bytearray()
                for part in result["leaves"]:
                    if part["path"] != path:
                        continue
                    block = recursive_plan.read_leaf(self.root, part).encode()
                    self.assertLessEqual(part["bytes"], 256)
                    self.assertEqual(part["offset"], len(data))
                    self.assertEqual(part["sha256"], sha256(block).hexdigest())
                    self.assertFalse(block.endswith(b"\r"))
                    data.extend(block)
                self.assertEqual(data, (self.root / path).read_bytes())
        self.assertEqual(result["summary"]["max_leaf_bytes"], max(l["bytes"] for l in result["leaves"]))

    def test_terminal_stops_and_no_retries_past_caps(self):
        for options, size, stop, expected in (({"max_splits": 1}, 600, "max_splits", 2),
                                              ({"max_depth": 2}, 1900, "max_depth", 4),
                                              ({}, 79, "minimum", 1)):
            with self.subTest(stop=stop):
                self.write("a.inc", "x" * size)
                out = recursive_plan.plan(self.root, options)
                for _ in range(4):
                    if not out["ready"]:
                        break
                    feedback = [{"id": key, "status": "failed"} for key in out["ready"]]
                    out = recursive_plan.plan(self.root, {"checkpoint": out["checkpoint"], "feedback": feedback})
                self.assertFalse(out["ready"])
                self.assertEqual(out["summary"]["failed"], expected)
                self.assertEqual({l["stop"] for l in out["leaves"]}, {stop})
                self.assertEqual(out["summary"]["feedback_splits"], expected-1)

    def test_checkpoint_ignores_replay_but_rejects_changes(self):
        file = self.write("a.h", "initial")
        self.write("Makefile", "a.h: a.in")
        graph = repo_plan.plan(self.root)
        out = recursive_plan.plan(self.root, report=graph)
        leaf, = out["leaves"]
        event = {"id": leaf["id"], "status": "ok"}
        cp = recursive_plan.plan(self.root, {"feedback": [event, event]})["checkpoint"]
        self.assertEqual(cp["events"], [event])
        with self.assertRaises(Conflict):
            recursive_plan.plan(self.root, {"checkpoint": cp, "feedback": [dict(event, status="failed")]})
        with self.assertRaises(Conflict):
            recursive_plan.plan(self.root, {"checkpoint": cp, "budget": 256})
        with self.assertRaises(Conflict):
            recursive_plan.plan(self.root, {"feedback": [{"id": "other", "status": "ok"}]})
        file.write_bytes(b"changed")
        with self.assertRaises(Conflict):
            recursive_plan.read_leaf(self.root, leaf)
        with self.assertRaises(Conflict):
            recursive_plan.plan(self.root, {"checkpoint": cp})
        with self.assertRaises(Conflict):
            recursive_plan.plan(self.root, report=graph)
        file.write_bytes(b"initial")
        self.write("Makefile", "a.h: b.in")
        with self.assertRaises(Conflict):
            recursive_plan.plan(self.root, report=graph)
        self.write("Makefile", "a.h: a.in")
        self.write("new.py", "pass")
        with self.assertRaises(Conflict):
            recursive_plan.plan(self.root, report=graph)

    def test_policy_validation_and_empty_inventory(self):
        for bad in ({"max_depth": 7}, {"budget": True}, {"budget": 255}, {"budget": 12289},
                    {"max_splits": -1}, {"checkpoint": {}}, {"feedback": ["not an event"]}):
            with self.assertRaises(ValueError):
                recursive_plan.plan(self.root, bad)
        out = recursive_plan.plan(self.root)
        self.assertEqual(out["leaves"], [])
        self.assertEqual(out["summary"]["depth"], 0)

    def test_omitted_file_reparse_cannot_change_the_callers_snapshot(self):
        bad = self.write("bad.py", "def (")
        self.write("good.py", "pass")
        cached = repo_plan.plan(self.root)
        self.assertEqual(cached["summary"]["omitted"], 1)
        bad.write_bytes(b"def fixed(): pass")
        with self.assertRaises(Conflict):
            recursive_plan.plan(self.root, report=cached)

    def test_feedback_cannot_ack_a_newly_unblocked_leaf_in_the_same_wave(self):
        self.write("lib.c", "int price(){return 1;}")
        self.write("main.c", "int main(){return price();}")
        cached = repo_plan.plan(self.root)
        first = recursive_plan.plan(self.root, report=cached)
        events = [{"id": leaf["id"], "status": "ok"} for leaf in first["leaves"]]
        with self.assertRaises(Conflict):
            recursive_plan.plan(self.root, {"feedback": events}, report=cached)
        cached["tasks"][-1]["depends_on"].clear()
        with self.assertRaises(Conflict):
            recursive_plan.plan(self.root, report=cached)


class StudyResumeTests(unittest.IsolatedAsyncioTestCase):
    async def test_reopen_after_failed_wave_and_after_completion(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        root = home / "src"
        root.mkdir()
        (root / "lib.c").write_bytes(b"int price(){return 1;}\n" + b"// detail\n" * 45)
        main = root / "main.c"
        main.write_bytes(b"int main(){return price();}")

        async def reopen(action, data):
            store = Store(home / "state.db", root, "strata")
            try:
                return await Study(store, root).request(action, data)
            finally:
                store.db.close()

        first = await reopen("advance", {"capacity": 256})
        self.assertEqual(first["summary"]["feedback_splits"], 1)
        self.assertEqual(first["summary"]["blocked"], 1)
        middle = await reopen("advance", {"capacity": 256, "revision": first["revision"]})
        self.assertEqual(middle["waves"], [2])
        self.assertEqual(middle["summary"]["completed"], 2)
        end = await reopen("advance", {"capacity": 256, "rounds": 5})
        self.assertEqual(end["waves"], [1])
        complete = await reopen("study", {})
        self.assertEqual(complete["summary"]["reused"], 3)
        self.assertTrue(all(t["status"] == "completed" for t in complete["tasks"]))
        self.assertEqual((await reopen("advance", {}))["waves"], [])
        main.write_bytes(b"int main(){return 2*price();}")
        changed = await reopen("study", {})
        self.assertNotEqual(changed["snapshot"], complete["snapshot"])
        self.assertEqual(changed["summary"]["completed"], 0)
        with self.assertRaises(Conflict):
            await reopen("advance", {"snapshot": complete["snapshot"]})
