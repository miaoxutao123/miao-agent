"""Read-only snapshots for exploring dependency chains and recent receipts."""
from rich.text import Text
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, OptionList, Static

from .tui_monitor import stamp
from .tui_views import GOLD, GRAY, MINT, RED, plain, status


def trace(tasks, task):
    parents = {t["id"]: t["depends_on"] for t in tasks}
    children = {tid: [name for name, deps in parents.items() if tid in deps] for tid in parents}

    def chain(edges):
        seen = []
        pending = list(edges[task["id"]])
        while pending:
            node = pending.pop(0)
            if node not in seen:
                seen.append(node)
                pending.extend(edges[node])
        return "、".join(seen) or "无"

    body = Text(plain(f"{task['id']}   {status(task['state'])}   {task.get('model') or '自动路由'}\n"), MINT)
    body.append(plain(task["text"] + "\n\n"))
    body.append(plain("直接依赖   " + ("、".join(task["depends_on"]) or "独立启动") + "\n"), GRAY)
    body.append(plain("全部上游   " + chain(parents) + "\n"), MINT)
    body.append(plain("影响下游   " + chain(children) + "\n\n"), GOLD)
    if task.get("decomposed_from"):
        body.append(plain("拆自   " + task["decomposed_from"] + "\n"))
    if task.get("files"):
        body.append(plain("改动文件   " + "、".join(task["files"]) + "\n"))
    if task.get("error"):
        body.append(plain(task["error"] + "\n"), RED)
    return body


KINDS = {"isolated_change": "隔离修改", "test_result": "测试结果", "review": "独立复核",
         "autonomy": "调整任务图", "watch_approval": "自动批准", "watch_revoked": "撤回授权"}


def moment(event, index, total):
    result = event.get("result")
    failed = result == "changes_requested" or (event["kind"] == "test_result" and result)
    kind = KINDS.get(event["kind"], event["kind"])
    text = Text(plain(f"{stamp(event['at'])}   #{event['seq']}   {index + 1}/{total}\n"), GRAY)
    text.append(plain(f"\n{event['task']}   ·   {kind}\n"), RED if failed else MINT)
    if event["kind"] == "test_result" and result is not None:
        text.append(plain(f"退出码 {result}\n"))
    if event["kind"] == "review":
        text.append({"pass": "通过", "changes_requested": "需修改"}.get(result, "未确认") + "\n")
    return text


class Trail(ModalScreen):
    BINDINGS = [("escape", "back", "返回")]
    DEFAULT_CSS = """
    Trail #trail-body {height:1fr;}
    Trail #trail-rows {width:40%; margin-right:1;}
    Trail #trail-content {height:auto;}
    Trail #trail-pane {width:1fr;}
    """

    def __init__(self, group, replay):
        super().__init__()
        self.group, self.replay = group, replay
        self.rows = list(reversed(group["watch"]["receipts"])) if replay else group["tasks"]

    def compose(self):
        name = "回执回放 · 最近 32 条内，快照已固定" if self.replay else "依赖追踪 · 版本 " + str(self.group["revision"])
        with Vertical(classes="popup"):
            yield Static(name + "   /   ↑↓ 选择 · Enter 打开运行", classes="heading")
            if self.replay:
                labels = [stamp(r["at"])[-8:] + "  " + r["task"] + "   " + KINDS.get(r["kind"], r["kind"])
                          for r in self.rows]
            else:
                labels = [r["id"] + "   " + status(r["state"]) for r in self.rows]
            with Horizontal(id="trail-body"):
                yield OptionList(*(Text(plain(label)) for label in labels), id="trail-rows")
                with VerticalScroll(id="trail-pane"):
                    yield Static("", markup=False, id="trail-content")
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="trail-back", compact=True)
                yield Button("进入原运行", id="trail-open", compact=True)

    def on_mount(self):
        options = self.query_one("#trail-rows")
        options.highlighted = len(self.rows) - 1 if self.replay else 0
        options.focus()
        self.display_row()

    def display_row(self):
        i = self.query_one("#trail-rows").highlighted
        if i is None:
            return
        row = self.rows[i]
        view = moment(row, i, len(self.rows)) if self.replay else trace(self.rows, row)
        rid = row.get("run_id")
        self.query_one("#trail-open").disabled = not rid
        view.append(plain("\n运行   " + rid[:12] if rid else "\n尚未创建运行"), GRAY)
        self.query_one("#trail-content").update(view)
        self.query_one("#trail-pane").scroll_home(animate=False)

    def on_option_list_option_highlighted(self):
        self.display_row()

    def on_option_list_option_selected(self, event):
        event.stop()
        self.open_run()

    def open_run(self):
        index = self.query_one("#trail-rows").highlighted
        if index is not None and (rid := self.rows[index].get("run_id")):
            self.dismiss(rid)

    def on_button_pressed(self, event):
        event.stop()
        if event.button.id == "trail-open":
            self.open_run()
        else:
            self.action_back()

    def action_back(self):
        self.dismiss()
