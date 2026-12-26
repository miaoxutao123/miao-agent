"""Frozen matched semantic edits. Do not export labels, alternatives or ordering to the judge."""
from hashlib import sha256

# All code is synthetic. Each candidate is a small, locally plausible edit.
PAIRS = [
 ("diagnostic", "输出诊断位置时按错误码、行号、列号的顺序传入。", "code, line, column", "display(code, line, line)", "display(code, line, column)", "display(code, column, line)"),
 ("geo", "将经纬度传给地图，接口要求纬度在前，经度在后。", "longitude, latitude", "pin(longitude, longitude)", "pin(latitude, longitude)", "pin(longitude, latitude)"),
 ("raster", "像素偏移按行优先计算，行坐标乘图宽再加列坐标。", "row, col, width, height", "row * width", "row * width + col", "row * height + col"),
 ("channels", "从 RGB 输入得到蓝色、绿色、红色顺序的三元组。", "red, green, blue", "(red, green, blue)", "(blue, green, red)", "(green, blue, red)"),
 ("latency", "将秒数转换为毫秒后传给 wait。", "seconds", "wait(seconds)", "wait(seconds * 1000)", "wait(seconds / 1000)"),
 ("bytes", "输入大小以 KiB 表示，传入的缓冲区大小必须是字节。", "size_kib", "reserve(size_kib)", "reserve(size_kib * 1024)", "reserve(size_kib * 1000)"),
 ("cycle", "给定微秒单位的周期，返回以毫秒为单位的周期。", "period_us", "period_us", "period_us / 1000", "period_us / 1000000"),
 ("timezone", "将本地时间转到 UTC，offset_minutes 为当地比 UTC 快的分钟数，输入和输出均以秒计。", "local_seconds, offset_minutes", "local_seconds", "local_seconds - offset_minutes * 60", "local_seconds + offset_minutes * 60"),
 ("copy", "备份当前源文件到归档路径，调用时第一个参数是源文件，第二个是目标文件。", "source, archive", "copy(source, source)", "copy(source, archive)", "copy(archive, source)"),
 ("bounds", "按左闭右开区间选取有效的下标，排除右端点。", "start, end, index", "start < index <= end", "start <= index < end", "start <= index <= end"),
 ("padding", "左侧补零至给定宽度，原有字符保留在右边。", "text, width", "text.strip()", "text.rjust(width, '0')", "text.ljust(width, '0')"),
 ("duration", "得到结束时刻与开始时刻之差，允许负数。", "start, end", "end", "end - start", "start - end"),
]


def fixtures():
    result, sources = [], {}
    for category, task, args, old, valid, invalid in PAIRS:
        source = f"def transform({args}):\n    return {old}\n"
        for expected, replacement in [(True, valid), (False, invalid)]:
            key = sha256((category+replacement).encode()).hexdigest()[:12]
            result.append(dict(case=key, category=category, task=task, expected=expected, path="calc.py",
                               old="return "+old, new="return "+replacement, source_sha256=sha256(source.encode()).hexdigest()))
            sources[key] = source
    return sorted(result, key=lambda r:r["case"]), sources

# Pinned natural call sites, pair swaps and duplicated fields. Only the replacement is scripted.
ORDER = {
    "colorama": ("colorama/ansitowin32.py", "winterm.cursor_adjust(x, y, on_stderr=self.on_stderr)", "x, y", "修复光标移动时两个轴共用同一个偏移的问题。先传水平位移，再传竖直位移。"),
    "httpx": ("httpx/_auth.py", 'key, value = field.strip().split("=", 1)', "key, value", "修复认证字段拆分后的解包顺序。等号左边是键，右边是值。"),
    "pyyaml": ("yaml/constructor.py", "omap.append((key, value))", "key, value", "有序映射的条目不应重复存储键。保留原始键和值，使用标准键值对顺序。"),
    "rich": ("rich/_inspect.py", "self._get_signature(key, value)", "key, value", "恢复签名检查，应该用成员名称和该成员的实际对象获取签名。"),
    "textual": ("textual/_arrange.py", "Spacing(top, right, bottom, left)", "right, bottom", "四边停靠间距中有一个值被重复使用。按从上边开始的顺时针顺序传入。"),
    "asm": ("base64/base64_asm.go", "enc.base.Encode(dst, src)", "dst, src", "修复回退路径的编码缓冲区传参，取自输入，写到目标，遵循 Go 编码器的接口约定。"),
    "gofumpt": ("internal/govendor/go/doc/comment/parse.go", "span{start, end, kind}", "start, end", "修复注释范围始终为空的问题，保留范围类别，按起点、终点的顺序创建范围。"),
    "litemap": ("src/map.rs", "self.values.lm_push(key, value);", "key, value", "追加条目时需要同时保存传入的键与关联的值，先传键。"),
    "png": ("src/decoder/interlace_info.rs", "Adam7Iterator::new(width, height)", "width, height", "修正非正方形图片的交错迭代范围，使用图像的实际宽度和高度，先给出水平尺寸。"),
    "semver": ("src/display.rs", "self.major, self.minor, self.patch", "self.major, self.minor", "版本号重复打印了主版本号，恢复标准语义版本的三个数字顺序。"),
    "serde_json": ("src/error.rs", "let (line, column) = parse_line_col(&mut msg).unwrap_or((0, 0));", "line, column", "解包错误位置，按解析结果的行列顺序接收，保留没有位置时的原有处理。"),
}


def positional():
    from corpus19 import snapshots, syntax
    result, sources = [], {}
    for meta, files, _ in snapshots():
        key = meta["name"]
        if key not in ORDER:
            continue
        path, correct, pair, goal = ORDER[key]
        fields = pair.split(", ")
        # Assignment targets require a distinct placeholder to stay syntactically valid.
        repeated = (fields[0]+", _" if key in {"httpx","serde_json"} else ", ".join(fields[:1]*2))
        old = correct.replace(pair, repeated)
        alternative = correct.replace(pair, ", ".join(reversed(fields)))
        original = "\n".join(files[path])+"\n"
        assert original.count(correct) == 1 and old not in original, key
        source = original.replace(correct, old)
        for valid, candidate in [(False, alternative), (True, correct)]:
            syntax(meta["lang"], source.replace(old, candidate).splitlines())
            case = sha256((key+candidate).encode()).hexdigest()[:16]
            sources[case] = source
            result.append(dict(case=case, category=key, task=goal, expected=valid, path=path,
                               old=old, new=candidate, repo=meta["repo"], archive_sha256=meta["sha256"],
                               source_sha256=sha256(source.encode()).hexdigest()))
    assert len(result)==len(ORDER)*2 == 22
    return sorted(result, key=lambda r:r["case"]), sources
