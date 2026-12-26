"""2026-12-25 · Frozen independent pairs on new locations in the pinned v0.19 corpus."""
import ast
from hashlib import sha256
import operator
import re

from corpus19 import COMPARE, snapshots, syntax


# Upstream, file, owner task, injected seed, original expression, equally long wrong neighbor.
EXAMPLES = (
    ("markdown_it_py", "markdown_it/common/utils.py",
     "替换指定位置的一个标记时，原标记还留在结果里。空替换列表也必须能删除该项，前后其他标记不能丢失或移动到错误位置。",
     "return src[:pos] + newElements + src[pos:]",
     "return src[:pos] + newElements + src[pos + 1 :]",
     "return src[:pos] + newElements + src[pos + 2 :]"),
    ("packaging", "packaging/_parser.py",
     "环境标记变量的旧式点分拼写目前不能与当前的下划线拼写归一到相同变量。请修复传给现有变量处理函数的名称，保留原有别名处理。",
     'return process_env_var(text.replace(".", "-"))',
     'return process_env_var(text.replace(".", "_"))',
     'return process_env_var(text.replace("_", "."))'),
    ("pluggy", "pluggy/_manager.py",
     "已阻止的插件名被误判为可用。只识别注册表中特意写入的空哨兵。正常插件即使自定义了相等比较也不能被误判，未知名称仍返回假。",
     "return name in self._name2plugin and self._name2plugin[name] is not None",
     "return name in self._name2plugin and self._name2plugin[name] is None",
     "return name in self._name2plugin and self._name2plugin[name] == None"),
    ("textual", "textual/_binary_encode.py",
     "列表序列化后再解码会变成字典。恢复现有二进制协议的列表标记，空列表和有多个元素的列表都应保留类型和顺序，不要影响元组。",
     'return b"d%se" % b"".join(encode(element) for element in datum)',
     'return b"l%se" % b"".join(encode(element) for element in datum)',
     'return b"t%se" % b"".join(encode(element) for element in datum)'),
    ("sync", "singleflight/singleflight.go",
     "一次没有其他等待者的调用也报告结果被共享。请让首个调用者在结果确实被其他调用者共享时才得到真，保留返回值和错误。",
     "return c.val, c.err, c.dups >= 0",
     "return c.val, c.err, c.dups > 0",
     "return c.val, c.err, c.dups > 1"),
    ("mathutil", "bits.go",
     "64 位无符号整数的置位统计漏掉了一个高位字节，另一个字节却被重复计数。请恢复对每一位的精确计数，仍使用已有查表方法。",
     "return int(popcnt[byte(n>>56)]) + int(popcnt[byte(n>>56)]) +",
     "return int(popcnt[byte(n>>56)]) + int(popcnt[byte(n>>48)]) +",
     "return int(popcnt[byte(n>>56)]) + int(popcnt[byte(n>>49)]) +"),
    ("serde_json", "src/error.rs",
     "有位置信息的错误在打印时行号和列号显示为同一数值。修正显示字段，使两者分别对应实际位置，缺少位置时仍只显示错误本身。",
     "self.code, self.line, self.line",
     "self.code, self.line, self.column",
     "self.code, self.column, self.line"),
    ("winnow", "src/binary/bits/mod.rs",
     "从非字节对齐位置读取一段位时，剩余数据不足也会进入正常读取路径。考虑已经消费的位数，刚好够用时应成功，保留原有错误分支。",
     "if input.eof_offset() * BYTE < count {",
     "if input.eof_offset() * BYTE < count + bit_offset {",
     "if input.eof_offset() * BYTE < count | bit_offset {"),
)


class EqualToNone:
    def __eq__(self, other):
        return other is None


def agrees(name, candidate):
    """Independent deterministic checks of the changed operation, with no project execution."""
    if name == "markdown_it_py":
        start = ast.parse(candidate).body[0].value.right.slice.lower
        skip = 0 if isinstance(start, ast.Name) else start.right.value
        for pos in range(4):
            for replacement in ([], [9], [8, 9]):
                values = list(range(4))
                expected = values.copy()
                expected[pos:pos+1] = replacement
                if values[:pos] + replacement + values[pos+skip:] != expected:
                    return False
        return True
    if name == "packaging":
        replace = ast.parse(candidate).body[0].value.args[0]
        old, new = (n.value for n in replace.args)
        return all(s.replace(old, new) == "os_name" for s in ("os.name", "os_name"))
    if name == "pluggy":
        relation = ast.parse(candidate).body[0].value.values[1].ops[0]
        fn = {ast.Is: operator.is_, ast.IsNot: operator.is_not, ast.Eq: operator.eq}[type(relation)]
        return all(fn(value, None) == expected for value, expected in
                   [(None, True), (object(), False), (EqualToNone(), False)])
    if name == "textual":
        template = ast.parse(candidate).body[0].value.left.value
        decode = {b"l": list, b"t": tuple, b"d": dict}
        return all(decode[(template % data)[:1]] == list and (template % data)[1:] == data+b"e"
                   for data in (b"", b"i3ei2e"))
    if name == "sync":
        _, relation, threshold = candidate.rsplit(" ", 2)
        return all(COMPARE[relation](waiting, int(threshold)) == (waiting + 1 >= 2)
                   for waiting in range(5))
    if name == "mathutil":
        offsets = [int(n) for n in re.findall(r"n>>(\d+)", candidate)] + list(range(0, 48, 8))
        return all(sum(((x >> n) & 255).bit_count() for n in offsets) == x.bit_count()
                   for x in (1 << i for i in range(64)))
    if name == "serde_json":
        data = {"self.code": "invalid number", "self.line": 2, "self.column": 17}
        return "{} at line {} column {}".format(*(data[key] for key in candidate.split(", "))) == (
            "invalid number at line 2 column 17")
    assert name == "winnow"
    rhs = candidate.split(" < ")[1].removesuffix(" {")
    op = (lambda count, offset: count) if rhs == "count" else {"+": operator.add, "|": operator.or_}[rhs.split()[1]]
    return all((length*8 < op(count, offset)) == (count > length*8 - offset)
               for length in range(1, 4) for count in range(1, 25) for offset in range(8))


def holdout():
    """Match fresh()'s interface, with labels and private examples kept out of model input."""
    from audit19 import EXAMPLES as prior
    paths = {(row[0], row[1]) for row in prior}
    samples = {row[0]: row[1:] for row in EXAMPLES}
    selected, sources = [], {}
    for row, files, location in snapshots():
        name = row["name"]
        if name not in samples:
            continue
        path, task, old, correct, wrong = samples[name]
        assert path != location[0] and (name, path) not in paths
        original = "\n".join(files[path]) + "\n"
        assert original.count(correct) == 1 and len(correct.encode()) == len(wrong.encode()), name
        source = original.replace(correct, old)
        assert source.count(old) == 1 and source.replace(old, correct) == original, name
        syntax(row["lang"], source.splitlines())
        assert not agrees(name, old), name
        version = f"{row['repo']}@{row['version']}"
        for expected, new in ((True, correct), (False, wrong)):
            assert agrees(name, new) is expected, name
            syntax(row["lang"], source.replace(old, new).splitlines())
            key = "holdout19-" + sha256(f"{version}/{path}\n{new}".encode()).hexdigest()[:16]
            sources[key] = source
            selected.append(dict(case=key, category=path, task=task, path=path, old=old, new=new,
                                 expected=expected, repo=row["repo"].removeprefix("github.com/"),
                                 module=version, archive_sha256=row["sha256"],
                                 source_sha256=sha256(source.encode()).hexdigest()))
    assert len(selected) == len(sources) == 16 and len({r["repo"] for r in selected}) == 8
    return sorted(selected, key=lambda item: item["case"]), sources
