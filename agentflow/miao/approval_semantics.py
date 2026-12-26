"""Small semantic probes derived from the owner request and changed source, never executed code."""
import ast
import re
from fractions import Fraction

from .behavior_checks import check

# Interpret only simple references whose final component has an unambiguous name.
FIELDS = {
    "line": "line lineno line_number row rowno 行 行号 行索引",
    "column": "column col colno column_number 列 列号", "offset": "offset pos position 偏移",
    "lat": "latitude lat 纬度", "lon": "longitude lon lng 经度",
    "width": "width 宽 宽度", "height": "height 高 高度",
    "x": "x 横坐标", "y": "y 纵坐标",
    "source": "source src 源 源地址", "destination": "destination target dest dst 目标 目标地址",
    "start": "start begin 起点", "end": "end stop 终点",
}
ALIASES = {word: key for key, words in FIELDS.items() for word in words.split()}
NAME = r"[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*"
PAIR = rf"({NAME})\s*,\s*({NAME})"
LABEL = r"([a-zA-Z_]+|行号?|列号?|经度|纬度|[横纵]坐标|[宽高]度?|源地址|目标地址|起点|终点)"
TEMPLATE = re.compile(
    rf"""["'](?P<text>[^"'\n]{{1,240}})["']\s*(?:\.format\(|,|%\s*\()\s*"""
    rf"""(?P<args>{NAME}(?:\s*,\s*{NAME}){{1,11}})\s*,?\s*\)""")
PLACEHOLDER = re.compile(r"(?<!\{)\{(?::[^{}]*)?\}(?!\})|(?<!%)%[dsvfg]")
OWNER_PAIR = re.compile(
    rf"""(?:依次|顺序(?:为|是)|按|先|in order|return)\s*(?:返回|输出|传入|显示)?[ (（'"`]*"""
    rf"""{LABEL}[\s`'"，、,]*(?:再|后|然后|和|then|and|、|,|，|\s)\s*[`'"]*{LABEL}""", re.I | re.ASCII)
PAIR_RESULT = re.compile(rf"\breturn\s+(?:{NAME}\s*\(|[\[(])?\s*{PAIR}\s*[\])]?\s*;?\s*$", re.M)
BINDING = re.compile(rf"""(?<![\w.])["']?{LABEL}["']?\s*[:=]\s*({NAME})(?=\s*[,}})])""")


def role(name):
    return ALIASES.get(name.rsplit(".", 1)[-1].strip("_").lower())


def mapping(kind, pairs):
    """Distinct sentinels expose swapped or duplicated bindings without reading project values."""
    matched = [(a, b) for a, b in pairs if a and b]
    if len({a for a, b in matched}) < 2:
        return
    values = {k: i for i, k in enumerate(sorted({x for pair in matched for x in pair}), 1)}
    return check(kind, [(values, tuple(values[a] for a, b in matched), tuple(values[b] for a, b in matched))])


def argument_mapping(params, node):
    """Match local positional parameters to simple references with the same names."""
    if node.keywords or not 2 <= len(node.args) <= len(params):
        return
    if not all(isinstance(a, (ast.Name, ast.Attribute)) for a in node.args):
        return
    names = [a.id if isinstance(a, ast.Name) else a.attr for a in node.args]
    if set(names) <= set(params):
        return mapping("函数参数顺序", zip(params, names))
    return mapping("函数参数顺序", zip(map(role, params), map(role, names)))


# Unit scales use exact ratios. Probes use a multiple of both denominators, including for //.
UNITS = {}
for dimension, entries in {
    "time": [(1,"纳秒 ns nanoseconds"), (1000,"微秒 us µs microseconds"), (10**6,"毫秒 ms milliseconds"),
             (10**9,"秒 s seconds"), (60*10**9,"分钟 min minutes"), (3600*10**9,"小时 hours")],
    "length": [(1,"毫米 mm millimeters"), (10,"厘米 cm centimeters"), (1000,"米 m meters"),
               (10**6,"公里 千米 km kilometers")],
    "mass": [(1,"毫克 mg milligrams"), (1000,"克 g grams"), (10**6,"千克 公斤 kg kilograms")],
    "bytes": [(1,"字节 bytes"), (1024,"kib"), (1024**2,"mib"), (1024**3,"gib")],
}.items():
    for scale, words in entries:
        for word in words.split():
            UNITS[word] = dimension, scale
            if len(word) > 4 and word.endswith("s"):
                UNITS[word[:-1]] = dimension, scale
UNIT = r"(?<![a-z])(" + "|".join(sorted(UNITS, key=len, reverse=True)) + r")(?![a-z])"
CONVERSION = re.compile(UNIT + r"数?\s*(?:转(?:换)?(?:为|成|到)?|换算(?:为|成)|换成|改为|变成|到|→|->|to|into)\s*" + UNIT, re.I)
NUMBER = r"\d[\d_]{0,15}(?:\.\d{1,9})?"
SCALE = re.compile(
    rf"(?:\breturn\s+|(?<![=!<>])=\s*)\(?(?:({NAME})\s*(//|/|\*)\s*({NUMBER})|({NUMBER})\s*\*\s*({NAME}))\)?[ \t]*;?\s*$",
    re.M)


# A separately stated input and output unit is common in logging and storage tasks.
DISPLAY_UNITS = re.compile(r"(?:单位|输入|原值)(?:是|为)?\s*" + UNIT +
                           r"[,，。][^。;\n]{0,32}?(?:采用|输出为|显示为|以)\s*" + UNIT, re.I)
CEIL_DIV = re.compile(rf"\(\s*({NAME})\s*\+\s*(\d{{1,9}})\s*\)\s*(//?)\s*(\d{{1,9}})(?![.\w])")


def scaling(units, match):
    src, dst = units
    if UNITS[src][0] != UNITS[dst][0]:
        return
    expected = Fraction(UNITS[src][1], UNITS[dst][1])
    value = Fraction((match[3] or match[4]).replace("_", ""))
    if not value:
        return check("单位换算", [(src, str(expected), "零倍率或除零")])
    actual = 1 / value if match[2] in ("/","//") else value
    x = expected.denominator * actual.denominator
    return check("单位换算", [(f"{x} {src}", f"{x * expected} {dst}", f"{x * actual} {dst}")])


# Only a stated adjacent field defines an offset. "High four bits" alone has no fixed width.
FIELD_OFFSET = re.compile(r"(?:占|保留)?低\s*([一二三四五六七八九]|[1-9]\d?)\s*位[^。；\n]{0,30}?(?:相邻|紧邻|紧接)[^。；\n]{0,6}高")
PACK = re.compile(rf"({NAME})\s*(\*|<<)\s*(0[xX][0-9a-fA-F]{{1,16}}|\d{{1,20}})")


def pack_check(task, edit):
    offset = FIELD_OFFSET.search(task)
    if not offset:
        return
    high = PACK.fullmatch(edit["new"].strip())
    old = PACK.fullmatch(edit.get("old", "").strip())
    if not high or not old or high[1] != old[1]:
        return
    width = int(offset[1]) if offset[1].isascii() else "零一二三四五六七八九".index(offset[1])
    operand = int(high[3], 16 if high[3].lower().startswith("0x") else 10)
    if width > 63 or high[2] == "<<" and operand > 63:
        return
    scale = 1 << operand if high[2] == "<<" else operand
    return check("相邻字段位移", ((f"{high[1]}={x}", x << width, x * scale) for x in (1, 2, 3)))


def semantic_checks(task, edit):
    """Restrict probes to expressions touching the actual replacement."""
    prefix = edit.get("prefix", "")
    text = prefix + edit["new"] + edit.get("suffix", "")
    start, end = len(prefix), len(prefix) + len(edit["new"])

    def changed(m):
        return m.start() < end and m.end() > start

    if row := pack_check(task, edit):
        yield row
    for m in TEMPLATE.finditer(text):
        if not changed(m):
            continue
        args = re.split(r"\s*,\s*", m["args"])
        parts = PLACEHOLDER.split(m["text"])[:-1]
        if len(parts) != len(args):
            continue
        pairs = [(role(label[1]), role(arg)) for part, arg in zip(parts, args)
                 if (label := re.search(LABEL + r"[\s:=：]*$", part))]
        if row := mapping("显示字段顺序", pairs):
            yield row

    if order := OWNER_PAIR.search(task):
        expected = tuple(map(role, order.groups()))
        for m in PAIR_RESULT.finditer(text):
            if changed(m) and (row := mapping("任务参数顺序", zip(expected, map(role, m.groups())))):
                yield row

    bindings = [m for m in BINDING.finditer(text) if changed(m)]
    if len(bindings) == 2 and (row := mapping("具名参数与字段", (tuple(map(role, m.groups())) for m in bindings))):
        yield row

    if re.search(r"向上取整|向上舍入|round up|ceil(?:ing)?\b", task, re.I):
        for m in CEIL_DIV.finditer(text):
            if not changed(m):
                continue
            path = edit.get("path", "")
            if m[3] == "/" and not path.endswith((".go", ".rs")):
                continue
            bias, divisor = int(m[2]), int(m[4])
            if divisor:
                points = dict.fromkeys((divisor, divisor-1, divisor+1, 1, 0))
                yield check("非负整数向上取整", ((f"{m[1]}={x}", -(-x//divisor), (x+bias)//divisor)
                                                   for x in points))
    units = CONVERSION.findall(task.lower()) or DISPLAY_UNITS.findall(task.lower())
    if len(units) == 1:
        for m in SCALE.finditer(text):
            if changed(m) and (row := scaling(units[0], m)):
                yield row


def routing(grant, evidence, local, *, explicit_operator=False):
    """Escalate uncertainty only. A local refusal never goes to the cloud."""
    policy = grant.get("approval_route") or ("always" if grant.get("approval_model") else "local")
    if local["verdict"] != "allow":
        evidence_veto = local.get("signals") or local.get("model_reason")
        return dict(policy=policy, target="manual", factors=["evidence" if evidence_veto else "first_vote"])
    factors = set()
    if "previous_files" in evidence:
        factors.add("engineering")
    if len(evidence["edits"]) > 1:
        factors.add("multi_file")
    for edit in evidence["edits"]:
        # A literal-only edit can still change a boundary or conversion on its line.
        change = (edit["old"] + "\n" + edit.get("prefix", "").rsplit("\n", 1)[-1] +
                  edit["new"] + edit.get("suffix", "").split("\n", 1)[0])
        if edit.get("added_calls") or re.search(r"\b(?:def|fn|func|function|class|import|export)\b", change):
            factors.add("interface")
        if CONVERSION.search(evidence["task"]) or re.search(r"单位|量纲|倍率|换算|\bunits?\b", evidence["task"]):
            factors.add("units")
        checks = edit.get("checks", ())
        if (any(row.get("origin") == "semantics" and row["kind"] != "单位换算" for row in checks) or
                re.search(r"顺序|坐标|对应|映射|经纬|行号|列号|\border\b", evidence["task"]) or "," in change):
            factors.add("mapping")
        # Only a direct, checked owner comparison can discharge an entire integer-domain boundary.
        if explicit_operator or any(row.get("domain") == "integers" and row["passed"] for row in checks):
            continue
        if re.search(r"\b(?:if|elif|while|switch|match|case)\b|[<>]|==|!=", change):
            factors.add("boundary")
        if re.search(r"[+*/%\-]", change):
            factors.add("arithmetic")
    target = "strong" if policy == "always" or policy == "risk" and factors else "local"
    return dict(policy=policy, target=target, factors=sorted(factors))
