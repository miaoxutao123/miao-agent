"""Project, symbol and isolated-run panels for Miao."""
import re
from urllib.parse import urlencode

from rich.text import Text
from textual import work
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Static

from .tui_views import GOLD, GRAY, MINT, RED, diff_text, plain, status


def project_path(action, rid="", **params):
    if rid:
        params["run_id"] = rid
    return "project/" + action + ("?" + urlencode(params) if params else "")


def stats_text(stats):
    return (f"{stats['files']} 文件   {stats['symbols']} 符号   "
            f"增改 {stats['changed']}   移除 {stats['removed']}   跳过 {stats['skipped']}")


def symbols_text(data):
    result = Text(stats_text(data["stats"]) + "\n", GRAY)
    if data["ambiguous"]:
        result.append("存在同名定义。输入 路径#限定名称 缩小范围。\n", GOLD)
    if data["truncated"]:
        result.append("仅显示部分匹配项\n", GOLD)
    if not data["definitions"]:
        result.append("没有匹配的定义\n", GOLD)
    for field, title in (("definitions", "定义"), ("references", "引用"),
                         ("callers", "调用者"), ("callees", "下游调用")):
        if data[field]:
            result.append("\n" + title + "\n", "bold " + MINT)
        for row in data[field]:
            name = row.get("qualified") or row.get("caller") or row["kind"]
            result.append(plain(f"{row['path']}:{row['line']}  ·  {name}\n"), MINT)
            result.append(plain(row["snippet"]) + "\n")
        if field == "definitions" and data.get("impact"):
            result.append("\n上游影响  ·  最多三层\n", "bold " + MINT)
            for item in data["impact"]:
                names = " ← ".join(s["qualified"] for s in item["chain"])
                label = "测试  " if item["is_test"] else ""
                result.append(plain(f"{label}{names}  ·  {item['path']}:{item['call_line']}\n"),
                              GOLD if label else GRAY)
    for field, title in (("imports", "依赖"), ("imported_by", "被依赖")):
        if data[field]:
            result.append("\n" + title + "\n", "bold " + MINT)
            result.append(plain("\n".join(data[field])) + "\n")
    return result


def lsp_text(info):
    label = "语言服务" if info["available"] else "静态索引候选  ·  " + plain(info["reason"])
    text = Text(plain(f"{info['server']}  /  {label}\n"), MINT if info["available"] else GOLD)
    if info["hover"]:
        text.append("\n类型与说明\n", "bold " + MINT)
        text.append(plain(info["hover"]).strip() + "\n")
    for key, title in (("definitions", "定义"), ("references", "引用"), ("diagnostics", "文件诊断")):
        text.append("\n" + title + "\n", "bold " + MINT)
        if not info[key]:
            if key == "diagnostics":
                text.append("未报告问题\n" if info["diagnostics_ready"] else "尚未取得诊断\n", GRAY)
            else:
                text.append("未找到\n", GRAY)
        for row in info[key]:
            text.append(plain(f"{row['path']}:{row['line']}:{row['column']}  "), GRAY)
            if key == "diagnostics":
                color = RED if row["severity"] == "error" else GOLD
                text.append(plain(f"{row['severity']}  {row.get('code') or ''}  {row['message']}\n"), color)
            else:
                text.append(plain(row["snippet"]) + "\n")
    if info["truncated"]:
        text.append("\n仅显示部分结果\n", GOLD)
    return text


def recovery_text(data):
    states = {"before": "与修改前一致", "after": "与修改后一致", "mixed": "部分文件已变更",
              "diverged": "存在其他修改", "unavailable": "无法核对"}
    text = Text("只读核对  ·  " + states[data["state"]] + "\n", "bold " + GOLD)
    text.append("以原始编辑方向比较文件。请人工检查，系统不会据此重放操作或补写回执。\n\n")
    text.append(plain(f"操作  {data['name']}  {data['operation_id']}\n变更  {data['change_id']}\n"), GRAY)
    markers = [name for name, key in (("已应用", "applied"), ("已回滚", "rolled_back")) if data[key]]
    text.append("磁盘标记  " + ("、".join(markers) or "无") + "\n")
    if data.get("reason"):
        text.append("原因  " + plain(data["reason"]) + "\n", RED)
    for row in data["files"]:
        text.append("\n" + plain(row["path"]) + "  ·  " + states[row["state"]] + "\n", MINT)
        for label, key in (("修改前", "before_sha256"), ("修改后", "sha256"), ("当前值", "actual_sha256")):
            text.append(f"  {label}  {plain(row[key] or '—')}\n", GRAY)
    return text


class SourceFile(ModalScreen):
    BINDINGS = [("escape", "back", "返回"), ("alt+left", "page('prev')", "向前"),
                ("alt+right", "page('next')", "向后"), ("alt+home", "page('start')", "开头"),
                ("alt+end", "page('end')", "末尾")]
    DEFAULT_CSS = """
    SourceFile #source-viewport {overflow-x:auto;}
    SourceFile #file-content {width:auto; text-wrap:nowrap;}
    """

    def __init__(self, rid, path):
        super().__init__()
        self.rid, self.path = rid, path
        self.line, self.column = 1, 1

    def compose(self):
        with Vertical(classes="popup"):
            yield Static(plain(self.path), classes="heading", markup=False)
            yield Input(placeholder="行:列 · Enter 定位 · Alt + ←/→ 翻段 · Alt + Home/End 首尾", id="go-line")
            yield Static("", id="source-range", markup=False)
            with VerticalScroll(id="source-viewport"):
                yield Static(id="file-content", markup=False)
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="back", compact=True)
                yield Button("向前", id="prev-page", compact=True, disabled=True)
                yield Button("向后", id="next-page", compact=True, disabled=True)
                yield Button("语义定位", id="semantic", compact=True)

    def on_mount(self):
        self.load_page(1, 1)

    def action_back(self):
        self.dismiss()

    @work(exclusive=True)
    async def load_page(self, line, column):
        result = await self.app.request(project_path("file", self.rid, path=self.path, line=line))
        if not result:
            return
        self.line, self.column = line, column
        start = result["start_line"]
        self.previous = max(1, start - 80)
        self.next = start + len(result["lines"])
        self.query_one("#prev-page").disabled = start <= 1
        self.total = result["total_lines"]
        self.query_one("#next-page").disabled = self.next > self.total
        self.query_one("#source-range").update(Text(f"第 {start}–{self.next - 1} 行 / 共 {self.total} 行", GRAY))
        content = Text()
        for i, value in enumerate(result["lines"], start):
            content.append(f"{i:5}  ", GOLD if i == line else GRAY)
            content.append(plain(value) + "\n", "bold " + MINT if i == line else "")
        self.query_one("#file-content").update(content)
        self.query_one("#semantic").label = f"语义定位 {line}:{column}"
        self.query_one("#go-line").value = ""
        self.call_after_refresh(self.query_one("#source-viewport").scroll_to, y=max(0, line - start - 3), animate=False)

    def on_input_submitted(self, event):
        pos = re.fullmatch(r"([1-9][0-9]*)(?::([1-9][0-9]*))?", event.value.strip())
        if not pos:
            self.notify("请输入行号或行:列")
            return
        self.load_page(int(pos[1]), int(pos[2] or 1))

    def action_page(self, key):
        if not getattr(self, "total", 0):
            return
        if key in ("prev", "next") and self.query_one(f"#{key}-page").disabled:
            return
        self.load_page({"prev": self.previous, "next": self.next, "start": 1, "end": self.total}[key], 1)

    def on_button_pressed(self, event):
        event.stop()
        key = event.button.id
        if key == "back":
            self.dismiss()
        elif key == "semantic":
            self.app.push_screen(Symbols(self.rid, True, f"{self.path}:{self.line}:{self.column}"))
        else:
            self.load_page(self.previous if key == "prev-page" else self.next, 1)


class Symbols(ModalScreen):
    BINDINGS = [("escape", "back", "返回")]

    def __init__(self, rid, lsp=False, initial=""):
        super().__init__()
        self.rid = rid
        self.lsp = lsp
        self.initial = initial

    async def on_mount(self):
        if self.initial:
            query = self.query_one("#symbol-query", Input)
            query.value = self.initial
            await query.action_submit()

    def compose(self):
        where = f"隔离副本 {self.rid[:10]}" if self.rid else "主工作区"
        title = "语言服务 LSP" if self.lsp else "项目符号"
        hint = "相对路径:行:列，如 src/cart.py:8:5，行列从 1 开始" if self.lsp else "输入 price 或 src/cart.py#Cart.price，按 Enter 查询"
        with Vertical(classes="popup"):
            yield Static(title + "  /  " + where, classes="heading")
            yield Input(placeholder=hint, id="symbol-query")
            with VerticalScroll(id="symbol-results"):
                yield Static("区分大小写。Tab 阅读结果，Shift+Tab 返回查询。", id="symbols", markup=False)
            yield Button("Esc 返回", compact=True)

    def action_back(self):
        self.dismiss()

    def on_button_pressed(self, event):
        event.stop()
        self.dismiss()

    @work(exclusive=True)
    async def on_input_submitted(self, event):
        panel = self.query_one("#symbols", Static)
        if self.lsp:
            pos = re.fullmatch(r"(.+):([1-9][0-9]*):([1-9][0-9]*)", event.value.strip())
            if not pos:
                panel.update("请输入相对路径:行:列，例如 src/cart.py:8:5。")
                return
            path = project_path("lsp", self.rid, path=pos[1], line=pos[2], column=pos[3])
        else:
            file, _, query = event.value.strip().rpartition("#")
            path = project_path("symbols", self.rid, q=query.strip(), path=file.strip())
        panel.update("正在查询…")
        data = await self.app.request(path)
        if data is not None:
            panel.update(lsp_text(data) if self.lsp else symbols_text(data))
            self.query_one("#symbol-results", VerticalScroll).scroll_home(animate=False)
        else:
            panel.update("查询失败，请核对路径、位置和连接。")


def isolation_text(info):
    text = Text("隔离副本   " + plain(info["workspace"]) + "\n", MINT)
    text.append("主工作区   " + plain(info["source"]) + "\n")
    text.append(plain(f"基线 {info['head'] or '无初始提交'}  ·  {info['file_count']} 文件\n"), GRAY)
    if info.get("published"):
        text.append("已回写主工作区\n", MINT)
    reasons = {"unrecorded": "未登记", "source_changed": "原文件已变动", "version_changed": "副本版本已变化",
               "empty_original": "原文件为空", "binary": "二进制文件"}
    for f in info["files"]:
        label = "可回写" if f["eligible"] else reasons.get(f["reason"], f["reason"])
        text.append(plain(f"{label}   {f['path']}\n"), MINT if f["eligible"] else GOLD)
    if info["skipped"]:
        text.append(f"跳过 {len(info['skipped'])} 项\n", GRAY)
    if info["truncated"]:
        text.append("差异输出已截断\n", GOLD)
    text.append(diff_text(info["diff"].splitlines()))
    return text


def progress_text(view):
    text = Text()
    if link := view.get("parallel"):
        member = "子任务 " + link["task"] if link["task"] else "整合运行"
        text.append(plain(f"并行组 {link['id'][:10]}  ·  {member}  ·  Ctrl+G 查看任务组\n"), MINT)
    if view.get("depends_on"):
        text.append("前序任务  " + plain(view["depends_on"]) + "\n", MINT)
        if handoff := view.get("handoff"):
            text.append(plain(handoff["summary"]) + "\n", GRAY)
    if view.get("isolation"):
        label = "已丢弃" if view.get("discarded") else "已回写" if view.get("published") else "独立工作树"
        text.append(f"隔离编码  ·  {label}  ·  Ctrl+P 查看差异\n", GOLD)
    if view.get("pause_after_step"):
        text.append("本阶段通过后暂停  ·  Ctrl+P 可撤销\n", GOLD)
    for step in view.get("plan") or []:
        summary = "   " + step["summary"][:100] if step.get("summary") and not view.get("answer") else ""
        text.append(plain(f"  {status(step['state'])}   {step['title']}{summary}\n"), GRAY)
    reviews = view.get("reviews") or ([view["review"]] if view.get("review") else [])
    for review in reviews:
        ok = review["verdict"] == "pass"
        if review.get("round"):
            text.append(f"第 {review['round']} 轮  ", GRAY)
        summary = "交叉复核" if review.get("votes") else plain(review["summary"])
        text.append(("审查通过  " if ok else "需要修改  ") + summary + "\n", MINT if ok else RED)
        for vote in review.get("votes", []):
            passed = vote["verdict"] == "pass"
            decision = "通过" if passed else "需修改"
            text.append(plain(f"  {vote['model']} · {decision}   {vote['summary']}\n"), MINT if passed else GOLD)
        for row in review.get("findings", []):
            text.append(plain(f"  {row['path']}:{row['line']}  {row['severity']}  {row['message']}\n"), GOLD)
        if review.get("unverified"):
            text.append("  未核实诊断  " + plain("、".join(review["unverified"])) + "\n", GOLD)
        if review.get("checked"):
            text.append("  已比对诊断  " + plain("、".join(review["checked"])) + "\n", GRAY)
    if text:
        text.append("\n")
    return text
