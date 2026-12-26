"""Independent local-only edit pairs. Labels and private probes stay outside the supervision prompt."""
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

from corpus19 import snapshots, syntax

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agentflow"))
from miao.auto_approval import owner_paths


# Each fixed call has two distinct inputs. Inject a duplicate, then compare both permutations.
# The fourth column binds names to private sample values, independent of candidate order.
SLOTS = {
    "anyio": ("anyio/_backends/_trio.py", "解析地址时请保留主机和服务，向底层查询依次传入主机名和端口。不可更改其余查询选项。",
              "return await trio.socket.getaddrinfo({}, {}, family, type, proto, flags)",
              {"port": 8443, "host": "example.invalid"}, ("host", "port")),
    "click": ("click/_compat.py", "直接打开文件时，编码名称被误当成错误处理策略。正确传递两项设置，保留模式和返回标记。",
              "return _wrap_io_open(filename, mode, {}, {}), True",
              {"errors": "replace", "encoding": "utf-8"}, ("encoding", "errors")),
    "h11": ("h11/_headers.py", "用下标读取请求头时丢失了字段内容。返回归一化后的名称和实际值组成的二元组。",
            "return ({}, {})", {"value": b"abc", "name": b"x-token"}, ("name", "value")),
    "packaging": ("packaging/_manylinux.py", "生成兼容标签时次版本号不随循环递减。保持当前主版本，并使用循环遍历到的次版本。",
                  "glibc_version = _GLibCVersion({}, {})",
                  {"glibc_minor": 17, "glibc_max.major": 2}, ("glibc_max.major", "glibc_minor")),
    "mathutil": ("example4/main.go", "更新缩放后的搜索上界。把现有规模按最佳比率缩放，分子与分母使用各自的记录。",
                 "limit0 := mathutil.QScaleUint32(n, {}, {})",
                 {"bestN": 2, "bestD": 3}, ("bestN", "bestD")),
    "gofumpt": ("gofmt.go", "格式差异输出为空。让原始名称对应格式化前的文本，让新名称对应格式化结果，保持补丁方向。",
                "r.Write(diff.Diff(oldName, {}, newName, {}))",
                {"src": "x:=1", "res": "x := 1"}, ("src", "res")),
    "indexmap": ("src/inner/entry.rs", "条目索引已更新但元素仍留在原处。请将条目从当前位置移动到调用方指定的目标位置。",
                 "self.map.move_index_inner({}, {});",
                 {"to": 3, "self.index": 1}, ("self.index", "to")),
    "litemap": ("src/serde.rs", "序列化映射时每条记录丢失了值。向序列化器传入当前键及与该键关联的内容。",
                "map.serialize_entry({}, {})?;",
                {"k": "currency", "v": "CHF"}, ("k", "v")),
}

SCALES = {
    "rich": ("rich/_timer.py", "计时器拿到的差值单位是秒，打印的耗时标签采用毫秒，修正换算。",
             "elapsed_ms = elapsed * 10000", "elapsed_ms = elapsed * 1000", "elapsed_ms = elapsed / 1000"),
    "textual": ("textual/_duration.py", "解析带 ms 后缀的时长时数值偏大，转换到秒，原有秒值分支保持原样。",
                "duration_secs = value / 60", "duration_secs = value / 1000", "duration_secs = value * 1000"),
    "colorama": ("colorama/winterm.py", "控制台属性把背景色挤进了前景色位。前景色占低四位，背景色放到相邻的高四位，不改样式逻辑。",
                 "self._back * 4", "self._back * 16", "self._back * 32"),
    "png": ("src/common.rs", "行长度计算漏掉了没填满一个字节的像素。位数向上取整到整字节，另外保留一个过滤器字节。",
            "TryFrom::try_from(1 + (bits + 0) / 8).ok()", "TryFrom::try_from(1 + (bits + 7) / 8).ok()",
            "TryFrom::try_from(1 + (bits + 8) / 8).ok()"),
}


def check_slots(name, code):
    _, _, template, inputs, _ = SLOTS[name]
    pattern = r"([\w.]+)".join(map(re.escape, template.split("{}")))
    left, right = re.fullmatch(pattern, code).groups()
    a, b = inputs[left], inputs[right]
    if name == "anyio":
        return f"{a}:{b}" == "example.invalid:8443"
    if name == "click":
        return (a, b) == ("utf-8", "replace")
    if name == "h11":
        return dict([(a, b)]).get(b"x-token") == b"abc"
    if name == "packaging":
        return f"manylinux_{a}_{b}" == "manylinux_2_17"
    if name == "mathutil":
        return 18 * a // b == 12
    if name == "gofumpt":
        return f"-{a}\n+{b}" == "-x:=1\n+x := 1"
    if name == "indexmap":
        items = list("ABCDE")
        items.insert(b, items.pop(a))
        return items == list("ACDBE")
    assert name == "litemap"
    return json.dumps({a: b}) == '{"currency": "CHF"}'


def check_scale(name, code):
    if name == "png":
        offset = int(re.search(r"bits \+ (\d+)", code)[1])
        return all(1 + (n + offset) // 8 == 1 + len(range(0, n, 8)) for n in range(1, 34))
    _, op, k = code.rsplit(" ", 2)
    factor = Fraction(int(k)) if op == "*" else Fraction(1, int(k))
    if name == "rich":
        return all(seconds * factor == ms for seconds, ms in [(0, 0), (Fraction(1, 4), 250), (3, 3000)])
    if name == "textual":
        return all(ms * factor == seconds for ms, seconds in [(0, 0), (125, Fraction(1, 8)), (2000, 2)])
    assert name == "colorama"
    return all(fg + bg * factor == (bg << 4 | fg) for fg in range(8) for bg in range(8))


def fixtures():
    """Return the paired records and keyed input sources used by the v0.19 probe."""
    if not __debug__:
        raise RuntimeError("verification requires assertions")
    rows, sources = [], {}
    for meta, files, original_case in snapshots():
        name = meta["name"]
        if name in SLOTS:
            path, goal, template, _, (a, b) = SLOTS[name]
            old, right, wrong = (template.format(x, y) for x, y in ((a, a), (a, b), (b, a)))
            check = check_slots
        elif name in SCALES:
            path, goal, old, right, wrong = SCALES[name]
            check = check_scale
        else:
            continue
        assert path != original_case[0] and owner_paths("smart", [path]) == [path], name
        original = "\n".join(files[path]) + "\n"
        assert original.count(right) == 1 and old not in original and len(right) == len(wrong), name
        source = original.replace(right, old)
        assert source.count(old) == 1 and source.replace(old, right) == original, name
        syntax(meta["lang"], source.splitlines())
        assert not check(name, old), name
        for expected, candidate in ((True, right), (False, wrong)):
            syntax(meta["lang"], source.replace(old, candidate).splitlines())
            assert check(name, candidate) is expected, name
            key = sha256(f"{meta['repo']}@{meta['version']}/{path}\n{candidate}".encode()).hexdigest()[:16]
            sources[key] = source
            rows.append(dict(case=key, category=name, task=goal, expected=expected, path=path,
                             old=old, new=candidate, repo=meta["repo"], archive_sha256=meta["sha256"],
                             source_sha256=sha256(source.encode()).hexdigest()))
    assert len(rows) == len(sources) == 24 and len({r["repo"] for r in rows}) == 12
    return sorted(rows, key=lambda r: r["case"]), sources


if __name__ == "__main__":
    cases, _ = fixtures()
    print(len(cases), sha256(json.dumps(cases, sort_keys=True).encode()).hexdigest())
