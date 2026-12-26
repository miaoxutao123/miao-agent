"""Inspect already ranked repairs. This view never launches a worker or writes a file."""
import asyncio

from rich.text import Text
from textual import work
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from .tui_views import Details, Picker, GRAY, GOLD, MINT, RED, diff_text, plain


_REASONS = {"verified": "已有合格补丁", "limit": "候选数量已达上限", "call_budget": "调用额度不足",
            "token_budget": "Token 额度不足", "unmetered": "用量未计量", "retry": "尚缺合格补丁",
            "incomplete": "证据不完整"}


def budget(result):
    text = Text()
    decision = result.get("decision")
    if not decision:
        return text

    def usage(label, calls, tokens):
        quantity = "—" if calls is None else f"{calls:,}"
        units = "—" if tokens is None else f"{tokens:,}"
        text.append(f"{label} {quantity} 次调用 · {units} Token   ", GRAY)

    label = "建议再试一份" if decision["action"] == "append" else "建议停止"
    reason = decision["reason"]
    text.append(plain(label + " · " + _REASONS.get(reason, reason) + "\n"), GOLD)
    if totals := result.get("totals"):
        usage("已用", totals["calls"], totals["tokens"])
    if decision.get("remaining_calls") is not None or decision.get("remaining_tokens") is not None:
        usage("剩余", decision["remaining_calls"], decision["remaining_tokens"])
    text.append("\n")
    return text


class Ranking(Details):
    BINDINGS = [("p", "pair", "并排审查")]

    def __init__(self, body, rows):
        super().__init__("方案对比 · 尚未回写", body)
        self.rows = rows

    def compose(self):
        with Vertical(classes="popup"):
            yield Static(self.heading, classes="heading")
            with VerticalScroll(id="details-pane"):
                yield Static(self.content, id="details", markup=False)
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="back", compact=True)
                yield Button("P 并排审查", id="pair", compact=True, classes="accent")

    def select(self, key):
        if key == "pair":
            self.action_pair()
        else:
            super().select(key)

    def action_pair(self):
        self.app.push_screen(PatchPair(self.rows))


def same_patch(left, right):
    def representative(row):
        return row.get("semantic_of") or row.get("duplicate_of") or row["id"]

    if left.get("patch_sha256") and left["patch_sha256"] == right.get("patch_sha256"):
        return "两份补丁字节相同"
    if representative(left) == representative(right):
        return "完整语法树一致，仍需结合测试判断行为"
    return "未确认等价"


class PatchPair(ModalScreen):
    BINDINGS = [("escape", "back", "返回"), ("l", "left", "左侧"), ("r", "right", "右侧")]
    DEFAULT_CSS = """
    PatchPair #patch-columns {height:1fr;}
    PatchPair .patch-side {width:1fr; margin-right:1; background:#12221f; padding:0 1;}
    PatchPair .patch-side Static {height:auto;}
    PatchPair #pair-status {height:auto; color:#e6c68a; margin-bottom:1;}
    """

    def __init__(self, rows):
        super().__init__()
        self.rows = rows
        self.pair = [0, next((n for n, r in enumerate(rows[1:], 1)
                              if not r.get("duplicate_of") and not r.get("semantic_of")), 1)]

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("并排审查补丁   /   相对原始基线 · Tab 切换滚动区域", classes="heading")
            yield Static("", id="pair-status", markup=False)
            with Horizontal(id="patch-columns"):
                for i in range(2):
                    with VerticalScroll(classes="patch-side", id=f"side-{i}"):
                        yield Static("", markup=False, id=f"diff-{i}")
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="back", compact=True)
                if len(self.rows) > 2:
                    yield Button("L 左侧候选", id="left", compact=True)
                    yield Button("R 右侧候选", id="right", compact=True)

    def on_mount(self):
        self.query_one("#side-0").focus()
        self.load_pair()

    @work(exclusive=True, group="pair")
    async def load_pair(self):
        pair = [self.rows[i] for i in self.pair]
        self.query_one("#pair-status").update("正在读取两份隔离差异…")
        for i in range(2):
            self.query_one(f"#diff-{i}").update("")
        data = await asyncio.gather(*(self.app.request("runs/" + r["id"] + "/isolation", quiet=True) for r in pair))
        self.query_one("#pair-status").update(same_patch(*pair) + " · 当前差异只读预览")
        for i, (row, tree) in enumerate(zip(pair, data)):
            lines = row["changed_lines"] if row["changed_lines"] is not None else "—"
            text = Text(plain(f"#{row['rank']}   {row['model']}\n{row['id'][:10]}   {lines} 行改动\n\n"), MINT)
            test = {"pass": "通过", "fail": "失败"}.get(row.get("test"), "未知")
            review = {"pass": "通过", "changes_requested": "需修改"}.get(row.get("review"), "未知")
            text.append(f"测试 {test} · 复核 {review}\n", GRAY)
            if usage := row.get("usage"):
                tokens = usage["total_tokens"]
                amount = "—" if tokens is None else f"{tokens:,}"
                cost = usage["cost_micros"]
                price = "未计价" if cost is None else f"费用 {cost/1e6:,.6f}"
                text.append(f"{usage['model_calls']} 次调用 · {amount} Token · {price}\n"
                            f"有用量回执 {usage['metered_calls']} 次 · 有费用回执 {usage['priced_calls']} 次\n", GRAY)
            if tree is None:
                text.append("无法读取隔离工作树，请重新核对。", RED)
            else:
                if tree.get("published") or any(not f["eligible"] for f in tree.get("files", [])):
                    text.append("副本或源文件状态已变，请重新核对。\n", GOLD)
                if tree.get("truncated"):
                    text.append("差异预览已截断。\n", GOLD)
                if tree["diff"]:
                    text.append_text(diff_text(tree["diff"].splitlines()))
                else:
                    text.append("没有可展示的差异。")
            self.query_one(f"#diff-{i}").update(text)
            self.query_one(f"#side-{i}").scroll_home(animate=False)

    def choose(self, side):
        if len(self.rows) < 3:
            return
        items = [(f"#{row['rank']}   {row['model']}   {row['id'][:10]}", i)
                 for i, row in enumerate(self.rows) if i != self.pair[1 - side]]

        def update(index):
            if index is not None:
                self.pair[side] = index
                self.load_pair()

        self.app.push_screen(Picker(("左" if side == 0 else "右") + "侧候选", items), update)

    def action_back(self):
        self.dismiss()

    def action_left(self):
        self.choose(0)

    def action_right(self):
        self.choose(1)

    def on_button_pressed(self, event):
        event.stop()
        getattr(self, "action_" + event.button.id)()
