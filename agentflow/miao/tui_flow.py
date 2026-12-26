"""Owner UI for private application workflows. No local paths or shell commands."""
import time

from rich.text import Text
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Input, Static, TextArea

from .rc_files import INPUT_TYPES, filename
from .tui_views import Details, GOLD, GRAY, MINT, RED, Picker, plain
from .variables import detect

APPS = {"browser": "浏览器", "visio": "Visio", "blender": "Blender"}
STATES = {"running": "执行中", "completed": "已完成", "stopped": "已停止",
          "interrupted": "已中断", "blocked": "受阻"}


def scope(run):
    apps = [APPS[name] for name in APPS if name in run["apps"]]
    mode = "团队" if run["mode"] == "team" else "仅本机"
    return " · ".join([mode, "数据处理", *apps])


def permission(run, resume=False):
    """The action is chosen by the owner. Never replay a previous cloud grant."""
    team = run["mode"] == "team"
    verb = "恢复" if resume else "开始"
    body = Text(f"本次允许   {scope(run)}\n", MINT)
    if team:
        body.append("仅限合成或公开材料。请确认没有私密信息。允许将本次完整任务、全部材料和执行记录"
                    "发送给 Kimi 和 OpenAI，可能产生费用。\n", GOLD)
    if resume:
        body.append(plain(f"任务编号   {run['id']}\n"), GRAY)
        body.append("输入材料   " + plain("、".join(run.get("input_names", [])) or "无记录") + "\n")
        if run.get("summary"):
            body.append("前次摘要   " + plain(run["summary"]) + "\n")
        names = [f["name"] for f in run["files"]]
    else:
        body.append(f"步数上限   {run['limit']}\n", GRAY)
        names = run["inputs"].keys()
    body.append("文件   " + plain("、".join(names) or "无") + "\n\n目标\n" + plain(run["goal"]))
    button = ("仅本次允许外发并" if team else "确认授权并") + verb
    return Details("核对本次授权  ·  Esc 取消", body, confirm=button)


class Material(ModalScreen):
    BINDINGS = [("escape", "dismiss", "取消"), ("ctrl+s", "save", "添加")]
    DEFAULT_CSS = "Material TextArea {height:1fr; margin-bottom:1;}"

    def __init__(self, sources):
        super().__init__()
        self.sources = sources

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("输入材料  ·  只填文件名，粘贴正文。请勿包含凭据。", classes="heading")
            yield Input(placeholder="例如 数据.csv  ·  TXT / MD / JSON / CSV / HTML", id="flow-name")
            yield TextArea(id="flow-text", placeholder="粘贴 UTF-8 正文，全部材料合计不超过 256 KiB")
            yield Button("Ctrl+S 添加材料", id="flow-save", compact=True, classes="accent")

    def action_save(self):
        try:
            name = filename(self.query_one("#flow-name", Input).value, INPUT_TYPES)
        except ValueError:
            self.notify("请填写受支持的普通文件名，不含路径。", severity="warning")
            return
        text = self.query_one("#flow-text", TextArea).text
        if name.casefold() in {n.casefold() for n in self.sources}:
            self.notify("该材料名已存在，请先移除或改名。", severity="warning")
        elif "\0" in text or detect(text) or "{{secret:" in text:
            self.notify("正文包含无效字符或疑似凭据。", severity="warning")
        elif sum(len(v.encode()) for v in self.sources.values()) + len(text.encode()) > 256 * 1024:
            self.notify("全部材料合计上限 256 KiB。", severity="warning")
        else:
            self.dismiss((name, text))

    def on_button_pressed(self, event):
        event.stop()
        self.action_save()


class NewFlow(ModalScreen):
    BINDINGS = [("escape", "dismiss", "返回"), ("ctrl+s", "review", "核对")]
    DEFAULT_CSS = """
    NewFlow TextArea {height:5;}
    NewFlow Checkbox {height:3; width:auto;}
    NewFlow #flow-apps {height:3;}
    NewFlow #flow-limit {width:9;}
    NewFlow #flow-options {height:3;}
    NewFlow #flow-options Static {width:auto; margin-top:1;}
    """

    def __init__(self, catalog):
        super().__init__()
        self.sources = {}
        self.available = [k for k in APPS if k in catalog["capabilities"]]
        self.team = catalog.get("team") is True

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("跨应用任务  ·  Esc 返回  ·  请勿输入凭据", classes="heading")
            with VerticalScroll():
                yield TextArea(id="flow-goal", placeholder="描述目标、交付物和核验要求，最多 3000 字")
                yield Static("未添加材料", id="flow-sources", markup=False)
                with Horizontal(classes="buttons"):
                    yield Button("添加材料", id="flow-add", compact=True)
                    yield Button("移除材料", id="flow-remove", compact=True, disabled=True)
                yield Static("本次允许的应用  ·  数据处理始终可用，其他应用可全不选")
                with Horizontal(id="flow-apps"):
                    for name, title in APPS.items():
                        yield Checkbox(title, id="app-" + name, disabled=name not in self.available)
                with Horizontal(id="flow-options"):
                    yield Static("步数上限 4–24 ")
                    yield Input(value="16", type="integer", id="flow-limit")
                    yield Checkbox("团队协作 · 需外发" if self.team else "团队未启用",
                                   id="flow-team", disabled=not self.team)
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="flow-back", compact=True)
                yield Button("Ctrl+S 核对授权", id="flow-review", compact=True, classes="accent")

    def on_mount(self):
        self.query_one("#flow-goal").focus()

    def sync_sources(self):
        self.query_one("#flow-sources", Static).update(plain("、".join(self.sources) or "未添加材料"))
        self.query_one("#flow-add").disabled = len(self.sources) >= 12
        self.query_one("#flow-remove").disabled = not self.sources

    def action_add(self):
        def add(result):
            if result:
                name, text = result
                self.sources[name] = text
                self.sync_sources()
        if len(self.sources) < 12:
            self.app.push_screen(Material(self.sources), add)

    def on_button_pressed(self, event):
        event.stop()
        match event.button.id:
            case "flow-add":
                self.action_add()
            case "flow-remove":
                def remove(name):
                    if name:
                        del self.sources[name]
                        self.sync_sources()
                self.app.push_screen(Picker("移除材料", [(n, n) for n in self.sources]), remove)
            case "flow-review":
                self.action_review()
            case "flow-back":
                self.dismiss()

    def action_review(self):
        goal = self.query_one("#flow-goal", TextArea).text.strip()
        if not 1 <= len(goal) <= 3000 or detect(goal) or "{{secret:" in goal:
            self.notify("请填写不含凭据的目标，最多 3000 字。", severity="warning")
            return
        value = self.query_one("#flow-limit", Input).value
        if value not in {str(n) for n in range(4, 25)}:
            self.notify("步数上限应为 4 至 24 的整数。", severity="warning")
            return
        apps = [a for a in self.available if self.query_one("#app-" + a, Checkbox).value]
        team = self.team and self.query_one("#flow-team", Checkbox).value
        body = dict(action="start", goal=goal, inputs=self.sources.copy(), apps=apps,
                    limit=int(value), mode="team" if team else "local", allow_cloud=team)
        def accept(ok):
            if ok:
                self.dismiss(body)
        self.app.push_screen(permission(body), accept)


def receipt(run):
    text = Text(plain(run["goal"]) + "\n")
    text.append(scope(run) + "   ·   " + plain(run["id"]) + "\n", GRAY)
    if run.get("input_names"):
        text.append("输入材料   " + plain("、".join(run["input_names"])) + "\n", GRAY)
    if run.get("error"):
        text.append(plain(run["error"]) + "\n", RED)
    if run.get("summary"):
        text.append(plain(run["summary"]) + "\n", MINT)
    if run.get("plan"):
        text.append("\n执行计划\n", MINT)
        for item in run["plan"]:
            text.append("  · " + plain(item) + "\n")
    text.append(f"\n执行时间线   {len(run['steps'])} 步  ·  上限 {run['limit']}\n", MINT)
    for i, step in enumerate(run["steps"], 1):
        label = {"ok": "成功", "failed": "失败", "verified": "已核验"}.get(step["status"], "未知")
        text.append(f"  {i}. {label}  ", RED if step["status"] == "failed" else MINT)
        text.append(plain("  ·  ".join(step[k] for k in ("tool", "model", "artifact") if step.get(k))))
        if "ms" in step:
            text.append(f"  ·  {step['ms']:,} ms", GRAY)
        text.append("\n")
        for key in ("error_code", "note"):
            if step.get(key):
                text.append("     " + plain(step[key]) + "\n", RED if key == "error_code" else GRAY)
    if run["status"] == "running":
        text.append("  正在执行  " + plain(run.get("active") or "准备中") + "\n", GOLD)
    for review in run.get("reviews", []):
        text.append("团队复核  " + plain(review["model"]) + "  ·  " +
                    plain(" / ".join(review["issues"]) or "未提出问题") + "\n", GOLD)
    if run.get("suggestions"):
        text.append("已生成经验建议，可在「项目记忆」核对。\n", MINT)
    files = run["files"]
    total = sum(1 for f in files if f["verified"])
    text.append(f"\n任务文件   {total} / {len(files)} 已核验  ·  可在 App 下载\n", MINT)
    for f in files:
        text.append("  已核验  " if f["verified"] else "  未核验  ", MINT if f["verified"] else GOLD)
        text.append(plain(f"{f['name']}  ·  {f['bytes']:,} 字节\n"))
        text.append("     SHA-256 " + plain(f["sha256"]) + "\n", GRAY)
    return text


class FlowStatus(ModalScreen):
    BINDINGS = [("escape", "dismiss", "返回"), ("v", "reload", "刷新")]

    def __init__(self, run, team, stopping=False):
        super().__init__()
        self.run = run
        self.team = team
        self.stopping = stopping
        self.reading = None

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("", id="flow-state", classes="heading", markup=False)
            with VerticalScroll(id="flow-scroll"):
                yield Static("", id="flow-history", markup=False)
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="flow-back", compact=True)
                yield Button("V 刷新", id="flow-refresh", compact=True)
                yield Button("停止任务", id="flow-stop", compact=True)
                yield Button("恢复任务", id="flow-resume", compact=True)

    def on_mount(self):
        self.query_one("#flow-scroll").focus()
        self.update_view()
        self.set_interval(2, self.action_reload)

    def update_view(self):
        status = self.run["status"]
        self.stopping = self.stopping and status == "running"
        note = "已请求停止，等待当前操作结束" if self.stopping else "关闭面板不会停止任务"
        self.query_one("#flow-state", Static).update(f"跨应用任务  ·  {STATES[status]}  ·  {note}")
        self.query_one("#flow-history", Static).update(receipt(self.run))
        self.query_one("#flow-stop").display = status == "running"
        self.query_one("#flow-stop").disabled = self.stopping
        self.query_one("#flow-resume").display = status in {"stopped", "interrupted", "blocked"}
        self.query_one("#flow-resume").disabled = (len(self.run["steps"]) >= 48 or
                                                  self.run["mode"] == "team" and not self.team)

    def action_reload(self):
        if self.app.screen is self and (self.reading is None or self.reading.is_finished):
            self.reading = self.run_worker(self.reload_run())

    async def reload_run(self):
        current = await self.app.request("workflows", dict(action="get", id=self.run["id"]), quiet=True)
        if self.app.screen is not self:
            return
        if not current or current.get("id") != self.run["id"]:
            self.query_one("#flow-state", Static).update("刷新失败，记录可能已过期。按 V 重试。")
            self.query_one("#flow-resume").disabled = True
            return
        self.run = current
        self.update_view()

    def on_button_pressed(self, event):
        event.stop()
        match event.button.id:
            case "flow-back":
                self.dismiss()
            case "flow-refresh":
                self.action_reload()
            case "flow-stop" if self.run["status"] == "running":
                self.dismiss(dict(action="stop", id=self.run["id"]))
            case "flow-resume" if self.run["status"] in {"stopped", "interrupted", "blocked"}:
                cloud = self.run["mode"] == "team"
                if cloud and not self.team:
                    return
                body = dict(action="resume", id=self.run["id"], allow_cloud=cloud)
                def accept(ok):
                    if ok:
                        self.dismiss(body)
                self.app.push_screen(permission(self.run, resume=True), accept)


async def workflows(app):
    while catalog := await app.request("workflows", {"action": "list"}):
        rows = [("新建任务  ·  输入目标和材料，选择本次应用", "new"), ("刷新任务记录", "refresh")]
        for run in catalog["runs"]:
            stamp = time.strftime("%m-%d %H:%M", time.localtime(run["created"]))
            title = f"{stamp}  {STATES[run['status']]}  ·  {scope(run)}  ·  {run['goal'][:100]}"
            rows.append((title, run["id"]))
        pick = await app.push_screen_wait(Picker("跨应用任务  ·  新建或查看记录", rows))
        if not pick:
            return
        if pick == "refresh":
            continue
        body = (await app.push_screen_wait(NewFlow(catalog)) if pick == "new"
                else dict(action="get", id=pick))
        while body:
            run = await app.request("workflows", body)
            if not run:
                if body["action"] != "get":
                    app.notify("未收到成功回执，请先刷新任务记录再决定是否重试。", severity="warning")
                break
            body = await app.push_screen_wait(FlowStatus(run, catalog.get("team") is True,
                                                         stopping=body["action"] == "stop"))
