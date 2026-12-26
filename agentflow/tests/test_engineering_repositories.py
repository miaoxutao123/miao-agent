"""Mutate one real API at a time. Never import or execute an upstream snapshot."""
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from miao.engineering import inspect_batch
from miao.project_index import ProjectIndex


SNAPSHOTS = Path(__file__).resolve().parents[2] / "scripts/snapshots"
# Snapshot, definition file, original declaration up to ')', known existing caller, line.
CASES = [
    ("go-structtag-v1.2.0", "tags.go", "func Parse(tag string", "tags_test.go", 180),
    ("go-camelcase-v1.0.0", "camelcase.go", "func Split(src string", "camelcase_test.go", 26),
    ("go-uritemplate-v3.0.2", "uritemplate.go", "func New(template string", "match_test.go", 38),
    ("40736da3e8ed16369b5e6f109548f243d43a7e34", "comma.go", "func Comma(v int64", "comma_test.go", 11),
    ("49a0b58f52ae57f0ae5223f6ac9091f451a94030", "jsonpointer.py",
     "def resolve_pointer(doc, pointer, default=_nothing", "tests.py", 29),
    ("738447715c76f8ebc460b33320307faccafbc599", "parse.py",
     "def parse(format, string, extra_types=None, evaluate_result=True, case_sensitive=False", "tests/test_bugs.py", 14),
    ("5bc89eda4e1dd4bab05ec0d20e5962d56d1786d9", "tomlkit/api.py",
     "def parse(string: Union[str, bytes]", "tests/test_api.py", 66),
    ("06f54ed2a063cdae04424baea0611fb5b281f82b", "toml/decoder.py",
     "def loads(s, _dict=dict, decoder=None", "tests/test_api.py", 23),
]


def materialize(base, archive, path):
    with ZipFile(SNAPSHOTS / (archive + ".zip")) as snapshot:
        entry, = [p for p in snapshot.namelist() if p.endswith("/" + path)]
        prefix = entry.removesuffix(path)
        for member in snapshot.namelist():
            if not member.startswith(prefix) or not member.endswith((Path(path).suffix, "/go.mod")):
                continue
            for tree in ("original", "candidate"):
                directory = base / tree
                target = (directory / member.removeprefix(prefix)).resolve()
                if not target.is_relative_to(directory):
                    raise ValueError(member)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(snapshot.read(member))


class RepositoryInterfaces(unittest.TestCase):
    def test_required_vs_optional_parameter(self):
        for archive, path, signature, caller, line in CASES:
            with self.subTest(archive=archive), tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp).resolve()
                materialize(base, archive, path)
                original, candidate = ProjectIndex(base / "original"), ProjectIndex(base / "candidate")
                source = base / "candidate" / path
                text = source.read_text(encoding="utf8")
                self.assertEqual(text.count(signature + ")"), 1)
                go = path.endswith(".go")
                for compatible in (False, True):
                    if go:
                        extra = ", audit ...bool" if compatible else ", audit bool"
                    else:
                        extra = ", *, audit=True" if compatible else ", *, audit"
                    source.write_bytes(text.replace(signature + ")", signature + extra + ")").encode())
                    report, _ = inspect_batch(original, candidate, {path}, "go" if go else "python_unittest")
                    self.assertTrue(report["interfaces"])
                    if compatible:
                        self.assertEqual(report["findings"], [])
                    else:
                        sites = [(f["path"], f["line"]) for f in report["findings"] if f["source"] == "interface"]
                        self.assertIn((caller, line), sites)
