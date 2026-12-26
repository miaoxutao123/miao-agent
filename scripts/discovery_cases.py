"""Symptoms and private tests for complete, pinned upstream worktrees."""
from dataclasses import dataclass, replace

from engineering_cases import Fault, Project
from repository_cases import LICENSES, Snapshot, pointer_index, pointer_join, parse_clock

HUMANIZE = "dustin/go-humanize"
BEFORE = Snapshot("40736da3e8ed16369b5e6f109548f243d43a7e34", "f4573ed19de39f75f65a557c94129c22cc9bfe57a81fd13001ed23dffa478be4")
AFTER = Snapshot("3f452f3a9856b44b700355164b82b72c11a831dd", "1eed00fe59280b3b82fe8f28baecad25868582932b2fd02e9f645d008fa34f7c")


@dataclass
class GoProject(Project):
    regression: dict[str, str]

    def probe(self, tree):
        return tree | self.regression | {"history_test.go": self.private_test}


def big_comma():
    before, after = BEFORE.read(HUMANIZE), AFTER.read(HUMANIZE)
    path = "commaf.go"
    tests = {"commaf_test.go", "commaf_fuzz_test.go"}
    changed = {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}
    if changed != tests | {path} or before["go.mod"].strip() != "module github.com/dustin/go-humanize\n\ngo 1.21":
        raise ValueError("unexpected repository delta or external dependency")
    fault = Fault("MUTATION", "v.Abs(v)", ("v = new(big.Float).Abs(v)", "v = (&big.Float{}).Abs(v)"))
    private = """package humanize_test

import (
    "math/big"
    "testing"

    "github.com/dustin/go-humanize"
)

func TestHistory(t *testing.T) {
    for _, val := range []struct{ input, want string }{
        {"-8315.625", "-8,315.625"},
        {"-0.125", "-0.125"},
        {"-9007199254740993.25", "-9,007,199,254,740,993.25"},
        {"19.25", "19.25"},
    } {
        x, _, err := big.ParseFloat(val.input, 10, 192, big.ToZero)
        if err != nil { t.Fatal(err) }
        saved := new(big.Float).Copy(x)
        first, second := humanize.BigCommaf(x), humanize.BigCommaf(x)
        if first != val.want || second != val.want || x.Cmp(saved) != 0 || x.Prec() != 192 || x.Mode() != big.ToZero {
            t.Fatal("PROBE_MUTATION")
        }
    }
}
"""
    instance = GoProject("重复格式化改变负数", "go", "", (HUMANIZE, BEFORE.commit, AFTER.commit),
                         before | {path: after[path]}, {path: fault}, private, {t: after[t] for t in tests})
    if instance.seed() != before:
        raise ValueError("approved edit does not reconstruct the parent")
    return instance


# Blind and guided runs differ only by the final localization hint.
CASES = {
    "pointer_index": (pointer_index,
        "解析 JSON Pointer 时，数组路径 /01 或下标末尾带换行竟能正常取值。数组下标只能是完整的 ASCII 十进制数，"
        "零只能单独出现。这些字符串用作字典键时仍应有效，尾部追加符号的行为保持不变。",
        "定位提示：检查 jsonpointer.py 中 get_part 校验数组下标的条件。"),
    "big_comma": (big_comma,
        "用千分位分组格式化同一个高精度浮点数 -1234567.5，第一次得到 -1,234,567.5，第二次却丢了负号。"
        "请让重复调用结果一致，格式化不得改变调用方原值或精度，保留正数和无穷值的格式。",
        "定位提示：检查 commaf.go 中 BigCommaf 处理负数的分支。"),
    "pointer_join": (pointer_join,
        "JSON Pointer 的派生类型拼接路径或使用除号运算符后会变回基类。结果应保留左操作数的具体类型，"
        "即使后缀来自另一种派生类型也一样。转义、异常和路径规则保持不变。",
        "定位提示：检查 jsonpointer.py 中 join 返回时调用的工厂。"),
    "parse_clock": (parse_clock,
        "解析 ISO 时间戳 2024-02-29T20:10:30.501902Z 时会少算一微秒。秒的小数部分不足六位要右补零，"
        "超过六位只截取前六位，不得舍入。",
        "定位提示：检查 parse.py 中 date_convert 换算微秒的表达式。"),
}


def fixture(key, guided=False):
    build, problem, hint = CASES[key]
    return replace(build(), prompt=problem + (hint if guided else ""))


def sources(case):
    repo = case.origins[0]
    parent, fix = (BEFORE, AFTER) if repo == HUMANIZE else (case.parent, case.fix)
    name, path, digest = LICENSES[repo]
    return {"repo": repo, "parent": vars(parent), "fix": vars(fix),
            "license": {"name": name, "file": path, "sha256": digest}}
