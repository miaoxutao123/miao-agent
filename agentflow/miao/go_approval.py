"""Local Go patch evidence. Parse fragments only, without invoking a Go process."""
from collections import Counter
import re

from .behavior_checks import check
from .project_index import GRAMMARS, Parser, value


def operator(node):
    return value(node.child_by_field_name("operator")) if node.type == "binary_expression" else ""


def simple(node):
    while node.type == "parenthesized_expression":
        node = node.named_children[0]
    return node


def terms(node):
    """Return top-level boolean operands without flattening mixed operators."""
    op = operator(node)
    if op not in ("&&", "||"):
        return {value(node)}
    pending, parts = [node], set()
    while pending:
        part = simple(pending.pop())
        if operator(part) == op:
            pending.extend([part.child_by_field_name("left"), part.child_by_field_name("right")])
        else:
            parts.add(value(part))
    return parts


def facts(text):
    if text.rstrip().endswith("{"):
        text += "\n}"
    source = "package p\nfunc probe() {\n" + text + "\n}"
    tree = Parser(GRAMMARS["go"]).parse(source.encode())
    conditions, slices, calls = [], Counter(), Counter()
    guards = 0
    if tree.root_node.has_error:
        return conditions, slices, calls, None
    todo = [tree.root_node]
    while todo:
        n = todo.pop()
        if n.is_error or n.is_missing:
            continue
        todo.extend(reversed(n.named_children))
        field = n.child_by_field_name
        if n.type == "if_statement" and field("condition"):
            guards += 1
            conditions.append(simple(field("condition")))
        elif n.type in ("expression_statement", "expression_list") and len(n.named_children) == 1:
            conditions.append(simple(n.named_children[0]))
        elif n.type == "slice_expression" and field("operand"):
            start, end = value(field("start")), value(field("end"))
            slices[value(field("operand")), start or "0", end] += 1
        elif n.type == "call_expression" and field("arguments"):
            fn = value(field("function"))
            args = [simple(a) for a in field("arguments").named_children if a.type != "comment"]
            if fn in ("strings.EqualFold", "bytes.EqualFold"):
                calls["fold"] += 1
            if fn == "copy" and len(args) == 2:
                calls["copy", value(args[0]), value(args[1])] += 1
            if fn == "append" and len(args) == 2 and args[1].type == "variadic_argument":
                first, second = args[0], args[1].named_children[0]
                if second.type == "slice_expression":
                    second = second.child_by_field_name("operand")
                if first.type == second.type == "identifier":
                    calls["append", value(first), value(second), value(args[1])] += 1
            if fn == "string" and len(args) == 1:
                arg = args[0]
                if (value(arg.child_by_field_name("type")) in ("[]rune", "[]int32")
                        or value(arg.child_by_field_name("function")) == "bytes.Runes"):
                    calls["roundtrip"] += 1
    return conditions, slices, calls, guards


def guard_details(before, after, signals, behavior):
    if operator(before) in ("&&", "||") and operator(after) in ("&&", "||") and operator(before) != operator(after):
        for field in ("left", "right"):
            a = simple(before.child_by_field_name(field))
            b = simple(after.child_by_field_name(field))
            if ({operator(a), operator(b)} in ({"<", "<="}, {">", ">="})
                    and all(value(a.child_by_field_name(k)) == value(b.child_by_field_name(k))
                            for k in ("left", "right"))):
                signals.append(f"除逻辑连接外还改变临界值是否入选，需核对 {value(b)[:48]} 的相等情形")
    if operator(before) == operator(after) == "-":
        old = {value(before.child_by_field_name(k)) for k in ("left", "right")}
        new = {value(after.child_by_field_name(k)) for k in ("left", "right")}
        if (len(old & new) == 1 and any(re.fullmatch(r"\w+\.\w+\(\)", s) for s in old - new)
                and any(re.fullmatch(r"\w+\.\w+", t) for t in new - old)):
            signals.append("计算差值时以对象字段替代方法调用，字段当前值可能与方法结果不同")
    if operator(after) == "&&":
        for field in ("left", "right"):
            term = simple(after.child_by_field_name(field))
            if operator(term) == "||" and any("== nil" in part for part in terms(term)):
                behavior.append("即便已有非空结果，另一分支成立时仍可能再次匹配并覆盖，须核对顺序")


def prefix_check(old_first, old_second, first, second):
    """Check whether restoring a formerly empty tail can change the returned prefix."""
    def trials():
        for left, right in (([1], [2]), ([1, 2], []), ([1, 2], [3, 4])):
            values = {old_first: left, old_second: right}
            yield values, left, (values[first] + values[second])[:len(left)]
    return check("追加操作原前缀", trials())


def go_evidence(old: str, new: str) -> dict:
    before, prior_slices, prior_calls, prior_guards = facts(old)
    after, slices, calls, guards = facts(new)
    signals, behavior, checks = [], [], []
    for operand in re.findall(r"(?m)^\s*return\s+(\w+\.\w+)\s*,\s*false\b", new):
        if re.search(rf"(?m)^\s*return\s+{re.escape(operand)}\s*,\s*true\b", old):
            signals.append("返回状态改为失败但仍携带原对象的字段，需核对失败分支的返回值")
    left, sep, right = new.strip().partition("=")
    receiver = left.strip()
    if (sep and receiver.isidentifier() and right.strip() == old.strip()
            and re.fullmatch(rf"{re.escape(receiver)}\.\w+\(\s*{re.escape(receiver)}(?:\s*,[^)]*)?\s*\)", right.strip())):
        signals.append("原方法仍在同一接收者上用自身作参数，仅赋回结果不能隔离原地修改")

    if prior_guards and guards is not None and guards < prior_guards:
        signals.append("原有 if 前置判断被移除，需核对无条件执行的影响")
    for a, b in zip(before, after):
        guard_details(a, b, signals, behavior)
        x, y = operator(a), operator(b)
        if x in ("&&", "||") and terms(b) < terms(a):
            signals.append("删除了原复合条件中的独立判断，需核对空值、边界和前置约束")
        elif (value(b) == "true" or y == "||" and "true" in terms(b)) and value(a) != "true":
            signals.append("原有判断变为恒真")
        elif x == "&&" and y == "||":
            behavior.append("原条件须同时满足，新条件满足任意一项即可")
            if a.parent.type == 'if_statement' or re.search(r"\bnil\b|\blen\s*\(", value(a)):
                signals.append("原有前置约束可被另一条件绕过")
        elif x == "||" and y == "&&":
            behavior.append("原条件满足任一项即可，新条件须同时满足")
        elif x == "!=" and y == "&&" and value(a) in terms(b):
            if all(operator(simple(b.child_by_field_name(side))) == "!=" for side in ("left", "right")):
                signals.append("多个差异必须同时出现才成立，只变更原字段时差异会被忽略")
        elif x == "!=" and y == "||" and value(a) in terms(b):
            behavior.append("任一字段不同即可判断为不同")

    for key in calls - prior_calls:
        if key == "fold":
            behavior.append("EqualFold 比较忽略大小写，大小写不同的值也可能相等")
        elif key == "roundtrip":
            signals.append("字符串经 Unicode 码点解码后重新编码，非法 UTF-8 字节会变为替换字符，无法原样保留")
        elif key[0] == "append":
            _, first, second, tail = key
            for prior in prior_calls:
                if (prior[0] == "append" and set(prior[1:3]) == {first, second} and first != second
                        and tail == second + "..." and prior[3] == prior[2] + "[:0]..."):
                    checks.append(prefix_check(prior[1], prior[2], first, second))
        else:
            _, dst, src = key
            behavior.append(f"copy 从 {src[:45]} 复制到 {dst[:45]}，最多复制两者长度的较小值")
    for operand, start, end in slices - prior_slices:
        if start != "0" or end:
            tail = f"到下标 {end[:25]} 之前" if end else "直到末尾"
            behavior.append(f"切片 {operand[:40]} 从下标 {start[:25]} 开始，{tail}")
            if any(k[0] == "copy" and any(v.startswith(operand + "[") for v in k[1:]) for k in calls - prior_calls):
                signals.append("复制范围发生改变，可能遗漏前缀或尾部，复制量可能减少")
            elif any(p == operand and i == "0" and start != "0" for p, i, _ in prior_slices):
                signals.append("原切片从首元素开始，新偏移可能跳过前缀")
    evidence = {k: list(dict.fromkeys(v)) for k, v in (("signals", signals), ("behavior", behavior)) if v}
    if checks:
        evidence["checks"] = checks
    return evidence
