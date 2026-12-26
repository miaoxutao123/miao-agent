"""Pinned extracts of public source. The only executable variants are assembled here."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
INSTRUCTIONS = ("这是单个 EDIT 交付项。先读实现与测试，再一次 edit_files 提交所有必要修改，"
                "expected_sha256 填 read。每处仅替换有错误的表达式，保留其他字节、格式、注释和测试，"
                "不重构、不新增文件。自动检查后简述结果并移交独立复核。")


def extract(path, first, end, digest):
    origin = ROOT / path
    if origin.resolve() != origin or origin.stat().st_nlink != 1:
        raise ValueError(f"untrusted fixture source {path}")
    data = origin.read_text(encoding="utf-8")
    start = data.index(first)
    block = data[start:data.index(end, start + len(first))].rstrip() + "\n"
    if sha256(block.encode()).hexdigest() != digest:
        raise ValueError(f"review required for changed source {path}")
    return block


@dataclass(frozen=True)
class Fault:
    tag: str
    broken: str
    repairs: tuple[str, ...]


@dataclass
class Project:
    title: str
    profile: str
    prompt: str
    origins: tuple[str, ...]
    originals: dict[str, str]
    faults: dict[str, Fault]
    private_test: str
    finding = None

    def images(self, path):
        fault, text = self.faults[path], self.originals[path]
        if text.count(fault.repairs[0]) != 1:
            raise ValueError("mutation target must be unique")
        return [text.replace(fault.repairs[0], expr) for expr in (fault.broken, *fault.repairs)]

    def seed(self):
        return self.originals | {path: self.images(path)[0] for path in self.faults}

    @property
    def patches(self):
        # Scripted offline replies deliberately choose a noncanonical approved spelling.
        return [{p: (f.broken, f.repairs[-1]) for p, f in self.faults.items()}]

    def probe(self, tree):
        # Only the probe directory receives these private checks.
        test, = [p for p in tree if p.startswith("test_") or p.endswith("_test.go") or p == "src/lib.rs"]
        return tree | {test: self.private_test}


def receipts():
    src = ("agentflow/miao/test_profiles.py", "agentflow/miao/quality.py")
    parser = extract(src[0], "def no_tests(", "\n\ndef action",
                     "6f463c6c28248b0b46c81ea8e79fec5dcf4e441efcd76546701a51c5827bd7e7")
    passed = extract(src[1], "def passed(", "\n\ndef _result",
                     "8bf23d084200d78397ccafcd1e7d782b07c418b674a0c3c2cbe5c32bf4c35c1e")
    return Project("空测试误判", "python_unittest",
        "一次 Cargo 运行前面的单元测试通过，最后一个文档测试组为空，却整体被判无测试。"
        "沿回执解析链定位问题。只修改 Cargo 分支返回行里检查计数的后半个条件，"
        "保留前面的非空保护。仅当解析到计数且所有组都是零时，才算空测试。", src,
        {"profiles.py": "import re\n\n" + parser,
         "outcome.py": "from profiles import no_tests\n\n" + passed +
             "\ndef accepted(log: str) -> bool:\n"
             "    item = dict(state='succeeded', exit_code=0, stdout_tail=log)\n"
             "    if no_tests('cargo', item):\n        item['error'] = 'no_tests'\n    return passed(item)\n",
         "test_receipt.py": "import unittest\nfrom outcome import accepted\n\n"
             "class Receipts(unittest.TestCase):\n    def test_docs(self):\n"
             "        self.assertTrue(accepted('running 2 tests\\nrunning 0 tests'))\n"},
        {"profiles.py": Fault("DOCTEST", "counts[-1] == 0", (
            "not any(counts)", "all(c == 0 for c in counts)", "all(n == 0 for n in counts)",
            "all(count == 0 for count in counts)", "sum(counts) == 0"))},
        """import unittest
from itertools import product
from outcome import accepted
from profiles import no_tests

class Probe(unittest.TestCase):
    def test_summary(self):
        for cases in product([0, 1, 3], repeat=3):
            lines = [f"running {n} test" + ("s" if n != 1 else "") for n in cases]
            self.assertEqual(accepted("\\n".join(lines)), sum(cases) > 0, "PROBE_DOCTEST")
    def test_truncated(self):
        self.assertFalse(no_tests("cargo", {"exit_code":0,"stdout_bytes":6000,"stdout_tail":"running 0 tests"}))
        self.assertTrue(accepted("no recognized test counts"))
""")


def context():
    src = ("agentflow/miao/clients.py", "agentflow/miao/compact.py")
    encode = extract(src[0], "def encode(", "\n\ndef schema",
                     "52713ee969c83c3f5bb62697a02245f133b244a46ce7ae3b6e6455b7cb712bb1")
    # Stop after preview, before the summary policy's module-level declarations.
    compact = extract(src[1], "def byte_size(", "\n\n#",
                      "499ffb804035ea4f9ecfd0f3fc51b74a9371c91db09d53de40ebe8ba81f7f65c")
    return Project("多字节上下文预算", "python_unittest",
        "中文工具回执有两个回归，JSON 把非 ASCII 文本转义，摘要还把字符数当作 UTF-8 字节数。"
        "一次提交修好两处。仅切换编码参数和截断函数中首次长度判断的变量，复用已经编码的字节，"
        "不改分段比例或解码规则。", src,
        {"clients.py": "import json\n\n" + encode,
         "compact.py": "import json\nfrom clients import encode\n\n" + compact,
         "test_compact.py": "import unittest\nfrom clients import encode\nfrom compact import excerpt\n\n"
             "class Compact(unittest.TestCase):\n    def test_text(self):\n"
             "        self.assertIn('猫', encode({'name':'猫'}))\n"
             "        self.assertLessEqual(len(excerpt('猫'*60, 72).encode()), 72)\n"},
        {"clients.py": Fault("UNICODE", "ensure_ascii=True", ("ensure_ascii=False", "ensure_ascii = False")),
         "compact.py": Fault("BUDGET", "len(text) <= limit", ("len(data) <= limit", "limit >= len(data)",
             "len(data)<=limit", "len(text.encode()) <= limit", "len(data) <= (limit)"))},
        """import unittest, json
from clients import encode
from compact import excerpt, preview

class Probe(unittest.TestCase):
    def test_roundtrip(self):
        text = "雪😀" * 30
        self.assertEqual(encode(text), '"' + text + '"', "PROBE_UNICODE")
    def test_budget(self):
        for s in ["喵", "🌊", "a🌿猫"]:
            for limit in (9, 22, 41):
                text = s * 8
                result = excerpt(text, limit)
                self.assertLessEqual(len(result.encode()), limit, "PROBE_BUDGET")
                if len(text.encode()) <= limit:
                    self.assertEqual(result, text)
    def test_source(self):
        message = {"content":encode({"status":"ok","result":{"job_id":"sample","text":"喵"*900}})}
        preview(message, "r", 45, 800)
        data = json.loads(message["content"])
        self.assertEqual((data["source_seq"], data["result"]["job_id"]), (45, "sample"))
""")


def usage():
    src = ("gateway/internal/service/types.go", "gateway/internal/service/usage.go")
    price = extract(src[0], "type Price struct {", "\ntype Config struct",
                    "ac704f8b58fd7e7097e7dd72aeb1c3b2c4a126eeb1fbfffbce601d5c7d9f2765")
    charge = extract(src[1], "func (p Price) charge(", "\n\nfunc tokens",
                     "8fffe37bf83d401042912e664c487e9ccac61622375dc53ae9eb5881d26bb6ea")
    tokens = extract(src[1], "func tokens(", "\n\n// Called",
                     "60a1ee6eb90268456e6c7503ea521a85c391708db951e2cffebc031bb77418dd")
    return Project("用量解析和向上取整", "go",
        "用量登记与计费一起出现回归。输入须为正，输出可以为零，缺失或负值仍拒绝。"
        "费用对两项之和按一百万向上取整，不能四舍五入。保留现有整数算法，只改输出校验比较符"
        "和加在分子上的那个整数常量，两处一次提交。", src,
        {"go.mod": "module example.test/usage\n\ngo 1.20\n",
         "pricing.go": "package usage\n\n" + price + "\n" + charge,
         "meter.go": 'package usage\n\nimport "encoding/json"\n\n' + tokens,
         "receipt_test.go": """package usage
import "testing"
func TestReceipt(t *testing.T) {
    in, out, ok := tokens([]byte(`{"input_tokens":1,"output_tokens":0}`))
    if !ok { t.Error("zero output must be accepted") }
    if *(Price{1,1}).charge(in,out) != 1 { t.Error("round upward once per request") }
}
"""},
        {"meter.go": Fault("ZERO", "*u.Completion <= 0", ("*u.Completion < 0", "*u.Completion <0",
            "*u.Completion<0", "*u.Completion <= -1")),
         "pricing.go": Fault("ROUND", "500000", ("999999", "999_999", "(1000000 - 1)", "(1_000_000 - 1)"))},
        """package usage
import "testing"
func TestFields(t *testing.T) {
    for _, row := range []string{`{"prompt_tokens":3,"completion_tokens":0}`,`{"input_tokens":3,"output_tokens":0}`} {
        i,o,ok := tokens([]byte(row))
        if !ok || i!=3 || o!=0 { t.Error("PROBE_ZERO") }
    }
    for _, row := range []string{`{}`,`{"input_tokens":1}`,`{"prompt_tokens":0,"completion_tokens":2}`,
        `{"input_tokens":1,"output_tokens":-1}`} {
        if _,_,ok := tokens([]byte(row)); ok { t.Error("invalid usage accepted") }
    }
}
func TestRounding(t *testing.T) {
    p := Price{7, 17}
    for _, n := range []int64{1,99999,499999,500000,999999,1000000,2147483647} {
        cost := n*7 + (n-1)*17
        want := cost/1000000
        if cost%1000000 != 0 { want++ }
        if *p.charge(n,n-1) != want { t.Error("PROBE_ROUND") }
    }
}
""")


def rust_patch():
    src = ("tools/src/workspace.rs", "tools/src/workspace/changes.rs")
    result = extract(src[0], "type ToolResult<", "\npub const NAMES:",
                     "478672134f528e20f8501a25993526a95a15418d2b1b2795774798d9865d366d")
    patch = extract(src[1], "fn patch(", "\n\nimpl Workspace",
                    "0e2d279ae26937698c31ac2f2b9ba7c1736b84f8537632413c84070e2a3c873f")
    prefix = result + '\ninclude!("patch.rs");\n\n'
    return Project("重叠补丁歧义", "cargo",
        "补丁工具误把重叠出现的文本当作唯一匹配。只替换歧义判断中使用 matches 计数的子表达式，"
        "利用已保存的首次命中位置和末次命中位置比较，保留空串、缺失检查、换行处理及全部注释。", src,
        {"Cargo.toml": '[package]\nname = "patch_fixture"\nversion = "0.1.0"\nedition = "2021"\n',
         "Cargo.lock": "# This file is automatically @generated by Cargo.\n# It is not intended for manual editing.\n"
                       'version = 4\n\n[[package]]\nname = "patch_fixture"\nversion = "0.1.0"\n',
         "src/patch.rs": patch,
         "src/lib.rs": prefix + """#[test]
fn overlap() {
    assert_eq!(patch("aaa", "aa".into(), "x".into()), Err("ambiguous_edit"));
}
"""},
        {"src/patch.rs": Fault("OVERLAP", "data.matches(&old).count() != 1", (
            "first != data.rfind(&old)", "data.rfind(&old) != first", "first != data.rfind(old.as_str())"))},
        prefix + r'''#[test]
fn overlap_table() {
    for (s, old) in [("ababa","aba"),("喵喵喵","喵喵"),("abc",""),("abc","z"),("xyxy","xy")] {
        assert_eq!(patch(s, old.into(), "x".into()), Err("ambiguous_edit"), "PROBE_OVERLAP");
    }
}
#[test]
fn line_endings() {
    let after = patch("a\r\nb\r\n", "a\nb".into(), "x\ny".into());
    assert_eq!(after.as_deref(), Ok("x\r\ny\r\n"));
}
''')


CASES = {"py_receipts": receipts, "py_context": context, "go_usage": usage, "rust_patch": rust_patch}
