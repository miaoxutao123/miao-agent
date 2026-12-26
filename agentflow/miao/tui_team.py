"""Choose routes for a read-only team without changing the main model."""
from datetime import datetime
from time import time

from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from .tui_views import Picker, plain


def model_label(name, info):
    capability = "工具可用" if info["tools"] else "仅文本"
    load = f" · 占用 {info['inflight']}/{info['max_inflight']}" if "inflight" in info else ""
    window = f" · 窗口 {info['window_tokens']:,}" if info.get("window_tokens") else ""
    rate = " · 未定价" if "price" in info else ""
    if price := info.get("price"):
        def cost(field):
            return f"{price[field] / 1_000_000:.6f}".rstrip("0").rstrip(".")
        rate = f" · 每百万 Token 输入 {cost('input_micros_per_million')} / 输出 {cost('output_micros_per_million')}"
    route = " · 本机 Strata" if info.get("local_strata") else " · 经代理连接" if info.get("via_proxy") else ""
    if (after := info.get("retry_at")) and after > time():
        route += " · 上游限流，" + datetime.fromtimestamp(after).strftime("%m-%d %H:%M:%S") + " 后重试"
    return plain(f"{name} · {capability}{load} · 排队 {info.get('queued', 0)}{window}{rate}{route}")


class TeamModels(ModalScreen):
    BINDINGS = [("escape", "dismiss", "返回")]

    def __init__(self, models, initial):
        super().__init__()
        self.models = models
        self.planner = initial.get("planner")
        self.members = list(initial.get("workers", []))

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("只读团队  ·  主模型负责汇总", classes="heading")
            yield Static("规划需要工具支持。成员按所选顺序循环分配，纯文本成员不能读取文件。")
            yield Static(id="routes", markup=False)
            with Horizontal(classes="buttons"):
                yield Button("规划模型", compact=True, id="team-planner")
                yield Button("追加成员", compact=True, id="team-add")
                yield Button("撤回末位", compact=True, id="team-pop")
                yield Button("重置", compact=True, id="team-reset")
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", compact=True, id="team-back")
                yield Button("确认分配", compact=True, id="team-save", classes="accent")

    def on_mount(self):
        self.draw()

    def draw(self):
        order = " → ".join(self.members) or "跟随主模型"
        self.query_one("#routes").update(plain(f"\n规划  {self.planner or '跟随主模型'}\n成员  {order}\n"))
        self.query_one("#team-pop").disabled = not self.members
        self.query_one("#team-add").disabled = len(self.members) >= 4

    def action_dismiss(self):
        self.dismiss()

    def on_button_pressed(self, event):
        event.stop()
        action = event.button.id
        if action == "team-back":
            self.dismiss()
        elif action == "team-save":
            routes = {}
            if self.planner:
                routes["planner"] = self.planner
            if self.members:
                routes["workers"] = self.members
            self.dismiss(routes)
        elif action in ("team-planner", "team-add"):
            planning = action == "team-planner"
            rows = [("跟随主模型", "")] if planning else []
            rows.extend((model_label(name, info), name) for name, info in self.models.items()
                        if not planning or info["tools"])

            def assign(name):
                if name is not None:
                    if planning:
                        self.planner = name
                    else:
                        self.members.append(name)
                    self.draw()

            self.app.push_screen(Picker("规划模型" if planning else "追加成员模型", rows), assign)
        else:
            if action == "team-pop":
                self.members.pop()
            elif action == "team-reset":
                self.members.clear()
                self.planner = None
            self.draw()
