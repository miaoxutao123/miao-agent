"""Edit gateway defaults locally. The daemon and the conversation see no setup messages."""
import asyncio
from contextlib import suppress
import json
import os
import subprocess

from rich.text import Text
from textual import work
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Input, Static

from .tui_views import Details, GOLD, Picker, plain


PROTOCOLS = {
    "auto": "自动识别",
    "openai_chat": "Chat Completions",
    "openai_responses": "Responses",
    "anthropic_messages": "Messages 兼容",
    "gemini_generate": "Gemini GenerateContent",
    "ollama_chat": "Ollama Chat",
    "custom": "自定义 HTTP JSON",
}


async def setup(request):
    exe, path = os.getenv("MIAO_SETUP_EXE"), os.getenv("MIAO_SETUP_FILE")
    if not exe or not path:
        return {"ok": False, "message": "请从 Miao-TUI.cmd 或 studio.py --tui 启动后配置。"}
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            exe, "-profiles", path, "-setup", stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env={k: v for k, v in os.environ.items() if k.upper() in {
                "PATH", "SYSTEMROOT", "WINDIR", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TMP", "TEMP", "TMPDIR"}})
        async with asyncio.timeout(60):
            data, _ = await proc.communicate(json.dumps(request, ensure_ascii=False).encode())
        response = json.loads(data)
        if isinstance(response, dict) and isinstance(response.get("ok"), bool):
            return response
    except TimeoutError:
        return {"ok": False, "message": "网关响应超时。请检查 API Base 和代理。"}
    except (OSError, ValueError):
        pass
    finally:
        if proc is not None and proc.returncode is None:
            with suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
    return {"ok": False, "message": "无法读取本机网关结果，请检查安装或重新打开配置。"}


class KeyInput(Input):
    def __init__(self):
        super().__init__(password=True, id="api-key", placeholder="可留空")
        self.disable_messages(Input.Changed, Input.Submitted)

    def action_copy(self):
        # Textual masks the field visually but normally allows copying its value.
        pass

    def action_cut(self):
        self.delete_selection()


class ModelSetup(ModalScreen):
    BINDINGS = [Binding("escape", "close", "关闭", priority=True)]
    CSS = """
    ModelSetup {background:#0c1e19;}
    ModelSetup .popup {height:96%; max-height:34; max-width:94; padding:0 1;}
    ModelSetup .heading {margin:0;}
    ModelSetup #setup-summary {height:auto; color:#9dd3bd;}
    ModelSetup #setup-message {height:auto; max-height:3; color:#f0ca83; margin-bottom:1;}
    ModelSetup .field {height:3; align-vertical:middle;}
    ModelSetup .field Static {width:12; height:1;}
    ModelSetup .field Input {width:1fr;}
    ModelSetup.compact .field {height:2;}
    ModelSetup.compact .field Input {height:1; padding:0 1; border:none;}
    ModelSetup.compact .field Input:focus {background:#285749;}
    ModelSetup.compact .buttons {margin:0 0 1 0;}
    ModelSetup .field Button {margin:0 0 0 1;}
    ModelSetup #context {margin-right:1;}
    ModelSetup #protocol {width:1fr; margin:0; text-align:left;}
    ModelSetup Checkbox {height:1; width:auto; border:none; padding:0; margin-right:2;}
    ModelSetup .buttons {height:1; margin:1 0;}
    ModelSetup .popup VerticalScroll {margin:0;}
    """

    def __init__(self):
        super().__init__()
        self.saved = {}
        self.active = ""
        self.editing = ""
        self.ready = self.busy = False

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("模型与 API   ·   Go 网关    Esc 关闭", classes="heading")
            yield Static("", id="setup-summary", markup=False)
            with Horizontal(classes="buttons"):
                yield Button("已保存 ▾", id="choose")
                yield Button("新建", id="new")
                yield Button("设为默认", id="activate")
                yield Button("停用默认", id="disable")
                yield Button("移除", id="delete")
            with VerticalScroll(id="settings"):
                for title, field in (("API Base", "base-url"), ("代理（选填）", "proxy"),
                                     ("API Key", "api-key"), ("协议", "protocol"), ("模型", "model")):
                    with Horizontal(classes="field"):
                        yield Static(title)
                        if field == "api-key":
                            yield KeyInput()
                        elif field == "protocol":
                            yield Button("自动识别 ▾", id="protocol")
                        else:
                            hint = {"base-url": "https://api.example.com/v1", "proxy": "留空直连",
                                    "model": "手动输入或从列表选择"}
                            yield Input(id=field, placeholder=hint[field])
                        if field == "model":
                            yield Button("获取列表", id="models")
                with Horizontal(classes="buttons"):
                    yield Checkbox("工具调用", id="tools")
                    yield Checkbox("视觉", id="vision")
                    yield Checkbox("清除密钥", id="clear-key")
                with Horizontal(classes="field"):
                    yield Static("上下文")
                    yield Input(id="context", type="integer")
                    yield Static("最大并发")
                    yield Input(id="inflight", type="integer")
                yield Static("获取列表和测试会访问所填地址。测试仅发送简短示例，可能产生费用。")
            yield Static("正在读取本机配置…", id="setup-message", markup=False)
            with Horizontal(classes="buttons"):
                yield Button("测试连接", id="test")
                yield Button("保存", id="save")
                yield Button("保存并设为默认", id="default", classes="accent")
                yield Button("关闭", id="close")

    def on_resize(self, event):
        self.set_class(event.size.height < 33, "compact")

    def on_mount(self):
        self.new_connection()
        self.initial = self.form_state()
        self.run_action_local("list")

    def action_close(self):
        self.field("api-key").value = ""
        self.dismiss()

    def field(self, key):
        return self.query_one("#" + key, Input)

    def note(self, message):
        self.query_one("#setup-message", Static).update(plain(message))

    def new_connection(self):
        self.fill(dict(alias="", base_url="", model="", tools=True, vision=False, protocol="auto",
                       proxy="", window_tokens=65536, max_inflight=1))

    def form_state(self):
        return self.protocol, tuple(w.value for w in self.query("Input, Checkbox"))

    def set_protocol(self, protocol):
        self.protocol = protocol
        self.query_one("#protocol", Button).label = PROTOCOLS[protocol] + " ▾"
        for name in ("tools", "vision"):
            box = self.query_one("#" + name, Checkbox)
            box.disabled = protocol == "custom"
            if box.disabled:
                box.value = False

    def fill(self, p, editing=False):
        self.editing = p["alias"] if editing else ""
        for name, key in (("base-url", "base_url"), ("model", "model"), ("proxy", "proxy"),
                         ("context", "window_tokens"), ("inflight", "max_inflight")):
            self.field(name).value = str(p[key])
        self.field("api-key").value = ""
        self.field("api-key").placeholder = "已保存 · 留空保留，更换连接请重新输入" if p.get("has_key") else "不需要认证时可留空"
        for key, value in (("tools", p["tools"]), ("vision", p["vision"]),
                           ("clear-key", False)):
            self.query_one("#" + key, Checkbox).value = value
        self.set_protocol(p["protocol"])
        self.query_one("#clear-key").display = bool(p.get("has_key"))
        self.refresh_actions()

    def refresh_actions(self):
        now = os.getenv("MIAO_SETUP_ACTIVE") or "启动配置"
        self.query_one("#setup-summary", Static).update("本次 " + plain(now) + "   ·   重启后 " + (plain(self.active) or "内置启动方式"))
        for key, available in (("choose", self.saved), ("activate", self.editing and self.editing != self.active),
                              ("delete", self.editing), ("disable", self.active), ("save", True), ("default", True),
                              ("models", True), ("test", True)):
            self.query_one("#" + key).disabled = self.busy or not self.ready or not available

    def profile(self):
        def checked(key):
            return self.query_one("#" + key, Checkbox).value

        alias = self.editing
        try:
            window, limit = (int(self.field(k).value) for k in ("context", "inflight"))
        except ValueError:
            raise ValueError("请输入上下文长度和并发数。") from None
        if not 1024 <= window <= 2097152 or not 1 <= limit <= 32:
            raise ValueError("上下文范围 1024 至 2097152，最大并发 1 至 32。")
        p = dict(alias=alias, base_url=self.field("base-url").value.strip(), model=self.field("model").value.strip(),
                 tools=checked("tools"), vision=checked("vision"), proxy=self.field("proxy").value.strip(),
                 protocol=self.protocol,
                 window_tokens=window, max_inflight=limit)
        key = self.field("api-key").value.strip()
        if key and checked("clear-key"):
            raise ValueError("请先取消「清除密钥」。")
        existing = self.saved.get(self.editing, {})
        if self.protocol == "custom":
            p["bridge"] = existing["bridge"]
        if key or checked("clear-key"):
            p["api_key"] = key
        elif existing.get("has_key") and any(existing[k] != p[k] for k in ("base_url", "proxy", "protocol")):
            raise ValueError("地址、代理或协议已更改，请重新输入密钥或明确清除。")
        return p

    def on_button_pressed(self, event):
        event.stop()
        action = event.button.id
        if action == "close":
            self.action_close()
        elif action == "new":
            self.new_connection()
            self.field("base-url").focus()
            self.note("输入 API Base，按需填写代理和密钥，然后获取模型列表。")
        elif action == "protocol":
            custom = self.saved.get(self.editing, {}).get("bridge")
            rows = [(label, key) for key, label in PROTOCOLS.items() if key != "custom" or custom]

            def switch(value):
                if value:
                    self.set_protocol(value)
                    self.note("自定义模板请在桌面端编辑。" if value == "custom" else "")

            self.app.push_screen(Picker("选择协议 · 自定义模板请在桌面端编辑", rows), switch)
        elif action == "choose":
            rows = [(("默认 · " if k == self.active else "") + k + "   " + p["model"], k)
                    for k, p in self.saved.items()]

            def pick(value):
                if value:
                    self.fill(self.saved[value], True)
                    self.note("修改后请保存。自定义模板请在桌面端编辑。")
                    self.field("base-url").focus()

            self.app.push_screen(Picker("已保存的配置", rows), pick)
        elif not self.busy:
            self.run_action_local(action)

    @work
    async def run_action_local(self, action):
        if self.busy:
            return
        req = {"action": "save" if action == "default" else action}
        if action in ("delete", "disable"):
            msg = f"移除 {self.editing} 及其密钥？" if action == "delete" else "停用默认配置并恢复内置启动方式？"
            if not await self.app.push_screen_wait(Details("确认变更", Text(msg, GOLD), confirm="确认")):
                return
        if action in ("save", "default", "test", "models"):
            try:
                req["profile"] = self.profile()
            except ValueError as exc:
                self.note(str(exc))
                return
            if action in ("save", "default") and not self.editing:
                req.update(action="add_models", models=[req["profile"]["model"]])
            if action == "default":
                req["activate"] = True
        elif action in ("activate", "delete"):
            req["alias"] = self.editing
        self.busy = True
        self.query_one("#settings").disabled = self.query_one("#new").disabled = action != "list"
        self.refresh_actions()
        if action != "list":
            self.note("正在请求网关…")
        result = await setup(req)
        if not self.is_mounted:
            return
        self.busy = False
        self.query_one("#settings").disabled = self.query_one("#new").disabled = False
        self.refresh_actions()
        secret = req.get("profile", {}).pop("api_key", "")
        message = result.get("message") or ""
        self.note(message.replace(secret, "••••") if secret else message)
        if not result["ok"]:
            return
        self.ready = True
        self.active = result.get("active", "")
        self.saved = {p["alias"]: p for p in result.get("profiles", [])}
        if action == "list":
            # Do not overwrite edits made before a slow list reply.
            if self.active in self.saved and self.initial == self.form_state():
                self.fill(self.saved[self.active], True)
            self.note("选择已保存的配置或新建。测试连接可能产生少量费用。")
        elif action == "models":
            if self.protocol == "auto" and result.get("protocol") in PROTOCOLS:
                self.set_protocol(result["protocol"])
                if result.get("base_url"):
                    self.field("base-url").value = result["base_url"]
            rows = [(m, m) for m in result.get("models", []) if m and (not secret or secret not in m)]
            if rows:
                selected = await self.app.push_screen_wait(Picker("选择模型", rows))
                if selected:
                    self.field("model").value=selected
            else:
                self.note("未获取到模型，请手动输入。")
        elif action in ("save", "default"):
            aliases = result.get("added") or []
            target = self.editing or (aliases[0] if aliases else self.active if action == "default" else "")
            self.field("api-key").value = ""
            if target in self.saved:
                self.fill(self.saved[target], True)
        elif action == "delete":
            self.new_connection()
        self.refresh_actions()
