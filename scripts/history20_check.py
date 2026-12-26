"""End-to-end repairs against seven fixed upstream bug/parent pairs, no network fetch."""
import argparse
import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
from textwrap import indent

if __name__ == "__main__":
    for name in ("MIAO_OPENAI_KEY", "OPENAI_API_KEY", "MIAO_KIMI_KEY", "MIAO_OFFLINE_CACHE", "MIAO_GOPLS", "MIAO_RUST_ANALYZER"):
        os.environ.pop(name, None)

import engineering_check as bench
from engineering_cases import Fault
from repository_cases import Snapshot, Repository, SNAPSHOTS
from multifile_cases import FLAT_TESTS, expectation_plugin
from discovery_check import diagnose

MANIFEST = "f11ef6cd136c5d388f6f033bec5a2e334ec9d01d907e236ef3f21b6386daff0b"
# The judge sees only the public issue, never the upstream changes, probes or fixed tests.
CASES = {
    "touch": ("tinydb/storages.py",
              "启用自动建目录后，只传当前目录的文件名就报 FileNotFoundError。修复创建父目录时的检查，保留嵌套目录功能。",
              """from tinydb.storages import touch
monkeypatch.chdir(tmp_path)
touch("on_disk.db", True)
touch("nested/data.db", True)
assert (tmp_path / "on_disk.db").is_file() and (tmp_path / "nested/data.db").is_file()"""),
    "caret": ("pathspec/patterns/gitwildmatch.py",
              "Git 风格的方括号表达式以脱字符开头时匹配方向错误。只修正正则生成，保持感叹号等既有行为，不改注释。",
              """from pathspec.patterns.gitwildmatch import GitWildMatchPattern
pat = GitWildMatchPattern("p[^a]e")
assert pat.match_file("pbe") and not pat.match_file("pae")"""),
    "tomli": ("src/tomli/_parser.py",
              "loads 收到非字符串时的异常类型和说明不统一。换行归一化失败时抛出 TypeError，使用 Expected str object, not '实际类型限定名' 的格式，并抑制原始异常链。",
              """import tomli
for value in (False, b"key = 1"):
    try:
        tomli.loads(value)
    except TypeError as error:
        assert type(value).__name__ in str(error)
    else:
        raise AssertionError()"""),
    "quoted": ("toml/decoder.py",
               "解析引号包围且以点开头的 TOML 表名会丢失首字符。只修复表头重新拼接被分割片段时的循环条件。",
               """import toml
assert toml.loads('[".env"]\\nk = 4') == {'.env': {'k': 4}}
assert toml.loads("[a.b]\\nk = 4") == {"a":{"b":{"k":4}}}"""),
    "boolean": ("toml/decoder.py",
                "混用大小写的布尔字面量给出无关错误。分别在已有 true 和 false 分支之后拒绝错误大小写，报错信息为 Only all lowercase booleans allowed，保持正确布尔值。",
                """import toml
for text in ("False", "tRue"):
    try:
        toml.loads("x = "+text)
    except ValueError as error:
        assert "Only all lowercase booleans allowed" in str(error)
    else:
        raise AssertionError()"""),
    "slice": ("tomlkit/items.py",
              "对表数组执行切片赋值后，序列化和普通 list 结果不同步。逐个将切片的新元素转换为带父级的条目，单下标仍单独转换。写回内部列表并同步内建列表，支持扩展切片。",
              """import tomlkit
doc = tomlkit.parse("[[a]]\\nx = 1\\n[[a]]\\nx = 2\\n")
doc["a"][:1] = [{"x": 3}, {"x": 4}]
assert [r["x"] for r in list.__iter__(doc["a"])] == [3,4,2]
assert tomlkit.loads(tomlkit.dumps(doc)).unwrap() == doc.unwrap()"""),
    "rounding": ("tomlkit/items.py",
                 "包装浮点数的 round 省略精度和传 None 时都应得到可用作列表索引的整数，指定精度时保留原有包装浮点数类型。保留格式信息。",
                 """from tomlkit import item
x = item(3.5)
assert isinstance(round(x), int) and isinstance(round(x, None), int)
assert isinstance(round(x, 1), type(x)) and round(x) == 4"""),
}


def load():
    data = (SNAPSHOTS / "HISTORY20.txt").read_bytes()
    if sha256(data).hexdigest() != MANIFEST:
        raise ValueError("history manifest changed")
    return json.loads(data)


def archive(row, key):
    snap = Snapshot(*row[key])
    return snap.read(row["repo"], license_info=("upstream", "LICENSE", row["license"]))


def historical(key):
    entries = load()
    meta = entries[key]
    path, task, check = CASES[key]
    parent, fixed = (archive(meta, k) for k in ("parent", "fixed"))
    source, target = parent[path], fixed[path]
    if key == "caret":  # The upstream commit also updates release notes and spelling.
        old, new = r"expr += '\\^'", "expr += '^'"
        target = source.replace(old, new)
        assert target != source and fixed[path].count(new) > source.count(new)
    elif key == "rounding":
        start = source.index("    def __round__(self, ndigits: int = 0) -> Float:")
        old = source[start:source.index("\n\n", start)]
        new = ('    def __round__(self, ndigits=None):\n'
               '        if ndigits is None:\n'
               '            return Integer._new(self, float.__round__(self))\n'
               '        return self._new(float.__round__(self, ndigits))')
        target = source.replace(old, new)
    else:
        old, new = source.splitlines(True), target.splitlines(True)
        while old[-1] == new[-1]:
            old.pop()
            new.pop()
        while len(old)>1 and old[0] == new[0]:
            old.pop(0)
            new.pop(0)
        old, new = "".join(old).rstrip("\n"), "".join(new).rstrip("\n")
    if key == "boolean":
        old = "        if v == 'true':\n            return (True, \"bool\")\n        elif v == 'false':\n            return (False, \"bool\")"
        start = target.index(old.splitlines()[0])
        new = target[start:target.index("\n        elif v[0]", start)]
    variants = [new]
    if key == "touch":
        variants += [new.replace("base_dir and", "base_dir != '' and"), new.replace("base_dir and",'base_dir != "" and')]
    if key == "quoted":
        variants.extend("                    while "+s+":" for s in
                        ("len(groupstr) == 1 or groupstr[0] != groupstr[-1]",
                         "len(groupstr) == 1 or not groupstr[0] == groupstr[-1]",
                         "groupstr[0] != groupstr[-1] or len(groupstr) == 1",
                         "not groupstr[0] == groupstr[-1] or len(groupstr) == 1"))
    if key == "caret":
        variants += ['expr += "^"']
        # Use an unambiguous local context for the approved image.
        left = source[:source.index(old)].splitlines(keepends=True)[-2]
        pos = source.rindex(left,0,source.index(old))
        context = source[pos:source.index(old)]
        old, variants = context+old, [context+v for v in variants]
    baseline = {}
    if key == "tomli":
        baseline["conftest.py"] = "import sys, pathlib\nsys.path.insert(0, str(pathlib.Path(__file__).parent / 'src'))\n"
    elif key == "touch":
        baseline["pytest.ini"] = "[pytest]\n"
    elif key in ("quoted","boolean"):
        baseline = {"toml-test/"+n:v for n,v in FLAT_TESTS.read("BurntSushi/toml-test").items()}
        if os.name == "nt":
            baseline.update(expectation_plugin(["tests/test_api.py::test_pathlib"]))
    elif key in ("slice","rounding"):
        baseline = {"tests/toml-test/"+n:v for n,v in archive(entries["corpus"], "fixed").items()}
    tests = {k:v for k,v in fixed.items() if k.startswith("tests/") and v!=parent.get(k)}
    private = ("def test_history20(tmp_path, monkeypatch):\n    try:\n"+indent(check,"        ")+
               "\n    except Exception as exc:\n        raise AssertionError('PROBE_"+key.upper()+"') from exc\n")
    case = Repository(key,"pytest",task,(meta["repo"],meta["parent"][0],meta["fixed"][0]),
                      parent | baseline | {path:target}, {path:Fault(key.upper(),old,tuple(variants))},
                      private, meta["repo"], Snapshot(*meta["parent"]), Snapshot(*meta["fixed"]), tests, old)
    case.tracked_snapshot = key == "caret"
    case.allowed_targets = ("tests/test_api.py",) if key in ("quoted", "boolean") else ()
    if case.seed()!=parent | baseline or source.count(old)!=1:
        raise ValueError("unexpected source delta: "+key)
    return case


async def run(args):
    keys = args.case or list(CASES)
    report = dict(schema="miao.history20", manifest=MANIFEST, mode="strata" if args.strata else "offline",
                  planned=keys, samples=[])
    for key in keys:
        case = historical(key)
        sample = await bench.one(key,case,args.strata,args.explain)
        diagnose(sample,case,"blind",1)
        report["samples"].append(sample)
        report.update(complete=len(keys)==len(report["samples"]),passed=sum(s["ok"] for s in report["samples"]))
        args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
    return report["passed"]==len(keys)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--case",action="append",choices=CASES)
    p.add_argument("--strata",action="store_true")
    p.add_argument("--explain",action="store_true")
    p.add_argument("--output",type=Path,required=True)
    args = p.parse_args()
    if not __debug__ or args.output.exists() or (args.case and len(set(args.case))!=len(args.case)):
        p.error("use distinct cases, a new report and non-optimized Python")
    args.output.parent.mkdir(exist_ok=True,parents=True)
    if not asyncio.run(run(args)):
        raise SystemExit(1)
