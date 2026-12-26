"""On-demand project study. Browsing tasks and evidence never dispatches work."""
from rich.text import Text
from textual import work
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, OptionList, Static

from .tui_views import Details, GOLD, GRAY, MINT, RED, plain


FILTERS = {"": "全部", "ready": "待执行", "failed": "失败", "blocked": "受阻", "completed": "已完成"}
CODING = {"": "全部", "failed": "失败", "retry": "有重试", "pending": "待处理", "passed": "通过"}
DELIVERY = {"running": "进行中", "failed": "失败", "merged": "已合并"}


def progress(d):
    return (f"递归编码 · 第 {d['revision']} 版 · {DELIVERY[d['state']]} · 通过 {d['passed']}/{d['total']}\n"
            f"尝试 {d['attempts']} 次 · 修复 {d['repairs']} 次 · 检查 {d['checks']} 项 · 行为差异 {d['differences']} 项")


def merge_info(d):
    return plain(f"目标   {d['target']}\n合并提交   {d['commit'] or '尚无提交'}")


def evidence(data):
    s, m, result = data["summary"], data["memory"], data["semantic"]
    text = Text(plain(f"项目快照   {data['snapshot']}\n"), MINT)
    text.append(f"{s['files']:,} 文件  {s['lines']:,} 行  {s['tasks']} 任务  "
                f"{s['leaves']} 叶节点  深度 {s['depth']}  依赖环 {s['cycles']}\n")
    text.append(f"已完成 {s['completed']}  待执行 {s['ready']}  失败 {s['failed']}\n\n")
    if d := data.get("delivery"):
        text.append(progress(d) + "\n", RED if d["differences"] else MINT)
        text.append(merge_info(d) + "\n\n")
    text.append("分层记忆\n", MINT)
    text.append(f"项目 {m['project']}  模块 {m['module']}  文件 {m['file']}  决策 {m['decision']}\n\n")
    text.append("最近语义验证\n", MINT)
    if result is None:
        return text.append("暂无验证快照", GRAY)
    text.append(plain(f"{result['suite']}  通过 {result['passed']}/{result['total']}  "
                      f"失败 {result['failed']}  属性 {result['properties']}"), RED if result["failed"] else GRAY)
    if result["smallest"]:
        text.append("\n最小失败样例\n", GOLD).append(plain(result["smallest"]))
    return text


def task_text(item, tasks):
    if "attempts" in item:
        attempts = item["attempts"]
        state = "重试后通过" if attempts > 1 and item["status"] == "passed" else CODING[item["status"]]
        text = Text(plain(f"{item['id']} · {state}   尝试 {attempts} 次  检查 {item['checks']} 项\n"), MINT)
        text.append(plain("文件   " + item["path"] + "\n"))
        text.append(plain("执行模型   " + item["model"] + "\n"), GOLD)
    else:
        text = Text(plain(f"{item['id']} · {FILTERS[item['status']]}   {item['lines']:,} 行  {item['leaves']} 叶节点\n"), MINT)
        text.append(plain("首个文件   " + item["path"] + "\n"))
        text.append(plain("建议模型   " + item["model"] + " · " + item["reason"] + "\n"), GOLD)
    downstream = [other["id"] for other in tasks if item["id"] in other["depends_on"]]
    text.append(plain("前置任务   " + ("、".join(item["depends_on"]) or "无") + "\n"), GRAY)
    text.append(plain("直接下游   " + ("、".join(downstream) or "无")), GRAY)
    if item.get("diagnostic"):
        failed = item["status"] == "failed"
        text.append("\n失败诊断\n" if failed else "\n诊断记录\n", RED if failed else GOLD)
        text.append(plain(item["diagnostic"]))
    return text


class ProjectStudy(ModalScreen):
    BINDINGS = [("escape", "back", "返回"), ("f5", "reload", "刷新"),
                ("alt+d", "toggle_delivery", "递归编码"),
                ("alt+f", "cycle", "切换状态"), ("alt+v", "evidence", "验证与记忆")]
    DEFAULT_CSS = """
    ProjectStudy #study-info {height:2; color:#bde7d4;}
    ProjectStudy #study-state {height:1; text-wrap:nowrap; text-overflow:ellipsis; color:#e6c68a;}
    ProjectStudy #study-body {height:1fr;}
    ProjectStudy #study-list {width:40%; margin-right:1;}
    ProjectStudy #study-detail {width:1fr; margin-bottom:0;}
    ProjectStudy #study-body.narrow {layout:vertical;}
    ProjectStudy #study-body.narrow #study-list {width:100%; height:2fr;}
    ProjectStudy #study-body.narrow #study-detail {height:3fr;}
    ProjectStudy .buttons Button {padding:0; min-width:7;}
    """

    def __init__(self):
        super().__init__()
        self.data = None
        self._study_pending = False
        self.current = None
        self.mode = ""
        self.coding = False
        self.rows = []

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("项目分析  /  原工作区 · 只读   ↑↓ 选择   Enter 详情   Tab 切换", classes="heading")
            yield Static("", id="study-state", markup=False)
            yield Static("", id="study-info", markup=False)
            yield Input(placeholder="搜索路径、编号或模型", id="study-search")
            with Horizontal(id="study-body"):
                yield OptionList(id="study-list", markup=False)
                with VerticalScroll(id="study-detail"):
                    yield Static("", id="study-view", markup=False)
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="back", compact=True)
                yield Button("F5 刷新", id="reload", compact=True)
                yield Button("Alt+D 编码", id="toggle_delivery", compact=True, disabled=True)
                yield Button("Alt+F 全部", id="cycle", compact=True)
                yield Button("Alt+V 验证与记忆", id="evidence", compact=True)

    def on_mount(self):
        self.query_one("#study-body").set_class(self.app.size.width < 110, "narrow")
        self.query_one("#study-list").focus()
        self.action_reload()

    def on_resize(self, event):
        if self.is_mounted:
            self.query_one("#study-body").set_class(event.size.width < 110, "narrow")

    @work(group="study")
    async def action_reload(self):
        if self._study_pending:
            return
        self._study_pending = True
        state = self.query_one("#study-state")
        state.update("正在复查项目…")
        data = await self.app.request("project/study")
        self._study_pending = False
        if data is None:
            state.update("复查失败 · " + ("仍显示上次快照 · " if self.data else "") + "F5 重试")
            return
        self.data = data
        s = data["summary"]
        result = data["semantic"]
        note = f"验证 {result['passed']}/{result['total']}" if result else "暂无验证快照"
        state.update(plain(f"快照 {data['snapshot'][:12]}   {s['files']:,} 文件 · {s['lines']:,} 行   {note}"))
        self.query_one("#toggle_delivery").disabled = not data.get("delivery")
        if self.coding and not data.get("delivery"):
            self.switch(False)
        else:
            self.draw()

    @property
    def filters(self):
        return CODING if self.coding else FILTERS

    @property
    def tasks(self):
        return (self.data["delivery"] if self.coding else self.data)["tasks"]

    def switch(self, coding):
        self.coding = coding
        self.current = None
        self.mode = ""
        self.query_one("#study-search").value = ""
        self.query_one("#cycle", Button).label = "Alt+F 全部"
        self.query_one("#toggle_delivery", Button).label = "Alt+D 拆解" if coding else "Alt+D 编码"
        self.draw()
        self.query_one("#study-list").focus()

    def action_toggle_delivery(self):
        if self.data and self.data.get("delivery"):
            self.switch(not self.coding)

    def draw(self):
        if self.data is None:
            return
        s = self.data["summary"]
        self.query_one("#study-info").update(progress(self.data["delivery"]) if self.coding else
            f"{s['tasks']} 任务 · {s['leaves']} 叶节点 · 深度 {s['depth']} · 依赖环 {s['cycles']}\n"
            f"已完成 {s['completed']}   待执行 {s['ready']}   失败 {s['failed']}")
        q = self.query_one("#study-search").value.strip().casefold()
        self.rows = [r for r in self.tasks
                     if (r["attempts"] > 1 if self.mode == "retry" else not self.mode or self.mode == r["status"])
                     and q in " ".join([r["id"], r["path"], r["model"]]).casefold()]
        if self.coding and self.current is None:
            self.current = (next((r["id"] for r in self.rows if r["status"] == "failed"), None)
                            or next((r["id"] for r in self.rows if r["attempts"] > 1), None))
        options = self.query_one("#study-list")
        options.clear_options().add_options([
            Text(plain(f"{r['id']}  {self.filters[r['status']]}  {r['path']}"), no_wrap=True, overflow="ellipsis")
            for r in self.rows])
        options.highlighted = next((i for i, row in enumerate(self.rows) if row["id"] == self.current),
                                   0 if self.rows else None)
        self.show_selection()

    def show_selection(self):
        idx = self.query_one("#study-list").highlighted
        item = self.rows[idx] if idx is not None and idx < len(self.rows) else None
        self.current = item["id"] if item else None
        text = task_text(item, self.tasks) if item else Text("没有匹配的任务。", GRAY)
        if self.coding:
            text.append("\n\n" + merge_info(self.data["delivery"]), GRAY)
        self.query_one("#study-view").update(text)
        self.query_one("#study-detail").scroll_home(animate=False)

    def on_input_changed(self):
        self.draw()

    def on_input_submitted(self):
        self.query_one("#study-list").focus()

    def on_option_list_option_highlighted(self):
        self.show_selection()

    def on_option_list_option_selected(self, event):
        event.stop()
        item = self.rows[event.option_index]
        text = task_text(item, self.tasks)
        if self.coding:
            text.append("\n\n" + merge_info(self.data["delivery"]), GRAY)
        self.app.push_screen(Details("任务详情 · 原工作区", text))

    def action_cycle(self):
        keys = list(self.filters)
        self.mode = keys[(keys.index(self.mode) + 1) % len(keys)]
        self.query_one("#cycle", Button).label = "Alt+F " + self.filters[self.mode]
        self.draw()

    def action_evidence(self):
        if self.data:
            self.app.push_screen(Details("验证与记忆", evidence(self.data)))

    def action_back(self):
        self.dismiss()

    def on_button_pressed(self, event):
        event.stop()
        getattr(self, "action_" + event.button.id)()
