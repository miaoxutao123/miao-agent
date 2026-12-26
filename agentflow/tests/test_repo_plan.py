"""Exercise repository scanning, evidence, condensation and deferred batches offline."""
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest

import test_coding as base
import test_isolated_flow as isolated
from miao.orchestration import graph
from miao.repo_plan import SLICE_BYTES, _components, plan


class RepoPlanTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_header_declarations_and_comments_never_connect_to_implementations(self):
        self.write("include/calc.h", 'extern "C" {\nint external_price(int);\nvoid report(void);\n}')
        self.write("src/calc.c", '#include "calc.h"\nint external_price(int n){ return n+1; }')
        self.write("src/report.c", '''#include "calc.h"
/* external_price(0); */
#define TEST(x) \\
  external_price(x)
void report(void) {
  puts("external_price(1)");
  int enabled = external_price(2);
}''')
        report = plan(self.root)
        self.assertEqual(report["summary"]["cycles"], 0)
        self.assertEqual(report["summary"]["relations"], {"include": 2, "call": 1})
        call, = [e for e in report["edges"] if e["kind"] == "call"]
        self.assertEqual((call["from"], call["to"], call["line"]), ("src/report.c", "src/calc.c", 7))

    def test_invoked_header_wrapper_and_explicit_callback(self):
        self.write("api.h", "#define inspect(s) dispatch(&scan, s)\n#define idle(s) unused(s)\n")
        self.write("lib.c", "int scan(void){return 0;} int dispatch(void){return 1;}\n"
                            "int cleanup(void){return 2;} int unused(void){return 3;}")
        self.write("main.c", '#include "api.h"\nvoid run(){ inspect("idle()"); install((fn) cleanup); }')
        self.write("other.c", "int other(){return inspect(0);}")
        report = plan(self.root)
        refs = [(e["from"], e["kind"], e["reference"]) for e in report["edges"] if e["to"] == "lib.c"]
        self.assertCountEqual(refs, [("main.c", "macro", "dispatch"), ("main.c", "macro", "scan"),
                                     ("main.c", "callback", "cleanup")])

    def test_static_ambiguous_and_missing_sources_are_not_guessed(self):
        for directory in ("left", "right"):
            self.write(f"{directory}/local.h", "void price();")
            self.write(f"{directory}/price.c", "int price(){return 7;}")
        self.write("other.c", "static int local(){ return 4; }")
        self.write("main.c", '#include "local.h"\n#include "absent.h"\nint main(){ return price()+local(); }')
        report = plan(self.root)
        self.assertFalse(report["edges"])
        self.assertEqual({e["reference"] for e in report["unresolved"]}, {"price", "local.h", "absent.h"})
        self.write("local.h", "void price();")
        self.assertEqual(plan(self.root)["edges"][0]["to"], "local.h")

    def test_cycle_and_predecessors_survive_splitting(self):
        self.write("a.c", "int a(){ return b(); }")
        self.write("b.c", "int b(){ return a(); }")
        previous = "a"
        for i in range(12):
            self.write(f"f{i}.c", f"int f{i}() {{ return {previous}(); }}")
            previous = f"f{i}"
        report = plan(self.root)
        self.assertEqual(plan(self.root), report)
        self.assertEqual(report["tasks"][0]["files"], ["a.c", "b.c"])
        self.assertTrue(report["tasks"][0]["cyclic"])
        self.assertEqual([len(batch["members"]) for batch in report["batches"]], [6, 5, 2])
        for i, batch in enumerate(report["batches"]):
            tasks = graph(batch["draft"])["tasks"]
            self.assertTrue(batch["draft"]["deferred"])
            self.assertFalse(tasks[0]["depends_on"])
            if i:
                required = [report["batches"][i - 1]["members"][-1]]
                self.assertEqual(batch["requires"], required)
                self.assertEqual(batch["external"], {tasks[0]["id"]: required})
            for prior, current in zip(tasks, tasks[1:]):
                self.assertEqual(current["depends_on"], [prior["id"]])

    def test_generator_evidence_and_stable_versions(self):
        self.write("src/lexgen.re", "void lex(void){}")
        self.write("src/lexgen.c", "void lex(void){}")
        self.write("src/config.h.in", "#define VERSION @VERSION@\n")
        self.write("src/main.c", '#include "config.h"\nint main(){lex();}')
        rule = self.write("Makefile", "DIR=src\n$(DIR)/lexgen.c: $(DIR)/lexgen.re\n\tnever_run\n")
        report = plan(self.root)
        self.assertFalse(report["unresolved"])
        self.assertEqual(report["summary"]["generated"], 1)
        generated, = [e for e in report["edges"] if e["kind"] == "generate"]
        self.assertEqual((generated["path"], generated["line"]), ("Makefile", 2))
        self.assertEqual((generated["from"], generated["to"]), ("src/lexgen.c", "src/lexgen.re"))
        self.assertIn("src/config.h.in", [e["to"] for e in report["edges"]])
        rule.write_text("DIR=src\n")
        self.assertNotEqual(plan(self.root)["snapshot"], report["snapshot"])

    def test_excluded_ignored_unparseable_and_large_files(self):
        self.write("secret_key.c", "int secret(void) {}")
        self.write(".env.c", "not source")
        self.write("build/ignored.cpp", "ignored")
        self.write(".gitignore", "untracked/\n")
        self.write("untracked/main.c", "ignored")
        self.write("blob.c", "x" * (512 * 1024 + 1))
        self.write("header.h", "\n" * 1001)
        self.write("binary.c", "x\0y")
        result = plan(self.root)
        self.assertEqual([f["path"] for f in result["files"]], ["header.h"])
        self.assertTrue(result["files"][0]["large"])
        self.assertEqual([f["path"] for f in result["omitted"]], ["binary.c"])
        self.assertIsNone(result["batches"][0]["draft"])

    def test_python_calls_without_running_module(self):
        self.write("dep.py", "def square(a): return a*a\n")
        self.write("main.py", "from dep import square\nraise RuntimeError()\ndef run(): return square(3)")
        report = plan(self.root)
        self.assertEqual(report["summary"]["languages"], {"py": 2})
        self.assertEqual(report["summary"]["relations"], {"import": 1, "call": 1})
        caller = next(e for e in report["edges"] if e["kind"] == "call")
        self.assertEqual((caller["path"], caller["line"], caller["reference"]), ("main.py", 3, "square"))

    def test_long_dependency_chain_does_not_recurse(self):
        chain = {f"k{i}": {f"k{i + 1}"} for i in range(3000)}
        chain["k3000"] = {"k2999"}
        groups = list(_components(chain))
        self.assertEqual(len(groups), 3000)
        self.assertIn(["k2999", "k3000"], groups)

    def test_large_source_prefers_symbol_boundary_and_keeps_evidence(self):
        first = "int one() {\n" + "  // first\n" * 750 + "  return 1;\n}\n"
        second = "int two() {\n" + "  // second\n" * 600 + "  return 2;\n}\n"
        source = self.write("large.c", first + second)
        report = plan(self.root)
        self.assertEqual(report["summary"]["slices"], 2)
        a, b = report["tasks"][0]["slices"]
        self.assertEqual((a["start_line"], a["end_line"], b["start_line"]), (1, 753, 754))
        self.assertEqual(b["offset"], source.read_bytes().index(b"int two"))
        self.assertEqual(a["bytes"], b["offset"])
        self.assertEqual(b["sha256"], sha256(source.read_bytes()[b["offset"]:]).hexdigest())
        self.assertIsNone(report["batches"][0]["draft"])

    def test_long_line_preserves_multibyte_text_crlf_bom_and_empty_file(self):
        data = b"\xef\xbb\xbf" + b"A" * (SLICE_BYTES - 4) + b"\r\n" + ("界🙂" * 6000).encode()
        (self.root / "long.inc").write_bytes(data)
        self.write("empty.h", "")
        report = plan(self.root)
        chunks = {t["files"][0]: t["slices"] for t in report["tasks"]}
        self.assertEqual(chunks["empty.h"][0]["bytes"], 0)
        parts = chunks["long.inc"]
        self.assertEqual(parts[0]["bytes"], SLICE_BYTES - 1)
        self.assertEqual(parts[1]["bytes"], 2)
        self.assertEqual([p["start_line"] for p in parts], [1, 1] + [2] * (len(parts) - 2))
        self.assertEqual([p["end_line"] for p in parts], [p["start_line"] for p in parts])
        rejoined = []
        for p in parts:
            block = data[p["offset"]:p["offset"] + p["bytes"]]
            self.assertLessEqual(p["bytes"], SLICE_BYTES)
            self.assertEqual(p["sha256"], sha256(block).hexdigest())
            rejoined.append(block.decode("utf-8"))
        self.assertEqual("".join(rejoined), data.decode("utf-8"))

    def test_slicing_large_cycle_keeps_global_dependencies(self):
        size = 136
        self.write("base.h", "#define BASE 1\n")
        for n in range(size):
            self.write(f"unit{n:03}.c", '#include "base.h"\n' +
                       f"int f{n}() {{ return f{(n+1)%size}(); }}\n" + "// padding\n" * 1500)
        self.write("main.c", "int main() { return f0(); }")
        report = plan(self.root)
        base, cycle, app = report["tasks"]
        self.assertEqual(cycle["depends_on"], [base["id"]])
        self.assertEqual(app["depends_on"], [cycle["id"]])
        self.assertTrue(cycle["cyclic"])
        self.assertEqual(len(cycle["files"]), size)
        self.assertEqual(len(cycle["slices"]), size * 2)
        self.assertEqual(report["summary"]["slices"], size * 2 + 2)
        self.assertLessEqual(report["summary"]["max_slice_bytes"], SLICE_BYTES)
        covered = {key: 0 for key in cycle["files"]}
        for part in cycle["slices"]:
            self.assertEqual(covered[part["path"]], part["offset"])
            covered[part["path"]] += part["bytes"]
        for key, count in covered.items():
            self.assertEqual(count, (self.root / key).stat().st_size)
        self.assertNotIn("slices", report["batches"][0]["draft"]["tasks"][1])

    def test_empty_tree(self):
        result = plan(self.root)
        self.assertEqual(result["summary"]["files"], 0)
        self.assertFalse(result["batches"])


class RepoPlanHTTPTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = isolated.IsolatedTests.asyncSetUp
    get, post = base.CodingTests.get, base.CodingTests.post

    async def test_read_only_plan_respects_owner_and_worktree(self):
        source = self.root / "price.c"
        source.write_text("int price(){return 42;}")
        blocked = await self.api.get("project/plan", headers={"Authorization": "Bearer invalid"})
        self.assertEqual(blocked.status_code, 401)
        self.assertEqual((await self.api.post("project/plan", json={})).status_code, 405)
        self.assertEqual((await self.api.get("project/plan?run_id=missing")).status_code, 409)
        before = await self.get("project/plan")
        self.assertEqual(before, plan(self.root))
        self.assertEqual(await self.get("parallel"), [])
        self.model.assert_not_called()

        run = await isolated.IsolatedTests.run_edit(self)
        self.assertEqual(run["state"], "waiting")
        calls = self.model.await_count
        source.write_text("int price(){return 43;}")
        current = await self.get("project/plan")
        other = await self.get("project/plan?run_id=" + run["id"])
        self.assertNotEqual(before["snapshot"], current["snapshot"])
        self.assertEqual(before["snapshot"], other["snapshot"])
        self.assertEqual(self.model.await_count, calls)
        self.assertEqual((await self.get("runs/" + run["id"]))["pending"], run["pending"])
        await self.post("runs/" + run["id"] + "/cancel")
