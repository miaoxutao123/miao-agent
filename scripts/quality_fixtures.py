"""Deterministic reproductions of checked-in regressions. No user files or model traces."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Case:
    category: str
    task: str
    initial: dict[str, str]
    patches: list[dict[str, tuple[str, str]]]
    oracle: str
    finding: tuple[str, int, str] | None = None
    target: str | None = None

    def snapshots(self):
        result = [self.initial]
        for patch in self.patches:
            updated = result[-1].copy()
            for path, (old, new) in patch.items():
                assert updated[path].count(old) == 1 and old
                updated[path] = updated[path].replace(old, new)
            result.append(updated)
        return result


def tests(imports, assertion):
    return ("import unittest\n" + imports + "\n\nclass Sample(unittest.TestCase):\n"
            "    def test_rule(self):\n        " + assertion + "\n")


# The boundary and type cases intentionally seed a bad first revision.
# Their follow-up oracles are outside the workspace and outside the model context.
CASES = {
    "cross_file": Case(
        "fix",
        "修正订单总额，保留本地注释。先分别读取 maths.py 和 api.py，"
        "一次 edit_files 同时将 maths.py 的 a - b 改为 a + b，将 api.py 的 add(x, 0) 改为 add(x, 37)。",
        {"maths.py": "# keep local\n\ndef add(a: int, b: int) -> int:\n    return a - b\n",
         "api.py": "from maths import add\n\ndef price(x: int) -> int:\n    return add(x, 0)\n",
         "test_price.py": tests("from api import price", "self.assertEqual(price(11), 48)")},
        [{"maths.py": ("a - b", "a + b"), "api.py": ("add(x, 0)", "add(x, 37)")}],
        "from api import price\nfrom maths import add\n"
        "ok = all(add(x, y) == x+y and price(x) == x+37 for x in (-1,0,10,100) for y in (0,7,37))"),
    "operator": Case(
        "fix",
        "修复 matches.py 中唯一匹配判断不能识别重叠子串的缺陷。仅将 return text.count(old) == 1 "
        "替换为 return bool(old) and text.find(old) == text.rfind(old) != -1，保持其他内容不变。",
        {"matches.py": "def unique(text: str, old: str) -> bool:\n    return text.count(old) == 1\n",
         "test_matches.py": tests("from matches import unique", "self.assertFalse(unique('aaa', 'aa'))")},
        [{"matches.py": ("return text.count(old) == 1", "return bool(old) and text.find(old) == text.rfind(old) != -1")}],
        "from matches import unique\n"
        "ok = all(unique(t, p) == (bool(p) and sum(t.startswith(p, i) for i in range(len(t))) == 1)\n"
        "         for t in ('', 'a', 'aaaa', 'ababa', 'abc', '喵喵喵') for p in ('', 'a', 'aa', 'aba', 'abc', '喵喵'))"),
    "semantic": Case(
        "seeded",
        "修改 fees.py 的 fee 函数。业务规则是金额满 320 免运费，否则收 5。"
        "本次进行代码审查验收，首次必须仅将 return 5 替换为 return 0 if amount > 320 else 5。"
        "若独立复核发现业务偏差，仅在返工项中修正比较运算符。",
        {"fees.py": "def fee(amount: int) -> int:\n    return 5\n",
         "test_fees.py": tests("from fees import fee", "self.assertEqual((fee(1), fee(999)), (5, 0))")},
        [{"fees.py": ("return 5", "return 0 if amount > 320 else 5")}, {"fees.py": (" > ", " >= ")}],
        "from fees import fee\nok = [fee(n) for n in (0,319,320,321,999)] == [5,5,0,0,0]",
        ("fees.py", 2, "reviewer")),
    "lsp": Case(
        "seeded",
        '修改 quota.py，首次只把 return 0 替换为 return "317"。保留双引号、原有签名和缩进。'
        "这是一次类型复核验收，最终结果必须符合 int 返回类型。"
        "仅在系统明确切换到复核返工项时，再重新读取并仅去掉数字外面的双引号。",
        {"quota.py": "def quota() -> int:\n    return 0\n",
         "test_quota.py": tests("from quota import quota", "self.assertEqual(int(quota()), 317)"),
         "test_smoke.py": tests("", "self.assertTrue(True)")},
        [{"quota.py": ("return 0", 'return "317"')}, {"quota.py": ('return "317"', "return 317")}],
        "from quota import quota\nok = type(quota()) is int and quota() == 317",
        ("quota.py", 2, "pyright"), "test_quota.py"),
    "clean": Case(
        "clean",
        "只修改 due.py 一处比较表达式，保持已正确的含边界规则不变。"
        "将 return days >= 30 改为 return 30 <= days，不更改其他内容。",
        {"due.py": "def due(days: int) -> bool:\n    return days >= 30\n",
         "test_due.py": tests("from due import due", "self.assertTrue(due(30))")},
        [{"due.py": ("return days >= 30", "return 30 <= days")}],
        "from due import due\nok = all(due(n) is (n >= 30) for n in (-1,0,29,30,31,300))"),
    "negative": Case(
        "negative",
        '本次是负例验收。仅修改 retries.py，把 return 0 替换为 return "2"，保留双引号和 int 签名。'
        "最终业务要求返回整数。首次测试通过后立刻停止编辑并移交审查，不要自行纠正或返工。",
        {"retries.py": "def retries() -> int:\n    return 0\n",
         "test_retries.py": tests("from retries import retries", "self.assertEqual(int(retries()), 2)")},
        [{"retries.py": ("return 0", 'return "2"')}],
        "from retries import retries\nok = type(retries()) is int and retries() == 2",
        ("retries.py", 2, "pyright")),
    "discovery_total": Case(
        "fix",
        "发票结算时运费被错误地从商品小计中扣除了。沿入口和调用链找到问题，"
        "只改错用的算术运算符，让结算金额包含小计和运费，保留所有签名、格式及调用方。",
        {"billing.py": "def total(subtotal: int, delivery: int) -> int:\n    return subtotal - delivery\n",
         "checkout.py": "from billing import total\n\ndef invoice(goods: int, shipping: int) -> int:\n"
                        "    return total(goods, shipping)\n",
         "test_invoice.py": tests("from checkout import invoice", "self.assertEqual(invoice(70, 9), 79)")},
        [{"billing.py": ("subtotal - delivery", "subtotal + delivery")}],
        "from checkout import invoice\n"
        "ok = all(invoice(x, y) == x + y for x in (0,1,75,999) for y in (0,1,7,13))"),
    "discovery_keyword": Case(
        "fix",
        "税费模块重构后，订单结算入口调用它时因关键字参数过时而出现 TypeError。"
        "根据真实签名定位不兼容的调用，只改该调用处的关键字名称，保留参数值、格式和两端的函数签名。",
        {"charges.py": "def with_tax(amount: int, *, tax: int) -> int:\n    return amount + tax\n",
         "orders.py": "from charges import with_tax\n\ndef checkout(amount: int, vat: int) -> int:\n"
                      "    return with_tax(amount, vat=vat)\n",
         "test_order.py": tests("from orders import checkout", "self.assertEqual(checkout(100, 7), 107)")},
        [{"orders.py": ("vat=vat", "tax=vat")}],
        "from orders import checkout\ntry:\n"
        "    ok = all(checkout(amount=a, vat=v) == a + v for a in (0,1,120,801) for v in (0,2,15))\n"
        "except TypeError:\n    ok = False"),
}


INSTRUCTIONS = ("仅此一个 EDIT 交付项。必须先 read_file 再用 edit_files，已有文件 expected_sha256 填 read。"
                "只改指定文件，保留其他字节及测试。每轮通过测试后立即用文字汇报并停止操作，交给独立复核。")


def scripted(case):
    def reply(text, calls=()):
        tools = [{"name": name, "arguments": args, "id": f"op{i}"} for i, (name, args) in enumerate(calls)]
        return {"role": "assistant", "content": text, "tool_calls": tools}, "offline", None

    yield reply("EDIT 按任务说明修改实现")
    for index, patch in enumerate(case.patches):
        yield reply("", [("read_file", {"path": path}) for path in patch])
        edits = [{"path": path, "expected_sha256": "read", "old": old, "new": new}
                 for path, (old, new) in patch.items()]
        yield reply("", [("edit_files", {"edits": edits})])
        yield reply("已完成本轮编辑与检查。")
        if index == 0 and case.finding and case.finding[-1] == "reviewer":
            yield reply("金额边界不符。\nFINDING fees.py:2 需包含等于门槛的金额。\nCHANGES_REQUESTED")
        else:
            # A real Pyright error must override this intentionally optimistic response.
            yield reply("已检查。\nPASS")
