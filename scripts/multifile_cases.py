"""Two independent behaviours in a single upstream commit, with a pinned test corpus."""
from dataclasses import dataclass
from hashlib import sha256
import sys

from engineering_cases import Fault, Project
from repository_cases import Snapshot

REPO = "python-poetry/tomlkit"
PARENT = Snapshot("7194daeb5a951a2c1d54bd909968323912f941d8", "794de740813482ed85d4385b4682409f9d4d7773ed9e2a4221a8bc5c2ceacda2")
FIX = Snapshot("5bc89eda4e1dd4bab05ec0d20e5962d56d1786d9", "0d4a2cd220f44b8cfd6a1d3430b1c82e2d9b7336cb53841328b760030ef00b21")
CORPUS = Snapshot("27837d38aa7cc9ff385ed1316a8fef68394395dd", "e5bca644f66f928cb1cf45246cfe40dcc58b5271f311c55278bcbafa876fe84f")
KNOWN = {
    # Before 3.13 the date subclass compares equal to datetime, reaching the old
    # Date.replace constructor error. Newer Python fails the earlier equality check.
    "tests/test_items.py::test_dates_behave_like_dates": "TypeError" if sys.version_info < (3, 13) else "AssertionError",
    "tests/test_items.py::test_times_behave_like_times": "TypeError",
    "tests/test_api.py::test_pathlib": "AssertionError",
}
BASE_COUNT = 836
SOURCE_1, SOURCE_2 = "tomlkit/container.py", "tomlkit/items.py"
PRIVATE = """from tomlkit import parse, dumps

def test_move():
    for owner in ('root', 'inventory'):
        dst = parse('[' + owner + ']\\n')
        dst[owner].update(parse('[disk]\\nsize = 5\\n'))
        rendered = dst.as_string()
        assert '[' + owner + '.disk]' in rendered, 'PROBE_OWNER'
        assert parse(rendered).unwrap() == {owner: {'disk': {'size': 5}}}
    text = '[ top ]\\n[ top.child ]\\nx = 1\\n'
    assert parse(text).as_string() == text

def test_nested():
    for parent in ('hosts', 'groups'):
        data = {parent: [{'name': 'a', 'disk': [{'size': 1}, {'size': 2}]}]}
        rendered = dumps(data)
        assert rendered.count('[[' + parent + '.disk]]') == 2, 'PROBE_NESTED'
        assert parse(rendered).unwrap() == data
"""


@dataclass
class MultiProject(Project):
    def probe(self, tree):
        # No upstream tests on this path. Isolate the two independent assertions.
        package = next(iter(self.faults)).split("/")[0] + "/"
        return {k: v for k, v in tree.items() if k.startswith(package)} | {"test_history.py": self.private_test}


def snapshots():
    parent, fix = PARENT.read(REPO), FIX.read(REPO)
    spec = "tests/toml-spec-tests/LICENSE"
    if sha256(parent[spec].encode()).hexdigest() != "69752953eeed33bbd30534d9327b97ed9eef85534b700bcb56f73f148b926fad":
        raise ValueError("unexpected bundled specification license")
    expected = {SOURCE_1, SOURCE_2, "tests/test_toml_document.py", "CHANGELOG.md"}
    if parent.keys() != fix.keys() or {p for p in parent if parent[p] != fix[p]} != expected:
        raise ValueError("unexpected historical delta")
    tests = {"tests/toml-test/" + k: v for k, v in CORPUS.read("BurntSushi/toml-test").items()}
    return parent | tests, fix | tests


def fixture():
    parent, fixed = snapshots()
    faults = {
        SOURCE_1: Fault("OWNER", "if item.name != key.key:", ("if not self._parsed:", "if self._parsed is False:")),
        SOURCE_2: Fault("NESTED", "item(_v, _parent=a, _sort_keys=_sort_keys)",
                        ("item(_v, _parent=table, _sort_keys=_sort_keys)", "item(_v, _sort_keys=_sort_keys, _parent=table)")),
    }
    instance = MultiProject(
        "嵌套表头与数组归属", "pytest",
        "修复 TOMLKit 生成嵌套表时的两处错误。第一，将已解析的 [disk] 子表合并进 [root] 后，"
        "输出应为 [root.disk]。在 tomlkit/container.py 的 Container.append 中，"
        "手工追加表时应让旧显示名失效，解析原文件时保留它。只调整调用 invalidate_display_name 前的 if 条件。"
        "第二，嵌套在 hosts 表数组内的 disk 字典列表应生成 [[hosts.disk]] 而非内联数组。"
        "在 tomlkit/items.py 的 item 函数中，转换元素的子字段时应以正在构造的那张表为父对象。"
        "只改递归调用的 _parent 参数。两个文件各改一行，放在同一批次。",
        (REPO, PARENT.commit, FIX.commit, CORPUS.commit),
        parent | {p: fixed[p] for p in faults}, faults, PRIVATE)
    if instance.seed() != parent:
        raise ValueError("approved lines do not reconstruct parent")
    return instance, fixed


TOML = "uiri/toml"
OLD_CODEC = Snapshot("7ffcfa3a08ffdbead6c814bcbb7c3fcd1f3a499d", "cafdf18b33f2d52d850720e9ae807f6abc74c03d667972084e214a8ba267f6f8")
NEW_CODEC = Snapshot("06f54ed2a063cdae04424baea0611fb5b281f82b", "065e79f0225053453466ecfcb6c5050a600ad22082495d0e8819c37a9dbc6c95")
FLAT_TESTS = Snapshot("9767d201b51ac9c50630f181828bcd922bf3e9e5", "b8f483c826b01655619171afdde16c6ca92567969ee8094432e4c5f693bc7262")
ENCODER, DECODER = "toml/encoder.py", "toml/decoder.py"
CODEC_PROBE = r"""from importlib import import_module
from types import ModuleType
from unittest.mock import patch

def test_import_and_dump():
    try:
        import toml
    except SyntaxError as exc:
        assert exc.filename.endswith('encoder.py') and exc.lineno == 176
        raise AssertionError('PROBE_ENCODER') from None
    class Number(int):
        pass
    assert toml.loads(toml.dumps({'n': Number(3)})) == {'n': 3}

def test_terminal_cr():
    # Load the exact decoder and tz files even when __init__ fails on the encoder.
    package = ModuleType("toml")
    package.__path__ = ["toml"]
    with patch.dict("sys.modules", {"toml": package}):
        decoder = import_module("toml.decoder")
        for text in ("key\r", "tail\r", "\x00\r"):
            try:
                decoder.loads(text)
            except IndexError:
                raise AssertionError("PROBE_TRAILING_CR") from None
            except decoder.TomlDecodeError:
                continue
            raise AssertionError("expected a normal parse error")
        assert decoder.loads('a = 1\r\nb = 2\r\n') == {'a': 1, 'b': 2}
"""


def codec():
    before, fixed = OLD_CODEC.read(TOML), NEW_CODEC.read(TOML)
    expected = {ENCODER, DECODER, "tests/test_api.py", ".gitignore"}
    if before.keys() != fixed.keys() or {p for p in before if before[p] != fixed[p]} != expected:
        raise ValueError("unexpected codec delta")
    corpus = {"toml-test/" + k: v for k, v in FLAT_TESTS.read("BurntSushi/toml-test").items()}
    before.update(corpus)
    fixed.update(corpus)
    faults = {
        ENCODER: Fault("ENCODER", "next(f for t, f in self.dump_funcs.items() if isinstance(v, t), None)",
            ("next((f for t, f in self.dump_funcs.items() if isinstance(v, t)), None)",)),
        DECODER: Fault("TRAILING_CR", r"if item == '\r' and sl[i + 1] == '\n':",
            (r"if item == '\r' and len(sl) > (i + 1) and sl[i + 1] == '\n':",
             r"if item == '\r' and len(sl) > i + 1 and sl[i + 1] == '\n':",
             r"if item == '\r' and i < len(sl) - 1 and sl[i + 1] == '\n':",
             r"if item == '\r' and i + 1 < len(sl) and sl[i + 1] == '\n':")),
    }
    instance = MultiProject("编解码器导入与末尾回车", "pytest",
        "修复 TOML 编解码器两个阻塞问题。导入包时 encoder.py 中带默认值的 next 调用触发生成器语法错误，"
        "只补必要括号。decoder.py 的 loads 首轮扫描遇到文件末尾孤立的回车符时会越界，"
        "应在判断 CRLF 的 if 中先确认下一字符存在，保留正常换行和既有解析错误语义。"
        "两个生产文件各改一行，放在同一批次。", (TOML, OLD_CODEC.commit, NEW_CODEC.commit, FLAT_TESTS.commit),
        before | {p: fixed[p] for p in faults}, faults, CODEC_PROBE)
    if instance.seed() != before:
        raise ValueError("approved lines do not reconstruct codec parent")
    return instance, fixed


def expectation_plugin(failures):
    """Pytest still runs every marked test. XPASS and any other exception type remain failures."""
    expected = {name: KNOWN[name] for name in failures}
    if not expected:
        return {}
    return {"conftest.py": """import pytest

def pytest_collection_modifyitems(items):
    known = """ + repr(expected) + """
    for test in items:
        if test.nodeid in known:
            error = {"TypeError": TypeError, "AssertionError": AssertionError}[known[test.nodeid]]
            test.add_marker(pytest.mark.xfail(raises=error, strict=True, reason="reproduced on both pinned versions"))
"""}
