"""Complete, digest-pinned upstream repositories. No downloads or executable patch files."""
from dataclasses import dataclass
from hashlib import sha256
import io
from pathlib import Path, PurePosixPath
import stat
from zipfile import ZipFile

from engineering_cases import Project, Fault

SNAPSHOTS = Path(__file__).resolve().parent / "snapshots"
POINTER = "stefankoegl/python-json-pointer"
PARSE = "r1chardj0n3s/parse"
LICENSES = {
    "dustin/go-humanize": ("MIT", "LICENSE", "a973b4498c13eb74baa2a8e5c351426a6826f2fcdd909916dbe53ee2e755fd71"),
    "uiri/toml": ("MIT", "LICENSE", "2d9294823df6c89357c8be4927fce79361d6561e5ee7532d5926e63939aaa536"),
    "python-poetry/tomlkit": ("MIT", "LICENSE", "f2f9b460ba719da6626add264d3782f275a4ff7aab677beda08b330911e23adb"),
    "BurntSushi/toml-test": ("MIT", "COPYING", "01ef58ee6449fa01a284c10808e27800d66bfea271bc29281125ff8e5642b86f"),
    POINTER: ("BSD-3-Clause", "LICENSE.txt", "d8b24f15d472885f788a2d6e985850f264627b86012a17bb242c83f310d907e5"),
    PARSE: ("MIT", "LICENSE", "2cc9942fe3f52a669c1fbb4e0bae9a27300d56564a382e954845c3256c4cabe2"),
}


@dataclass(frozen=True)
class Snapshot:
    commit: str
    sha256: str

    def read(self, repo, *, license_info=None):
        data = (SNAPSHOTS / (self.commit + ".zip")).read_bytes()
        if sha256(data).hexdigest() != self.sha256:
            raise ValueError("unexpected archive bytes: " + self.commit)
        prefix = repo.split("/")[1] + "-" + self.commit + "/"
        files = {}
        with ZipFile(io.BytesIO(data)) as archive:
            if archive.comment != self.commit.encode():
                raise ValueError("archive commit mismatch")
            for item in archive.infolist():
                if item.is_dir():
                    continue
                name = item.filename.removeprefix(prefix)
                path = PurePosixPath(name)
                if (name == item.filename or path.is_absolute() or ".." in path.parts or name in files
                        or "\\" in name or ":" in name or ".git" in path.parts or stat.S_ISLNK(item.external_attr >> 16)):
                    raise ValueError("unexpected archive entry")
                # The pinned TOML test corpus includes deliberately invalid UTF-8 fixtures.
                files[name] = archive.read(item).decode("utf-8", errors="surrogateescape")
        _, license_file, digest = license_info or LICENSES[repo]
        if sha256(files[license_file].encode()).hexdigest() != digest:
            raise ValueError("license mismatch")
        return files


@dataclass
class Repository(Project):
    repo: str
    parent: Snapshot
    fix: Snapshot
    regression: dict[str, str]
    control: str

    def probe(self, tree):
        # Only the separate probe directory sees the upstream regression tests and our assertions.
        # Keep the independent failure marker at the end of the bounded job log.
        path = "tests/test_zz_history.py" if self.profile == "pytest" else "tests_zz_history.py"
        return tree | self.regression | {path: self.private_test}

    def control_tree(self):
        # This fixture never enters the agent workspace or the edit allowlist.
        path, = self.faults
        old = self.faults[path].broken
        source = self.seed()[path]
        return self.seed() | {path: source.replace(old, self.control, 1)}


def case(repo, parent, fix, title, prompt, tag, old, choices, control, private, test=None):
    before, after = parent.read(repo), fix.read(repo)
    source = "parse.py" if repo == PARSE else "jsonpointer.py"
    delta = {k for k in before if before[k] != after.get(k)}
    if (before.keys() != after.keys() or delta != ({source, test} if test else {source})
            or before[source].count(old) != 1 or before[source].replace(old, choices[0]) != after[source]):
        raise ValueError("historical change does not match the approved repair")
    profile = "python_unittest"
    if repo == PARSE:
        profile = "pytest"
        # Same test and doctest collection, without the optional coverage writer/plugin.
        before["pytest.ini"] = "[pytest]\naddopts = --doctest-modules --doctest-glob=README.rst\n"
    result = Repository(title, profile, prompt, (repo, parent.commit, fix.commit),
                        before | {source: after[source]}, {source: Fault(tag, old, choices)}, private,
                        repo, parent, fix, {test: after[test]} if test else {}, control)
    if result.seed() != before or result.control_tree()[source] in result.images(source):
        raise ValueError("invalid control or parent reconstruction")
    return result


def pointer_join():
    return case(
        POINTER,
        Snapshot("5998f951dcc5ace60f67f35afe6778c445401a07", "012c1a129bdd9ab3073122b082d33d36e7f780816084cecdc5a794ee665c08ac"),
        Snapshot("49a0b58f52ae57f0ae5223f6ac9091f451a94030", "bdc0b5a7c0afb4d551f3ca9d4f5ed55b1b3a4fca0fe8b3f7d6420aa5e54b7f8e"),
        "指针拼接丢失子类",
        "JsonPointer 子类调用 join 或 / 后会变回基类。结果必须保留左操作数的具体类型，"
        "即使后缀来自另一种子类也一样。保持转义、异常和路径规则不变。仅修改 join 返回行中的工厂调用。",
        "JOIN", "JsonPointer.from_parts(chain(self.parts, suffix_parts))",
        ("self.__class__.from_parts(chain(self.parts, suffix_parts))",
         "self.from_parts(chain(self.parts, suffix_parts))",
         "type(self).from_parts(chain(self.parts, suffix_parts))"),
        "(type(suffix) if isinstance(suffix, JsonPointer) else type(self)).from_parts(chain(self.parts, suffix_parts))",
        """import unittest
from jsonpointer import JsonPointer

class History(unittest.TestCase):
    def test_owner(self):
        class Left(JsonPointer): pass
        class Other(JsonPointer): pass
        src = Left('/a~1b')
        for arg in (Other('/x~0y'), JsonPointer('/x~0y'), '/x~0y', ['x~y']):
            for obj in (src.join(arg), src / arg):
                self.assertIs(type(obj), Left, 'PROBE_JOIN')
                self.assertEqual(obj.resolve({'a/b': {'x~y': 23}}), 23)
        self.assertEqual(src.path, '/a~1b')
""", "tests.py")


def pointer_index():
    return case(
        POINTER,
        Snapshot("90873216017473fb3679ff56fe75535311d2460f", "8bb73b9ca452f8a50d948b181b1b6142cefd9e4d32958d4399c19ea00f5c0c82"),
        Snapshot("d62e138a68f937340a776833ec345990c300eb75", "54455c7af2a5f541f917e219b2d4538457d5c8f0834c8c5e9adcdfe77886ce7e"),
        "数组下标只校验前缀",
        "resolve_pointer 解析数组位置会接受 /01 或结尾带换行的下标。只允许完整的 ASCII 十进制下标，"
        "零只能单独出现，不能改变字典键或尾部追加符号的行为。仅改 get_part 中校验数组下标的条件。",
        "INDEX", "not JsonPointer._RE_ARRAY_INDEX.match(str(part))",
        ("not JsonPointer._RE_ARRAY_INDEX.fullmatch(str(part))",
         "JsonPointer._RE_ARRAY_INDEX.fullmatch(str(part)) is None",
         "not re.fullmatch(JsonPointer._RE_ARRAY_INDEX, str(part))"),
        "not JsonPointer._RE_ARRAY_INDEX.fullmatch(str(part).strip())",
        """import unittest
from jsonpointer import resolve_pointer, JsonPointerException, EndOfList

class History(unittest.TestCase):
    def test_index(self):
        for key in ('1\\n', '00', '01', '0 ', '02', '0a'):
            with self.assertRaises(JsonPointerException, msg='PROBE_INDEX'):
                resolve_pointer([7, 8, 9], '/' + key)
            self.assertEqual(resolve_pointer({key: 3}, '/' + key), 3)
        for i in range(12):
            self.assertEqual(resolve_pointer(list(range(12)), '/' + str(i)), i)
        self.assertIsInstance(resolve_pointer([], '/-'), EndOfList)
""")


def parse_clock():
    return case(
        PARSE,
        Snapshot("738447715c76f8ebc460b33320307faccafbc599", "8fa40a377c0a681e0537e25433823e3313eec31e7058923efebe5dea31c16f63"),
        Snapshot("ba6803d57179a4b026c8ed51d970156653153b62", "eafee95308755cae2970d0f716fe51be6b7a7027ddddecf9546144cc6944c3ea"),
        "时间解析丢失微秒",
        "parse 的 {:ti} 时间戳解析会把 .501902 少算一微秒。小数部分不足六位要右补零，"
        "超过六位只截取前六位，不得舍入。仅改 date_convert 中把秒的小数部分换算成整数微秒的表达式。",
        "CLOCK", 'int(float("." + u) * 1000000)',
        ('int(u.ljust(6, "0")[:6])', "int(u.ljust(6, '0')[:6])",
         'int(u[:6].ljust(6, "0"))', "int(u[:6].ljust(6, '0'))",
         'int((u + "000000")[:6])', "int((u + '000000')[:6])"),
        'round(float("." + u) * 1000000)',
        """import unittest
import parse

class History(unittest.TestCase):
    def test_fraction(self):
        for frac in ('501902', '1234569', '9999999', '0000011', '09', '4', '000001', '000000'):
            moment = parse.parse('{:ti}', '2024-02-29T20:10:30.' + frac + 'Z')[0]
            expected = int(frac) * 1000000 // 10**len(frac)
            self.assertEqual(moment.microsecond, expected, 'PROBE_CLOCK')
            self.assertEqual((moment.day, moment.second), (29, 30))
""", "tests/test_bugs.py")


CASES = {"pointer_join": pointer_join, "pointer_index": pointer_index, "parse_clock": parse_clock}
