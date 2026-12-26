"""Owner-only inspection. Review screens receive variable metadata only."""
import re
from urllib.parse import quote

from rich.text import Text
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Static

from .tui_views import Details, GOLD, MINT, Picker, plain

NAME = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
SCOPES = {"project": "项目级", "agent": "Agent 级", "temporary": "临时", "direct": "直接发送"}
RISK = "模型会收到原文，聊天历史和导出文件也会保留原文。"


def list_path(session):
    return "variables?session=" + quote(session, safe="")


async def manage_variables(app, session):
    data = await app.request(list_path(session))
    if not data:
        return
    rows = [(f"{SCOPES[item['scope']]}   {item['ref']}", item) for item in data["items"]]
    if not rows:
        app.notify("暂无可用变量")
        return
    item = await app.push_screen_wait(Picker("变量管理  ·  仅显示引用，选择后可移除", rows))
    if item and await app.push_screen_wait(Details(
            "确认移除变量？", Text(plain(item["ref"]) + "\n\n依赖该变量的操作可能无法继续。", GOLD),
            confirm="确认移除")):
        result = await app.request("variables/forget", {"name": item["name"], "scope": item["scope"],
                                                       "session": session})
        if result is not None:
            app.notify("变量已移除")


async def inspect_message(app, session, text):
    data = await app.request("variables/inspect?session=" + quote(session, safe=""), {"text": text})
    matches = data.get("matches") if isinstance(data, dict) else None
    if not isinstance(matches, list) or any(
            not isinstance(m, dict) or type(m.get("index")) is not int or m["index"] != i
            or not isinstance(m.get("kind"), str)
            or not isinstance(m.get("name"), str) or not NAME.fullmatch(m["name"])
            or not isinstance(m.get("existing", []), list)
            or not all(isinstance(v, str) and v in SCOPES for v in m.get("existing", []))
            for i, m in enumerate(matches)):
        app.notify("本机敏感信息检查失败，未发送。请检查服务后重试。", severity="warning")
        return None
    if not matches:
        return {}
    data = await app.request(list_path(session))
    if not isinstance(data, dict) or not isinstance(data.get("items"), list) or any(
            not isinstance(v, dict) or not isinstance(v.get("name"), str)
            or not isinstance(v.get("scope"), str) for v in data["items"]):
        app.notify("无法核对同名变量，未发送。", severity="warning")
        return None
    existing = {(v["scope"], v["name"]) for v in data["items"]}
    choices = []
    for match in matches:
        if app.active_session != session or app.prompt.text != text:
            return None
        existing.update((scope, match["name"]) for scope in match.get("existing", []))
        used = {(c["scope"], c["name"]) for c in choices if c["scope"] != "direct"}
        direct = any(c["scope"] == "direct" for c in choices)
        choice = await app.push_screen_wait(SecretReview(match, len(matches), existing, used, direct))
        if choice is None:
            return None
        choices.append(choice)
    result = {"secret_choices": choices}
    direct = [str(c["index"]+1) for c in choices if c["scope"] == "direct"]
    if direct:
        warning = Text(f"你将直接发送第 {'、'.join(direct)} 项。\n\n{RISK}\n\nEsc 取消并保留草稿。", GOLD)
        if not await app.push_screen_wait(Details("确认发送敏感原文？", warning, confirm="确认发送原文")):
            return None
        result["direct_confirmed"] = True
    return result


class SecretReview(ModalScreen):
    BINDINGS = [
        Binding("escape", "cancel", "取消", priority=True),
        Binding("f10", "accept", "继续", priority=True),
    ]
    CSS = """
    SecretReview {background:#0c1e19;}
    SecretReview .popup {max-width:78; max-height:24;}
    SecretReview #secret-note {height:auto; margin:1 0;}
    SecretReview #secret-warning {height:auto; color:#f0ca83;}
    SecretReview #secret-replace {margin:0 0 1 0;}
    """

    def __init__(self, match, count, existing, used, direct):
        super().__init__()
        self.match, self.count, self.existing, self.used = match, count, existing, used
        self.scope = "project"
        self.has_direct = direct
        self.replacing = None

    def compose(self):
        i = self.match["index"] + 1
        with Vertical(classes="popup"):
            yield Static(f"检测到敏感信息   ·   {i} / {self.count}   ·   {plain(self.match['kind'])}",
                         classes="heading", markup=False)
            with VerticalScroll():
                yield Static("尚未发送给模型。保存为变量后，模型和会话历史只会看到引用。")
                yield Static("变量名", id="secret-label")
                yield Input(value=self.match["name"], id="secret-name", max_length=64)
                with Horizontal(classes="buttons"):
                    for scope, label in SCOPES.items():
                        yield Button(label, compact=True, id="secret-" + scope)
                yield Static("项目级  ·  仅当前项目可用\nAgent 级  ·  本机此安装下的所有项目可用\n"
                             "临时  ·  仅本会话可用，服务停止后失效", id="secret-scopes")
                yield Static(id="secret-note", markup=False)
                yield Static(id="secret-warning", markup=False)
            yield Button("确认覆盖同名变量", id="secret-replace", compact=True)
            with Horizontal(classes="buttons"):
                yield Button("Esc 取消，保留草稿", id="secret-cancel", compact=True)
                yield Button("F10 继续", id="secret-accept", compact=True, classes="accent")

    def on_mount(self):
        self.draw()
        self.query_one(Input).focus()

    def on_input_changed(self):
        self.draw()

    def draw(self):
        direct = self.scope == "direct"
        field = self.query_one(Input)
        field.display = self.query_one("#secret-label").display = not direct
        for key in SCOPES:
            self.query_one("#secret-" + key).set_class(key == self.scope, "accent")
        name = field.value.upper()
        pair = (self.scope, name)
        if self.replacing != pair:
            self.replacing = None
        warning = ""
        collision = not direct and pair in self.existing
        if direct:
            note = Text(RISK, GOLD)
        else:
            if not NAME.fullmatch(name):
                warning = "用大写字母开头，只填大写字母、数字和下划线，最多 64 个字符。"
            elif pair in self.used:
                warning = "同一范围内的变量名不能重复。"
            elif collision and not self.replacing:
                warning = "此范围已有同名变量。请修改变量名或确认覆盖。"
            note = Text("发送为   {{secret:" + self.scope + ":" + name + "}}" if not warning else "", MINT)
        self.query_one("#secret-note").update(note)
        self.query_one("#secret-note").display = bool(note)
        self.query_one("#secret-warning").update(warning)
        replace = self.query_one("#secret-replace")
        replace.display = collision and pair not in self.used
        replace.label = "已确认覆盖 · 撤销" if self.replacing else "确认覆盖同名变量"
        accept = self.query_one("#secret-accept")
        accept.disabled = bool(warning)
        accept.label = "F10 下一项" if self.match["index"] + 1 < self.count else (
            "F10 继续确认" if direct or self.has_direct else "F10 保存并发送")

    def action_cancel(self):
        self.dismiss()

    def action_accept(self):
        self.draw()
        if self.query_one("#secret-accept").disabled:
            return
        result = {"scope": self.scope, "index": self.match["index"]}
        if self.scope != "direct":
            result["name"] = self.query_one(Input).value.upper()
            if self.replacing:
                result["replace"] = True
        self.dismiss(result)

    def on_button_pressed(self, event):
        event.stop()
        key = event.button.id.removeprefix("secret-")
        if key == "cancel":
            self.action_cancel()
        elif key == "accept":
            self.action_accept()
        else:
            if key == "replace":
                self.replacing = None if self.replacing else (self.scope, self.query_one(Input).value.upper())
            elif key in SCOPES:
                self.scope = key
            self.draw()
