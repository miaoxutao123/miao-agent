"""Inspect automated retries and issue explicit, scoped authority to the daemon."""
from datetime import datetime, timedelta

from rich.text import Text
from textual import work
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Input, Static, TextArea

from .tui_team import model_label
from .tui_views import Details, GOLD, GRAY, MINT, Picker, plain


MODES = {"off": "未开启", "active": "值守中", "attention": "等待人工",
         "stopped": "已停止", "expired": "已到期", "finished": "值守结束"}


def strategies(member):
    trials = [s for item in [*member.get("history", []), member] if (s := item.get("strategy"))]
    return list({s["run_id"]: s for s in trials}.values())


def strategy_text(member):
    decisions = strategies(member)
    cause = (member.get("analysis") or {}).get("cause") or (decisions and decisions[-1]["cause"])
    if not cause:
        return None
    text = Text(plain(f"{member['id']}   ·   {cause['label']}   ·   {cause['key']}\n"), GOLD)
    if cause["evidence"]:
        text.append(plain(cause["evidence"] + "\n"))
    for item in decisions:
        text.append(plain(f"\n{item['label']}   ·   {item['cause']['label']} 连续 {item['streak']} 次"
                          f"   ·   {item['run_id'][:10]}\n"), MINT)
        text.append(plain(item["reason"] + "\n"))
    if member.get("can_decompose"):
        text.append("\n返回后按 R 可预览拆解方案。", GRAY)
    return text


def badge(watch):
    label = "已排期" if watch.get("next_start_at") and watch["state"] == "active" else MODES[watch["state"]]
    if watch.get("id"):
        label += f"   自动批准 {watch['used']} / {watch['max_approvals']} 次"
    return label


def stamp(value):
    return datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M:%S")


def duration(seconds):
    return f"{seconds // 3600}时 {seconds % 3600 // 60}分 {seconds % 60}秒"


def time_text(watch):
    start = watch.get("next_start_at") or watch["started_at"]
    text = Text(plain(f"{watch['test_profile']}   ·   {stamp(start)} 至 {stamp(watch['expires_at'])}\n"), MINT)
    if watch.get("elapsed_seconds") is not None:
        text.append("已用 " + duration(watch["elapsed_seconds"]))
        if watch.get("idle_seconds") is not None:
            text.append("   无新进展 " + duration(watch["idle_seconds"]))
        text.append("\n")
    if watch.get("last_progress_at"):
        text.append("上次进展  " + stamp(watch["last_progress_at"]) + "   ", GRAY)
    if watch.get("next_check_at") and watch["state"] == "active":
        text.append("下次检查  " + stamp(watch["next_check_at"]), GRAY)
    if watch.get("last_progress_at") or (watch.get("next_check_at") and watch["state"] == "active"):
        text.append("\n")
    if watch.get("idle_minutes"):
        text.append(str(watch["idle_minutes"]) + " 分钟无进展转人工")
        if watch.get("idle_until") and watch["state"] == "active":
            text.append("   截止 " + stamp(watch["idle_until"]))
        text.append("\n")
    if watch.get("autonomy"):
        text.append(plain(autonomy_label(watch["autonomy"]) + "\n"), GOLD)
    return text


def verification_text(proof):
    states = {"pending": "核验中", "verified": "已核验", "unresolved": "证据不足", "contradicted": "与证据不符"}
    verified = proof["status"] == "verified"
    text = Text(f"根因{states[proof['status']]} {len(proof['checked'])}/{len(proof['expected'])}\n",
                MINT if verified else GOLD)
    if proof["test"]:
        text.append(plain(proof["test"] + "\n"), GRAY)
    for item in proof["inputs"]:
        text.append(plain(f"{item['task']} → {item['path']} · {item['symbol']}\n"))
    text.append(plain(proof["reason"] + "\n"))
    if proof["checked"]:
        text.append(plain("通过全量测试与复核  " + "、".join(proof["checked"]) + "\n"), GRAY)
    return text


def automation_text(actions, verifications=()):
    text = Text()
    for a in sorted(actions, key=lambda item: item["revision"], reverse=True):
        label = "自动拆解" if a["kind"] == "decompose" else "自动重试"
        text.append(plain(f"{a['task']} · {label} · {a['from_model']} → {a['model']}   版本 {a['revision']}\n"), MINT)
        text.append(plain(f"前置   {' + '.join(a['before']) or '独立启动'} → {' + '.join(a['depends_on']) or '独立启动'}\n"))
        if a["children"]:
            text.append(plain("子任务   " + "、".join(a["children"]) + "\n"), GOLD)
        text.append(plain("调整理由  " + a["reason"] + "\n"))
        proof = next((p for p in verifications if p["revision"] == a["revision"] and p["task"] == a["task"]), None)
        if proof:
            text.append_text(verification_text(proof))
        text.append(plain(f"{stamp(a['at'])}   规划 {a['planner']}   回执 {a['job_id'][:10]}\n\n"), GRAY)
    return text


def watch_text(watch):
    if not watch.get("id"):
        return Text("运行中、等待审批或延后启动的组可开启值守。只自动批准指定文件的隔离编辑和本组测试，不自动整合或回写。")
    text = time_text(watch)
    if watch.get("pinned"):
        text.append("已锁定授权文件的目标内容摘要。\n", GRAY)
    if watch.get("reason"):
        text.append(plain(watch["reason"] + "\n"), GOLD)
    text.append(plain("授权范围   " + "、".join(watch["paths"]) + "\n"))
    text.append("\n自动审批记录   ·   最新在前\n", MINT)
    for row in watch["history"]:
        target = "、".join(row["paths"]) or watch["test_profile"]
        text.append(plain(f"{stamp(row['at'])}   {row['task']}   {row['name']}   {target}\n"))
        text.append(plain(f"   运行 {row['run_id'][:10]}   操作 {row['operation_id'][:10]}\n"), GRAY)
    if not watch["history"]:
        text.append("暂无自动审批记录。", GRAY)
    return text


def autonomy_label(a):
    if not a:
        return "未授权自主编排"
    choices = ["规划 " + a["planner"]]
    if a["decompose"]:
        choices.append("拆解")
    if a["rewire"]:
        choices.append("调整前置")
    if a.get("takeover"):
        choices.append("接管 " + a["takeover"])
    return "自主编排 · " + " · ".join(choices)


def schedule_label(data):
    parts = [stamp(data["start_at"]) + " 开始" if data.get("start_at") else "立即开始"]
    if data.get("idle_minutes"):
        parts.append(str(data["idle_minutes"]) + " 分钟无进展转人工")
    parts.append(autonomy_label(data.get("autonomy")))
    return plain("   ".join(parts))


class WatchSchedule(ModalScreen):
    BINDINGS = [("escape", "dismiss", "返回")]
    DEFAULT_CSS = """
    WatchSchedule #schedule-times {height:3;}
    WatchSchedule #start-at {width:1fr;}
    WatchSchedule #idle-minutes {width:13;}
    WatchSchedule #schedule-checks {height:2;}
    WatchSchedule #schedule-checks Checkbox {width:auto; margin-right:1;}
    WatchSchedule #chosen-policy {height:2; color:#a7e6c4;}
    """

    def __init__(self, group, initial, models):
        super().__init__()
        self.initial = initial
        self.models = models
        self.enabled = (group.get("auto_retry") and group.get("max_retries", 0) >= 3
                        and group.get("retries_left", 0) and all(m.get("model") for m in group["tasks"]))
        self.deferred = group.get("deferred", False)
        self.policy = initial.get("autonomy", {}).copy()

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("排期与自主编排  /  本机时间 · 未来 24 小时内", classes="heading")
            yield Static("开始时间（留空立即开始）                  无进展转人工分钟 0–1440")
            when = self.initial.get("start_at")
            with Horizontal(id="schedule-times"):
                yield Input(value=datetime.fromtimestamp(when).strftime("%Y-%m-%d %H:%M") if when else "",
                            placeholder="YYYY-MM-DD HH:MM", id="start-at")
                yield Input(value=str(self.initial.get("idle_minutes", 0)), type="integer", id="idle-minutes")
            if not self.deferred:
                yield Static("排期不会延长已有审批的有效期。长排期建议用“延后启动”建组。")
            with Horizontal(id="schedule-checks"):
                yield Checkbox("自主编排", id="authorize", value=bool(self.policy), disabled=not self.enabled, compact=True)
                yield Checkbox("允许拆解", id="split", value=self.policy.get("decompose", False), compact=True)
                yield Checkbox("调整前置", id="rewire", value=self.policy.get("rewire", False), compact=True)
            if self.enabled:
                yield Static("指定规划模型并授权至少一项。自动处理失败会使用重试额度及模型用量。")
            else:
                yield Static("自主编排需开启自动重试，初始额度至少 3 次且有余量，并为每个成员指定模型。")
            yield Static("", id="chosen-policy", markup=False)
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="back", compact=True)
                yield Button("规划模型", id="planner", compact=True)
                yield Button("接管模型", id="takeover", compact=True)
                yield Button("保存设置", id="save-schedule", compact=True, classes="accent")

    def action_dismiss(self):
        self.dismiss()

    def on_mount(self):
        self.update_policy()

    def on_checkbox_changed(self):
        self.update_policy()

    def update_policy(self):
        enabled = self.query_one("#authorize").value
        for key in ("planner", "takeover", "split", "rewire"):
            self.query_one("#" + key).disabled = not enabled
        self.policy.update(decompose=self.query_one("#split").value, rewire=self.query_one("#rewire").value)
        self.query_one("#chosen-policy").update(plain(autonomy_label(
            self.policy | {"planner": self.policy.get("planner") or "待选择"} if enabled else None)))

    def on_button_pressed(self, event):
        event.stop()
        key = event.button.id
        if key == "back":
            self.dismiss()
        elif key in ("planner", "takeover"):
            items = [(model_label(name, model), name) for name, model in self.models.items()
                     if key == "planner" or model["tools"]]
            if key == "takeover":
                items.insert(0, ("不切换模型", ""))

            def pick(value):
                if value is not None:
                    if value:
                        self.policy[key] = value
                    else:
                        self.policy.pop(key, None)
                    self.update_policy()

            self.app.push_screen(Picker("选择规划模型" if key == "planner" else "选择接管模型", items), pick)
        else:
            data = {}
            value = self.query_one("#start-at").value.strip()
            if value:
                try:
                    when = datetime.strptime(value, "%Y-%m-%d %H:%M")
                    if not datetime.now() <= when <= datetime.now() + timedelta(days=1):
                        raise ValueError()
                    data["start_at"] = int(when.timestamp())
                except ValueError:
                    self.notify("请按 YYYY-MM-DD HH:MM 填写未来 24 小时内的时间。")
                    return
            idle = self.query_one("#idle-minutes").value
            if not idle.isdecimal() or len(idle) > 4 or not 0 <= int(idle) <= 1440:
                self.notify("无进展时限应为 0 至 1440 分钟。")
                return
            if int(idle):
                data["idle_minutes"] = int(idle)
            if self.query_one("#authorize").value:
                if not self.policy.get("planner") or not any(self.policy.get(k) for k in ("takeover", "decompose", "rewire")):
                    self.notify("请选择规划模型并授权至少一个动作。")
                    return
                data["autonomy"] = self.policy
            self.dismiss(data)


class WatchSetup(ModalScreen):
    BINDINGS = [("escape", "dismiss", "返回")]
    DEFAULT_CSS = """
    WatchSetup #watch-files {height:1fr; background:#12221f;}
    WatchSetup #limits {height:3;}
    WatchSetup #limits Static {width:1fr; height:3; content-align:left middle;}
    WatchSetup #limits Input {width:9;}
    """

    def __init__(self, group):
        super().__init__()
        self.group = group
        self.settings = {}

    @work(group="watch-settings", exclusive=True)
    async def configure(self):
        models = await self.app.request("models") or {}

        def save(data):
            if data is not None:
                self.settings = data
                self.query_one("#schedule-info").update(schedule_label(data))

        self.app.push_screen(WatchSchedule(self.group, self.settings, models), save)

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("设置自动值守  /  仅适用于信任的项目", classes="heading")
            yield Static("每行一个已有文件的相对路径，最多 32 个。使用 / 分隔，不能含通配符。")
            yield Static(schedule_label(self.settings), id="schedule-info", markup=False)
            yield TextArea(id="watch-files", tab_behavior="focus")
            with Horizontal(id="limits"):
                yield Static("有效分钟 1–1440")
                yield Input(value="60", type="integer", id="minutes")
                yield Static("  审批上限 1–100")
                yield Input(value="12", type="integer", id="budget")
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="back", compact=True)
                yield Button("排期与编排", id="watch-options", compact=True)
                yield Button("核对范围与风险", id="verify", compact=True, classes="accent")

    def action_dismiss(self):
        self.dismiss()

    def on_button_pressed(self, event):
        event.stop()
        if event.button.id == "back":
            self.dismiss()
            return
        if event.button.id == "watch-options":
            self.configure()
            return
        lines = self.query_one("#watch-files").text.splitlines()
        paths = list(dict.fromkeys(p.strip() for p in lines if p.strip()))
        if not 1 <= len(paths) <= 32 or any(
                set("*?\\:").intersection(p) or {"", ".", ".."}.intersection(p.split("/")) for p in paths):
            self.notify("请输入 1 至 32 个已有文件的精确相对路径。")
            return
        minutes = self.query_one("#minutes").value
        limit = self.query_one("#budget").value
        if not (minutes.isdecimal() and len(minutes) <= 4 and 1 <= int(minutes) <= 1440
                and limit.isdecimal() and len(limit) <= 3 and 1 <= int(limit) <= 100):
            self.notify("时长需为 1 至 1440 分钟，审批上限需为 1 至 100。")
            return
        payload = dict(action="start", revision=self.group["revision"], paths=paths,
                       test_profile=self.group["test_profile"], minutes=int(minutes), max_approvals=int(limit), **self.settings)
        message = Text("确认信任此项目并同意在本机运行测试，执行模型修改的代码。\n\n", GOLD)
        message.append(schedule_label(self.settings) + "\n")
        message.append(plain(f"{self.group['title']}\n{minutes} 分钟，最多自动批准 {limit} 次隔离编辑或 "
                             f"{payload['test_profile']} 测试。不自动整合或回写。\n\n" + "\n".join(paths)))

        def accept(yes):
            if yes:
                self.dismiss(payload)

        self.app.push_screen(Details("开启自动值守", message, confirm="确认开启值守"), accept)


class WatchPanel(ModalScreen):
    BINDINGS = [("escape", "dismiss", "返回"), ("f5", "reload", "刷新")]

    def __init__(self, group):
        super().__init__()
        self.group = group
        self.watch = group["watch"]
        self.path = "parallel/" + group["id"] + "/watch"
        self.busy = False

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("", id="watch-label", classes="heading", markup=False)
            with VerticalScroll(id="watch-scroll"):
                yield Static("", id="watch-details", markup=False)
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="back", compact=True)
                yield Button("设置值守", id="start-watch", classes="accent", compact=True)
                yield Button("停止值守", id="stop-watch", compact=True)

    def on_mount(self):
        self.draw()
        self.query_one("#watch-scroll").focus()
        self.set_interval(2, self.action_reload)

    def draw(self):
        w = self.watch
        self.query_one("#watch-label").update("自动值守  /  " + badge(w))
        self.query_one("#watch-details").update(watch_text(w))
        self.query_one("#start-watch").disabled = self.busy or w["state"] == "active" or (
            self.group["state"] not in ("running", "waiting") and not (
                self.group["state"] == "paused" and self.group.get("deferred")))
        self.query_one("#stop-watch").disabled = self.busy or w["state"] != "active"

    @work(exclusive=True, group="watch-read")
    async def action_reload(self):
        if not self.busy and self.app.screen is self:
            previous = self.watch
            data = await self.app.request("parallel/" + self.group["id"], quiet=True)
            if data and not self.busy and previous is self.watch and (data != self.group or data["watch"] != previous):
                self.group = data
                self.watch = data["watch"]
                self.draw()

    def action_dismiss(self):
        if not self.busy:
            self.dismiss(self.group | {"watch": self.watch})

    @work(group="watch-action")
    async def submit(self, payload):
        if not payload or self.busy:
            return
        self.busy = True
        self.draw()
        try:
            result = await self.app.request(self.path, payload)
            if result:
                self.watch = result
        finally:
            self.busy = False
            self.draw()

    def on_button_pressed(self, event):
        event.stop()
        if event.button.id == "back":
            self.action_dismiss()
        elif event.button.id == "start-watch":
            self.app.push_screen(WatchSetup(self.group), self.submit)
        else:
            payload = {"action": "stop", "id": self.watch["id"]}
            self.app.push_screen(Details("停止值守", "只停止后续自动审批，已派发的任务会继续。", confirm="确认停止值守"),
                                 lambda yes: self.submit(payload) if yes else None)
