"""Live overview of groups, recent sessions and gateway usage for this project."""
import asyncio

from rich.text import Text
from textual import work
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, OptionList, Static

from .tui_adaptive import changes, diagram
from .tui_monitor import WatchPanel, automation_text, badge, time_text
from .tui_team import model_label
from .tui_inspect import Trail
from .tui_views import Details, GOLD, GRAY, MINT, plain, project_usage, status


def priority(group):
    watch = group.get("watch", {}).get("state")
    if group["state"] == "waiting" or watch == "attention":
        return 0
    if watch == "active" or group["state"] in ("running", "integrating", "paused"):
        return 1
    return 2


def group_line(group):
    done = sum(t["state"] == "completed" and t.get("verdict") == "pass" for t in group["tasks"])
    watch = group.get("watch", {})
    note = badge(watch) if watch.get("id") else "通过 " + str(done) + "/" + str(len(group["tasks"]))
    return f"{status(group['state'])}   {note}   {' '.join(group['title'].split())[:88]}"


def snapshot(group):
    text = Text(plain(f"版本 {group.get('revision', 0)}   ·   {group['id'][:8]}   ·   {group['test_profile']}\n"), GRAY)
    watch = group.get("watch", {})
    if watch.get("id"):
        text.append_text(time_text(watch))
    text.append_text(diagram(group["tasks"], [], {}))
    if group.get("automations"):
        text.append_text(automation_text(group["automations"][-1:], group.get("verifications", [])))
    return text


class Overview(ModalScreen):
    BINDINGS = [("escape", "back", "返回"), ("f5", "reload", "刷新"),
                ("g", "groups", "任务组"), ("v", "runs", "会话"), ("m", "models", "用量"),
                ("w", "watch_group", "值守"), ("h", "changes", "变更"),
                ("n", "nodes", "依赖"), ("r", "replay", "回放")]
    DEFAULT_CSS = """
    Overview .buttons Button {min-width:6; padding:0;}
    Overview #fleet-info {height:1; color:#a7e6c4; text-wrap:nowrap; text-overflow:ellipsis;}
    Overview #fleet-body {height:1fr;}
    Overview #fleet-list {width:35%; margin-right:1;}
    Overview #fleet-body.narrow {layout:vertical;}
    Overview #fleet-body.narrow #fleet-list {width:100%; height:2fr;}
    Overview #fleet-body.narrow #fleet-scroll {height:3fr;}
    Overview #fleet-scroll {width:1fr; margin-bottom:0;}
    Overview #fleet-view {height:auto;}
    """

    def __init__(self):
        super().__init__()
        self.page = "groups"
        self.groups = []
        self.sessions = []
        self.activity = {}
        self.current = None
        self.items = []
        self.usage = None
        self.models = {}

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("运行监控  /  Enter 打开 · Tab 切换区域 · F5 刷新", classes="heading")
            yield Static("正在读取…", id="fleet-info", markup=False)
            yield Input(placeholder="搜索任务、成员、模型或会话编号", id="fleet-search")
            with Horizontal(id="fleet-body"):
                yield OptionList(id="fleet-list", markup=False)
                with VerticalScroll(id="fleet-scroll"):
                    yield Static("", id="fleet-view", markup=False)
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="back", compact=True)
                yield Button("G 任务组", id="groups", compact=True)
                yield Button("V 运行", id="runs", compact=True)
                yield Button("M 用量", id="models", compact=True)
                yield Button("W 值守", id="watch_group", compact=True)
                yield Button("H 变更", id="changes", compact=True)
                yield Button("N 依赖", id="nodes", compact=True)
                yield Button("R 回放", id="replay", compact=True)

    def on_mount(self):
        self.query_one("#fleet-body").set_class(self.app.size.width < 110, "narrow")
        self.query_one("#fleet-list").focus()
        self.action_reload()
        self.set_interval(3, self.action_reload)

    def on_resize(self, event):
        if self.is_mounted:
            self.query_one("#fleet-body").set_class(event.size.width < 110, "narrow")

    def action_back(self):
        self.dismiss()

    def action_groups(self):
        self.switch("groups")

    def action_runs(self):
        self.switch("runs")

    def action_models(self):
        self.switch("models")

    def switch(self, page):
        self.page = page
        self.query_one("#fleet-search").value = ""
        self.current = None
        self.draw()
        self.query_one("#fleet-scroll" if page == "models" else "#fleet-list").focus()

    @work(exclusive=True, group="fleet-data")
    async def action_reload(self):
        if self.app.screen is not self:
            return
        responses = await asyncio.gather(*(self.app.request(p, quiet=True) for p in
            ("parallel", "sessions?limit=50&offset=0", "activity", "usage", "models")))
        groups, sessions, activity, usage, models = responses
        if groups is not None:
            self.groups = sorted(groups, key=priority)
        if sessions is not None:
            self.sessions = sessions
        if activity is not None:
            self.activity = activity
        self.models, self.usage = models or {}, usage
        self.draw(stale=any(item is None for item in responses))

    def draw(self, stale=False):
        usage = self.usage
        tokens = sum(m["input_tokens"] + m["output_tokens"] for m in usage["models"]) if usage else None
        summary = (f"{len(self.activity.get('runs', []))} 在途   {len(self.activity.get('local_jobs', []))} 本机作业   "
                   f"{len(self.activity.get('watches', []))} 组值守")
        if tokens is not None:
            summary += f"   项目累计 {tokens:,} Token"
        self.query_one("#fleet-info").update(("部分数据已过期   " if stale else "") + summary)
        models = self.page == "models"
        self.query_one("#fleet-search").display = not models
        self.query_one("#fleet-list").display = not models
        for name in ("runs", "groups", "models"):
            self.query_one("#" + name).set_class(name == self.page, "accent")
        for name in ("changes", "watch_group", "nodes", "replay"):
            self.query_one("#" + name).display = self.page == "groups"
        if models:
            content = Text("模型与并发\n", MINT)
            for name, info in self.models.items():
                content.append(model_label(name, info) + "\n")
                if meter := info.get("reliability"):
                    content.append(f"  网关记录   完成 {meter['completed']}  失败 {meter['failed']}  待核对 {meter['unknown']}\n", GRAY)
            if usage:
                content.append("\n")
                content.append_text(project_usage(usage))
            else:
                content.append("\n未取得项目计量。", GOLD)
            self.query_one("#fleet-view").update(content)
            return
        needle = self.query_one("#fleet-search").value.casefold()
        rows = []
        if self.page == "groups":
            for group in self.groups:
                terms = [group["title"], group["id"]]
                for task in group["tasks"]:
                    terms.extend([task["id"], task["text"], task.get("model") or ""])
                if needle in " ".join(terms).casefold():
                    rows.append((group["id"], group_line(group), group))
        else:
            recent = {r["run_id"] for r in self.sessions}
            for rid in self.activity.get("runs", []):
                if rid not in recent and needle in rid.casefold():
                    rows.append((rid, "在途   " + rid[:12], {"run_id": rid}))
            for row in self.sessions:
                if needle in " ".join((row["title"], row["session"], row["run_id"])).casefold():
                    rows.append((row["run_id"], status(row["state"]) + "   " + row["title"][:88], row))
        options = self.query_one("#fleet-list")
        changed = [r[:2] for r in rows] != [r[:2] for r in self.items]
        self.items = rows
        if changed:
            options.clear_options().add_options([Text(plain(label)) for _, label, _ in rows])
            options.highlighted = next((i for i, r in enumerate(rows) if r[0] == self.current), 0 if rows else None)
        self.show_selection()

    def show_selection(self):
        if self.page == "models":
            return
        idx = self.query_one("#fleet-list").highlighted
        before = self.current
        if idx is None or idx >= len(self.items):
            self.current = None
            value = Text("没有匹配的记录。", GRAY)
        else:
            self.current, _, row = self.items[idx]
            if self.page == "groups":
                value = snapshot(row)
            else:
                value = Text(plain(row.get("title", "在途运行") + "\n\n" + row["run_id"]), MINT)
                if row.get("session"):
                    value.append(plain("\n会话   " + row["session"]), GRAY)
        self.query_one("#fleet-view").update(value)
        if self.current != before:
            self.query_one("#fleet-scroll").scroll_home(animate=False)

    def on_option_list_option_highlighted(self):
        self.show_selection()

    def on_input_changed(self):
        self.draw()

    def on_input_submitted(self):
        self.query_one("#fleet-list").focus()

    def on_option_list_option_selected(self, event):
        event.stop()
        self.dismiss((self.page, self.items[event.option_index][0]))

    @work(exclusive=True, group="inspect-watch")
    async def action_watch_group(self):
        if self.current and self.page == "groups":
            group = await self.app.request("parallel/" + self.current)
            if group and group.get("watch"):
                self.app.push_screen(WatchPanel(group), lambda _: self.action_reload())

    def action_nodes(self):
        self.show_trail(False)

    def action_replay(self):
        self.show_trail(True)

    @work(exclusive=True, group="inspect-trail")
    async def show_trail(self, replay):
        if not self.current or self.page != "groups":
            return
        group = await self.app.request("parallel/" + self.current)
        if not group or group["id"] != self.current or self.app.screen is not self:
            return
        if replay and not group.get("watch", {}).get("receipts"):
            self.app.push_screen(Details("回执回放", Text("该组尚无可回放的值守回执。")))
        else:
            self.app.push_screen(Trail(group, replay), self.inspect_run)

    def inspect_run(self, rid):
        if rid:
            self.dismiss(("runs", rid))

    def action_changes(self):
        if self.current and self.page == "groups":
            self.show_changes()

    @work(exclusive=True, group="inspect-changes")
    async def show_changes(self):
        group = await self.app.request("parallel/" + self.current)
        if group:
            content = changes(group)
            self.app.push_screen(Details("依赖变化与模型接管", content))

    def on_button_pressed(self, event):
        event.stop()
        getattr(self, "action_" + event.button.id)()
