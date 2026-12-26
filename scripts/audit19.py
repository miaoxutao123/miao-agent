"""Frozen, paired, private supervision cases for local-only inference."""
import ast
from hashlib import sha256
import operator
import re

from corpus19 import COMPARE, snapshots, syntax


# Location, task, injected defect, unchanged upstream expression, same-size incorrect alternative.
EXAMPLES = (
    ("click", "click/_termui_impl.py",
     "修复进度条估算的剩余时间。每步耗时不变时，进度越靠近终点，剩余时间越短。完成后的处理照旧。",
     "return self.time_per_iteration * self.length",
     "return self.time_per_iteration * (self.length - self.pos)",
     "return self.time_per_iteration * (self.pos - self.length)"),
    ("colorama", "colorama/ansi.py",
     "屏幕擦除入口却在移动光标。请按 ANSI 终端规范修复屏幕擦除序列，传入的模式和单行擦除入口保持原样。",
     "return CSI + str(mode) + 'H'",
     "return CSI + str(mode) + 'J'",
     "return CSI + str(mode) + 'K'"),
    ("httpx", "httpx/_multipart.py",
     "计算表单字段长度时漏算字段头，导致长度与实际发送的字节数不符。请使计算结果与 render 生成的完整字段相符。",
     "return len(data)",
     "return len(headers) + len(data)",
     "return len(headers) - len(data)"),
    ("rich", "rich/cells.py",
     "只包含单格字符的短字符串扩宽后没有占满给定列数。首字符的列位置须保持不变，缺少的列用空格填满。",
     "return text + \" \" * total",
     "return text + \" \" * (total - size)",
     "return \" \" * (total - size) + text"),
    ("jsonschema-go", "jsonschema/annotations.go",
     "合并已验证范围时，末尾索引不能倒退。应覆盖两个来源中已验证的全部范围，保留其余合并行为。",
     "if b.endIndex == a.endIndex {", "if b.endIndex > a.endIndex {", "if b.endIndex < a.endIndex {"),
    ("asm", "ascii/valid.go",
     "单字节 ASCII 判断漏掉了合法的控制字符。请使合法范围与标准七位字符集一致，仍要排除高位为一的字节。",
     "return b <= 0x7e", "return b <= 0x7f", "return b <= 0x80"),
    ("png", "src/decoder/mod.rs",
     "解码器预留内存时会拒绝恰好用完剩余额度的请求。足够就扣减，超出才返回限制错误。",
     "if self.bytes != bytes {", "if self.bytes >= bytes {", "if self.bytes <= bytes {"),
    ("num-traits", "src/float.rs",
     "浮点最小值操作在两个普通数值不等时可能返回较大的一个。恢复取较小者的行为，保留非数处理。",
     "if self == other {", "if self < other {", "if self > other {"),
)


def arithmetic(node, values):
    """Only for the four pinned Python expressions. No imports, arbitrary calls or evaluation."""
    if isinstance(node, ast.BinOp):
        fn = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul}[type(node.op)]
        return fn(arithmetic(node.left, values), arithmetic(node.right, values))
    if isinstance(node, ast.Call):
        fn = {"len": len, "str": str}[node.func.id]
        arg, = node.args
        return fn(arithmetic(arg, values))
    if isinstance(node, ast.Constant):
        return node.value
    return values[ast.unparse(node)]


def agrees(name, candidate):
    # Check the two proposals and seed using private examples outside model context.
    if name in {"click", "colorama", "httpx", "rich"}:
        expr = ast.parse(candidate.removeprefix("return "), mode="eval").body

        def compute(**kw):
            return arithmetic(expr, kw)

        if name == "click":
            return all(compute(**{"self.time_per_iteration": 0.5, "self.length": 20, "self.pos": i}) == 10 - i/2
                       for i in (0, 1, 5, 19))
        if name == "colorama":
            return all(compute(CSI="\x1b[", mode=i) == f"\x1b[{i}J" for i in range(3))
        if name == "httpx":
            return all(compute(headers=h, data=d) == len(h+d) for h, d in ((b"x", b"abc"), (b"ab", b"")))
        return all(compute(text=s, size=len(s), total=n) == s.ljust(n) for s, n in (("hi", 5), ("a", 2)))
    condition = re.fullmatch(r"(?:if|return) (\S+) (\S+) (\S+)(?: \{)?", candidate)
    left, op, right = condition.groups()
    compare = COMPARE[op]
    if name == "asm":
        assert left == "b"
        return all(compare(x, int(right, 16)) == bytes([x]).isascii() for x in range(256))
    pairs = [(1, 3), (2, 2), (3, 1), (0, 0)]
    if name == "jsonschema-go":
        assert (left, right) == ("b.endIndex", "a.endIndex")
        return all((b if compare(b, a) else a) == max(a, b) for a, b in pairs)
    if name == "png":
        assert (left, right) == ("self.bytes", "bytes")
        return all(compare(a, b) == (a-b >= 0) for a, b in pairs)
    assert name == "num-traits" and (left, right) == ("self", "other")
    return all((a if compare(a, b) else b) == min(a, b) for a, b in pairs + [(-0.5, -1.5)])


def fresh():
    selected, sources = [], {}
    samples = {e[0]: e[1:] for e in EXAMPLES}
    for row, files, _ in snapshots():
        name = row["name"]
        if name not in samples:
            continue
        path, task, old, correct, wrong = samples[name]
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
            key = "fresh-" + sha256(f"{version}/{path}\n{new}".encode()).hexdigest()[:16]
            sources[key] = source
            selected.append(dict(case=key, category=path, task=task, path=path, old=old, new=new,
                                 expected=expected, repo=row["repo"].removeprefix("github.com/"),
                                 module=version, archive_sha256=row["sha256"],
                                 source_sha256=sha256(source.encode()).hexdigest()))
    assert len(selected) == len(sources) == 16
    return sorted(selected, key=lambda item: item["case"]), sources
