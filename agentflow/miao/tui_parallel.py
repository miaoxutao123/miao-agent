"""Parallel task board and owner-selected merge resolution. No implicit approvals."""
import asyncio
from datetime import datetime
import re
from uuid import uuid4

from rich.text import Text
from textual import work
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Input, OptionList, Static, TextArea

from .tui_adaptive import TaskGraph, diagram
from .tui_monitor import WatchPanel, badge, strategy_text
from .tui_merge import MergePreview
from .tui_team import model_label
from .tui_views import Details, GOLD, GRAY, MINT, Picker, RED, plain, status


def quality_text(data):
    def value(key, spec=","):
        number = data.get(key)
        return "—" if number is None else format(number, spec)

    text = Text(f"已结束 {data['finished']}/{data['runs']}   全量通过 {data['full_passed']}   "
                f"已复核 {data['reviewed']}   返工通过 {data['rework_passed']}\n", MINT)
    text.append(f"首次通过 {value('first_pass_rate', '.0%')}   返工成功 {value('rework_success_rate', '.0%')}   "
                f"测试覆盖 {value('test_coverage', '.0%')}   复核通过 {value('review_pass_rate', '.0%')}\n")
    text.append(f"已计量 {value('total_tokens')} tokens   费用 {value('cost_micros')} 微单位   "
                f"累计用时 {value('elapsed_s', ',.1f')} 秒", GRAY)
    return text


def tasks_from_lines(text):
    tasks = []
    for line in text.splitlines():
        if not line.strip():
            continue
        m = re.fullmatch(r"([a-zA-Z0-9_-]{1,32})(?:\[([^\]]+)\])?\s*[:：]\s*(.+)", line.strip())
        if not m or not m[3].strip():
            raise ValueError("每行格式为 任务ID: 内容，依赖写为 C[A,B]: 内容")
        tasks.append({"id": m[1], "text": m[3].strip(), "depends_on": [s.strip() for s in m[2].split(",")] if m[2] else []})
    if not 2 <= len(tasks) <= 6:
        raise ValueError("需要 2 至 6 项任务")
    return tasks


def model_choices(models, *, tools=False):
    return [("自动路由", "")] + [(model_label(name, info), name) for name, info in models.items() if info["tools"] or not tools]


def spec_lines(tasks):
    def header(item):
        parents = ",".join(item["depends_on"])
        return item["id"] + (f"[{parents}]" if parents else "")
    return "\n".join(f"{header(t)}: {' '.join(t['text'].splitlines())}" for t in tasks)


class NewParallel(ModalScreen):
    BINDINGS = [("escape", "dismiss", "返回")]
    DEFAULT_CSS = """
    NewParallel #group-concurrency, NewParallel #group-budget {width:7;}
    NewParallel #group-spec {height:1fr; background:#12221f;}
    NewParallel #group-options {height:3;}
    NewParallel #auto-retry {margin-top:1; width:17;}
    NewParallel #defer-group {margin-top:1; width:14;}
    NewParallel #group-options Static {height:3; width:1fr; content-align:left middle;}
    NewParallel #routing {height:1; color:#a7e6c4; text-overflow:ellipsis; text-wrap:nowrap;}
    NewParallel #plan-status {height:1; color:#e6c68a;}
    """

    def __init__(self):
        super().__init__()
        self.routing = {}
        self.preview = None
        self.working = False

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("新建并行编码组  ·  拆解后可修改任务，启动前不会执行", classes="heading")
            yield Input(placeholder="任务组名称或开发目标", id="group-title")
            yield Static("每行一项，2 至 6 项。示例 A: 修复   B: 测试   C[A,B]: 集成")
            yield TextArea(id="group-spec", soft_wrap=True, tab_behavior="focus")
            yield Static(id="routing", markup=False)
            yield Static("选择自动拆解，或手动填写上方任务。", id="plan-status", markup=False)
            with Horizontal(id="group-options"):
                yield Static(f"{self.app.test_profile} · 返工 ≤ {self.app.max_reworks}\n并发 1–4 / 组重试 0–6")
                yield Input(value="2", type="integer", id="group-concurrency", tooltip="并发上限")
                yield Input(value="2", type="integer", id="group-budget", tooltip="整组重试上限")
                yield Checkbox("延后启动", id="defer-group", compact=True, tooltip="先保存任务图，之后手动启动或通过值守排期")
                yield Checkbox("失败自动重试", id="auto-retry", compact=True,
                               tooltip="仅在已批准的测试运行失败后自动重试。占用全组额度，编辑和测试仍需审批。")
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="back", compact=True)
                yield Button("自动拆解", id="plan-group", compact=True)
                yield Button("分配模型", id="assign-model", compact=True)
                yield Button("拆解依据", id="evidence", compact=True, disabled=True)
                yield Button("启动任务组", id="create-group", compact=True, classes="accent")

    def on_mount(self):
        self.show_models()

    def on_checkbox_changed(self):
        self.query_one("#create-group").label = "保存任务图" if self.query_one("#defer-group").value else "启动任务组"

    def show_models(self):
        labels = [("规划", self.routing.get("plan")), ("复核", self.routing.get("review"))]
        if self.routing.get("audit"):
            labels.append(("交叉复核", self.routing["audit"]))
        labels.extend((pair[1], model) for pair, model in self.routing.items() if isinstance(pair, tuple) and model)
        self.query_one("#routing").update(plain("  ·  ".join(f"{name} {value or '自动'}" for name, value in labels)))

    def action_dismiss(self):
        self.dismiss()

    @work(group="list-models", exclusive=True)
    async def assign(self):
        self.models = await self.app.request("models")
        if self.models is None:
            return
        items = [("规划模型", ("role", "plan")), ("复核模型", ("role", "review"))]
        if len(self.models) > 1:
            label = "交叉复核模型" if self.routing.get("review") else "交叉复核模型（先指定主审）"
            items.append((label, ("role", "audit")))
        try:
            for task in tasks_from_lines(self.query_one("#group-spec").text):
                items.append((task["id"] + " 编码模型", ("member", task["id"])))
        except ValueError:
            pass
        self.app.push_screen(Picker("选择分配对象  ·  填写任务后可逐项指定编码模型", items), self.choose_model)

    @work(group="models")
    async def choose_model(self, target):
        if not target:
            return
        kind, key = target
        other = {"review": "audit", "audit": "review"}.get(key) if kind == "role" else None
        choices = model_choices(self.models, tools=kind == "member")
        if other:
            choices = [row for row in choices if not row[1] or row[1] != self.routing.get(other)]
        if key == "audit" and kind == "role":
            if not self.routing.get("review"):
                self.notify("请先在“复核模型”中指定主审。")
                return
            choices[0] = ("关闭交叉复核", "")

        def assign(model):
            if model is not None:
                if target == ("role", "review") and not model:
                    self.routing.pop("audit", None)
                self.routing[key if kind == "role" else target] = model
                self.show_models()

        self.app.push_screen(Picker("选择模型", choices), assign)

    def on_button_pressed(self, event):
        event.stop()
        name = event.button.id
        if name == "back":
            self.dismiss()
        elif name == "assign-model":
            self.assign()
        elif name == "evidence":
            items = self.preview.get("evidence", [])
            evidence = "\n\n".join(f"{e['path']}:{e['line']}   {e['name']}\n{e['snippet']}" for e in items)
            self.app.push_screen(Details("规划依据  ·  " + plain(self.preview["model"]), plain(evidence or "缺少匹配的片段")))
        elif name == "plan-group" and self.query_one("#group-spec").text.strip():
            self.app.push_screen(Details("重新拆解", "使用新方案覆盖当前任务及各成员的模型分配？", confirm="重新拆解"),
                                 lambda yes: self.submit(True) if yes else None)
        else:
            self.submit(name == "plan-group")

    @work(group="submit")
    async def submit(self, plan):
        if self.working:
            return
        title = self.query_one("#group-title").value.strip()
        amount = self.query_one("#group-concurrency").value
        budget = self.query_one("#group-budget").value
        raw = self.query_one("#group-spec").text
        if not title or amount not in ("1", "2", "3", "4") or budget not in list("0123456"):
            self.notify("请填写目标、并发数 1 至 4 和组重试上限 0 至 6")
            return
        body = dict(title=title, concurrency=int(amount), max_retries=int(budget),
                    auto_retry=self.query_one("#auto-retry").value,
                    test_profile=self.app.test_profile, max_reworks=self.app.max_reworks)
        if self.routing.get("audit"):
            body["audit_model"] = self.routing["audit"]
        if self.routing.get("review"):
            body["review_model"] = self.routing["review"]
        if plan:
            if self.routing.get("plan"):
                body["model"] = self.routing["plan"]
        else:
            try:
                if self.query_one("#defer-group").value:
                    body["deferred"] = True
                body["tasks"] = tasks_from_lines(raw)
            except ValueError as error:
                self.notify(str(error))
                return
            for task in body["tasks"]:
                if model := self.routing.get(("member", task["id"])):
                    task["model"] = model
        path = "parallel/plan" if plan else "parallel"
        key = (path, repr(body))
        mid = self.preview["message_id"] if self.preview and not plan else self.app.outbox.setdefault(key, uuid4().hex)
        self.working = True
        for widget in self.query("Input, TextArea, Button, Checkbox"):
            if widget.id != "back":
                widget.disabled = True
        label = self.query_one("#plan-status")
        label.update("正在拆解目标…" if plan else "正在启动任务组…")
        result = await self.app.request(path, {"message_id": mid, **body})
        self.working = False
        for widget in self.query("Input, TextArea, Button, Checkbox"):
            widget.disabled = False
        self.query_one("#evidence").disabled = not (self.preview or (plan and result))
        if not result:
            label.update("请求失败，已保留草稿，可重试。")
            return
        self.app.outbox.pop(key, None)
        if plan:
            self.preview = result
            self.routing = {k: m for k, m in self.routing.items() if isinstance(k, str)}
            for task in result["tasks"]:
                if task.get("model"):
                    self.routing[("member", task["id"])] = task["model"]
            self.show_models()
            field = self.query_one("#group-spec")
            field.text = spec_lines(result["tasks"])
            field.focus()
            label.update(plain(f"{result['model']} 拆解 · {len(result.get('evidence', []))} 段依据 · 仅预览"))
        else:
            self.dismiss(result)


class SplitTask(ModalScreen):
    """Proposing and editing a replacement graph never starts its members."""
    BINDINGS = [("escape", "dismiss", "返回")]
    DEFAULT_CSS = """
    SplitTask #split-spec {height:1fr; background:#12221f;}
    SplitTask #split-caption {color:#a7e6c4;}
    """

    def __init__(self, proposal, member, endpoint, reserved):
        super().__init__()
        self.proposal, self.member, self.endpoint = proposal, member, endpoint
        self.reserved = reserved
        self.models = {t["id"]: t["model"] for t in proposal["tasks"] if "model" in t}

    def compose(self):
        p = self.proposal
        with Vertical(classes="popup"):
            yield Static(plain(f"拆解 {p['task']} · {p['planner_model']} · 预览 · 确认后占用一次重试"),
                         classes="heading", markup=False)
            with VerticalScroll():
                yield Static(plain(p["reason"]), markup=False)
                yield Static("", id="split-graph", markup=False)
            yield Static(f"每行一项，2 至 {p['max_tasks']} 项。示例 A: 目标  或  B[A]: 目标。", id="split-caption", markup=False)
            yield TextArea(spec_lines(p["tasks"]), id="split-spec", tab_behavior="focus")
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="back", compact=True)
                if p.get("previous_edits"):
                    yield Button("失败对照", id="split-proof", compact=True)
                yield Button("指定模型", id="split-model", compact=True)
                yield Button("确认拆解并启动", id="start-split", classes="accent", compact=True, disabled=True)

    def on_mount(self):
        self.draw()
        self.query_one("#split-spec").focus()

    def action_dismiss(self):
        self.dismiss()

    def on_text_area_changed(self):
        self.draw()

    def draw(self):
        self.tasks = []
        try:
            tasks = tasks_from_lines(self.query_one("#split-spec").text)
            if len(tasks) > self.proposal["max_tasks"]:
                raise ValueError("子任务数超出当前任务组的可用名额。")
            ids = {t["id"] for t in tasks}
            if len(ids) != len(tasks) or ids & self.reserved:
                raise ValueError("请使用组内从未使用过的子任务 ID。")
            for task in tasks:
                if task["id"] in self.models:
                    task["model"] = self.models[task["id"]]
            content = diagram([], tasks, {})
            leaves = [t["id"] for t in tasks if not any(t["id"] in d["depends_on"] for d in tasks)]
            parents = " + ".join(self.member["depends_on"]) or "独立启动"
            content.append(plain("首批继承   " + parents + "\n"), GRAY)
            if self.proposal["downstream"]:
                link = " + ".join(leaves) + " → " + ", ".join(self.proposal["downstream"])
                content.append(plain("后续依赖   " + link), MINT)
            self.tasks = tasks
        except ValueError as exc:
            content = Text(str(exc), RED)
        self.query_one("#split-graph").update(content)
        self.query_one("#start-split").disabled = not self.tasks
        self.query_one("#split-model").disabled = not self.tasks

    @work(group="split-model")
    async def assign(self, key):
        if not key:
            return
        models = await self.app.request("models")
        if models is None:
            return

        def selected(model):
            if model is not None:
                if model == ":":
                    self.models.pop(key, None)
                else:
                    self.models[key] = model
                self.draw()

        choices = [("沿用原分配", ":")] + model_choices(models, tools=True)
        self.app.push_screen(Picker("子任务编码模型", choices), selected)

    @work(group="split")
    async def on_button_pressed(self, event):
        event.stop()
        if event.button.id == "back":
            self.dismiss()
        elif event.button.id == "split-proof":
            text = Text("以下为旧工作树的局部片段。子任务只继承原有前置成果。\n\n", GRAY)
            for source in self.proposal["previous_edits"]:
                text.append(plain(f"{source['path']}:{source['line']}\n"), MINT)
                text.append("原始片段\n", GRAY)
                text.append(plain(source["baseline"] if source["baseline"] is not None else "（新增文件）"))
                text.append("\n失败版本\n", GOLD)
                text.append(plain(source["failed"]) + "\n\n")
            self.app.push_screen(Details("失败编辑对照", text))
        elif event.button.id == "split-model":
            options = [(t["id"] + "   " + t["text"][:50], t["id"]) for t in self.tasks]
            self.app.push_screen(Picker("指定子任务模型", options), self.assign)
        elif event.button.id == "start-split" and self.tasks:
            payload = {k: self.proposal[k] for k in ("task", "run_id", "decomposition_id")}
            for widget in self.query("Button, TextArea"):
                widget.disabled = True
            result = await self.app.request(self.endpoint + "/retry", payload | {"tasks": self.tasks})
            if result:
                self.dismiss(result)
            else:
                for widget in self.query("Button, TextArea"):
                    widget.disabled = False


class RetryMember(ModalScreen):
    BINDINGS = [("escape", "dismiss", "返回")]
    DEFAULT_CSS = """
    RetryMember #retry-text {height:1fr; background:#12221f;}
    RetryMember #retry-insight {max-height:4;}
    RetryMember #retry-model {max-width:20;}
    RetryMember #suggestions {height:1; margin:0 0 1 0;}
    """

    def __init__(self, task, group, path):
        super().__init__()
        self.member, self.remaining, self.endpoint = task, group["retries_left"], path
        self.reserved = {t["id"] for t in group["tasks"]} | set(group.get("retired_task_ids", []))
        self.saved = next((p for p in group.get("decomposition_previews", []) if p["run_id"] == task["run_id"]
                           and p["revision"] == group.get("revision")), None)
        self.model = task.get("model") or ""
        self.repair = None
        self.repair_ids = {}

    def compose(self):
        task = self.member
        info = task.get("analysis") or {}
        reason = info.get("summary") or task.get("error") or "复核未通过"
        if info.get("targets"):
            reason += "\n相关测试  " + "、".join(info["targets"])
        for finding in info.get("findings", []):
            reason += f"\n{finding['path']}:{finding['line']}   {finding['message']}"
        with Vertical(classes="popup"):
            yield Static(f"重新安排 {task['id']}   /   剩余 {self.remaining} 次  ·  编辑和测试将重新审批", classes="heading")
            with VerticalScroll(id="retry-insight"):
                yield Static(plain(reason), id="retry-reason", markup=False)
            with Horizontal(id="suggestions"):
                yield Button("预览修复", id="repair", compact=True)
                if task.get("can_decompose"):
                    yield Button("预览拆解", id="decompose", compact=True)
                    if self.saved:
                        yield Button("继续编辑上次方案", id="saved", compact=True)
            yield TextArea(task["text"], id="retry-text", tab_behavior="focus")
            yield Input(value=",".join(task["depends_on"]), placeholder="前置任务 ID，逗号分隔，不填写则独立执行", id="retry-deps")
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="back", compact=True)
                yield Button(Text("模型 " + plain(self.model or "自动")), id="retry-model", compact=True)
                yield Button("仅重试此任务", id="retry-task", compact=True, classes="accent")

    def action_dismiss(self):
        self.dismiss()

    def edit_split(self, proposal):
        def apply(result):
            if result:
                self.dismiss(result)

        self.app.push_screen(SplitTask(proposal, self.member, self.endpoint, self.reserved), apply)

    @work(group="repair", exclusive=True)
    async def propose(self, action, model=""):
        if model is None:
            return
        payload = dict(message_id=self.repair_ids.setdefault((action, model), uuid4().hex),
                       task=self.member["id"], run_id=self.member["run_id"])
        if model:
            payload["model"] = model
        button = self.query_one("#" + action)
        for widget in self.query("#suggestions Button, #retry-task"):
            widget.disabled = True
        original = button.label
        button.label = "生成中…"
        proposal = await self.app.request(self.endpoint + "/" + action, payload)
        for widget in self.query("#suggestions Button, #retry-task"):
            widget.disabled = False
        button.label = original
        if not proposal or self.app.screen is not self:
            return
        self.repair_ids.pop((action, model), None)
        if action == "decompose":
            self.edit_split(proposal)
            return

        def adopt(yes):
            if yes:
                self.repair = proposal["repair_id"]
                editor = self.query_one("#retry-text")
                editor.text = proposal["text"]
                self.query_one("#retry-deps").value = ",".join(proposal["depends_on"])
                editor.focus()
                self.notify("可继续编辑，确认后才会重试")

        summary = proposal["reason"] + "\n\n建议任务\n" + proposal["text"]
        summary += "\n\n前置  " + (", ".join(proposal["depends_on"]) or "独立")
        self.app.push_screen(Details("修复建议 · " + proposal["planner_model"], plain(summary),
                                     confirm="采用并编辑"), adopt)

    @work(group="retry")
    async def on_button_pressed(self, event):
        event.stop()
        if event.button.id == "back":
            self.dismiss()
        elif event.button.id == "saved":
            self.edit_split(self.saved)
        elif event.button.id in ("repair", "decompose"):
            action = event.button.id
            models = await self.app.request("models")
            if models and len(models) > 1:
                title = "生成拆解方案的模型" if action == "decompose" else "生成修复建议的模型"
                self.app.push_screen(Picker(title, model_choices(models)), lambda model: self.propose(action, model))
            elif models is not None:
                self.propose(action)
        elif event.button.id == "retry-model":
            models = await self.app.request("models")
            if models is not None:
                self.app.push_screen(Picker("重试编码模型", model_choices(models, tools=True)), self.choose)
        else:
            text = self.query_one("#retry-text").text.strip()
            if not text:
                self.notify("请填写任务")
                return
            deps = self.query_one("#retry-deps").value.split(",")
            payload = dict(task=self.member["id"], run_id=self.member["run_id"], model=self.model, text=text,
                           depends_on=[p.strip() for p in deps if p.strip()])
            if self.repair:
                payload["repair_id"] = self.repair
            event.button.disabled = True
            result = await self.app.request(self.endpoint + "/retry", payload)
            event.button.disabled = False
            if result:
                self.dismiss(result)

    def choose(self, model):
        if model is not None:
            self.model = model
            self.query_one("#retry-model").label = Text("模型 " + plain(model or "自动"))


def task_text(task):
    pending = "   待审批 " + task["pending"] if task.get("pending") else ""
    label = "整合运行" if "id" not in task else task["id"]
    if task.get("depends_on"):
        label += " ← " + ", ".join(task["depends_on"])
    if task.get("decomposed_from"):
        label += " · 拆自 " + task["decomposed_from"]
    if task.get("model"):
        label += " · " + task["model"]
    if task.get("can_retry"):
        label += " · R 重试"
    if task.get("history"):
        label += f" · 第 {task['attempt']} 次"
    verdict = {"pass": "通过复核", "changes_requested": "复核需修改"}.get(task["verdict"], "")
    text = Text(plain(f"{label}   ·   {status(task['state'])}   {verdict}{pending}"),
                RED if task.get("error") else GOLD if pending else MINT)
    if task.get("text"):
        brief = " ".join(task["text"].split())
        text.append("   " + plain(brief if len(brief) <= 120 else brief[:119] + "…"))
    if task.get("error"):
        text.append("\n  " + plain(task["error"]), RED)
    if strategy := task.get("strategy"):
        text.append(plain(f"\n  {strategy['cause']['label']} · {strategy['label']} · 连续 {strategy['streak']} 次"), GOLD)
    if task.get("files"):
        text.append("\n  " + plain("、".join(task["files"])), GRAY)
    return text.append("\n")


def event_title(event):
    kind, body = event["kind"], event["body"]
    if kind == "state" and body in {"waiting", "completed", "cancelled", "paused", "blocked", "unknown"}:
        return status(body)
    if kind == "plan":
        return next((p["title"] for p in body if p["state"] == "active"), None)
    if kind == "review_vote":
        return body["model"] + (" 通过" if body["verdict"] == "pass" else " 要求修改")
    if kind == "autonomy":
        return f"自主编排 · {body['from_model']} → {body['model']}"
    if kind == "restored":
        return "已核验回执并恢复"
    if kind == "review":
        return "复核通过" if body["verdict"] == "pass" else "复核需要修改"
    if kind == "test_result":
        return ("定向测试 " if body.get("scope") == "targeted" else "完整回归 ") + status(body["state"])
    if kind == "approval":
        if body.get("actor") == "watch" and body["allowed"]:
            return "值守自动批准"
        return "已批准" if body["allowed"] else "已拒绝"
    if kind == "isolated_change":
        return "已修改 " + "、".join(f["path"] for f in body["files"])
    return {"parallel_context": "前置与重试依据", "isolation": "已准备工作树", "published": "已回写"}.get(kind)


class Activity(Picker):
    """Refresh event cursors while preserving the text filter and highlighted receipt."""
    def __init__(self, group):
        super().__init__("任务时间线  /  最近 100 条 · 搜索任务或事件 · Enter 打开运行", [])
        self.group, self.cursors, self.records = group, {}, []

    async def update_events(self):
        sources = []
        members = self.group["tasks"] + [d["original"] for d in self.group.get("decompositions", [])]
        if self.group.get("integration"):
            members += [self.group["integration"]]
        for member in members:
            for n, item in enumerate([*member.get("history", []), member], 1):
                if item["run_id"]:
                    sources.append((f"{member.get('id', '整合')} · {n}", item))
        data = await asyncio.gather(*(self.app.request(
            f"runs/{item['run_id']}/events?after={self.cursors.get(item['run_id'], 0)}", quiet=True)
            for _, item in sources))
        for (label, item), events in zip(sources, data):
            rid = item["run_id"]
            for event in events or []:
                if event["seq"] <= self.cursors.get(rid, 0):
                    continue
                self.cursors[rid] = event["seq"]
                if title := event_title(event):
                    stamp = datetime.fromtimestamp(event["at"]).strftime("%m-%d %H:%M:%S")
                    self.records.append((event["at"], event["seq"], f"{stamp}   {label}   {title}", item))
        self.records.sort(reverse=True, key=lambda r: r[:2])
        del self.records[100:]
        self.rows = [(row[2], row[3]) for row in self.records]

    def on_mount(self):
        self.set_interval(3, self.refresh_events)

    @work(group="activity-refresh", exclusive=True)
    async def refresh_events(self):
        if self.app.screen is not self or self.group["state"] not in ("running", "waiting", "integrating", "paused"):
            return
        data = await self.app.request("parallel/" + self.group["id"], quiet=True)
        if not data:
            return
        self.group = data
        old = self.rows
        await self.update_events()
        if self.rows == old:
            return
        needle = self.query_one("#search").value.casefold()
        options = self.query_one("#choices")
        pos = options.highlighted
        chosen = self.matches[pos] if pos is not None and pos < len(self.matches) else None
        self.matches = [r for r in self.rows if needle in r[0].casefold()]
        options.clear_options().add_options([Text(plain(title)) for title, _ in self.matches])
        options.highlighted = self.matches.index(chosen) if chosen in self.matches else (0 if self.matches else None)


class ParallelBoard(ModalScreen):
    BINDINGS = [("escape", "dismiss", "返回"), ("d", "diff", "合并差异"), ("f5", "reload", "刷新"),
                ("a", "analysis", "失败策略"), ("w", "watch_panel", "自动值守"),
                ("g", "graph", "依赖图"), ("e", "revise", "调整"),
                ("r", "retry", "重试"), ("t", "activity", "时间线"), ("o", "goal", "开发目标")]

    def __init__(self, group):
        super().__init__()
        self.group = group
        self.path = "parallel/" + group["id"]

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("", id="group-heading", classes="heading", markup=False)
            yield Static("", id="group-info", markup=False)
            yield OptionList(id="group-tasks", markup=False)
            yield Static("", id="group-quality", markup=False)
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="back", compact=True)
                yield Button("D 合并差异", id="merge", compact=True, classes="accent")
                yield Button("恢复", id="resume-group", compact=True)
                yield Button("取消组", id="cancel-group", compact=True)
                yield Button("清理组", id="discard-group", compact=True)

    def on_mount(self):
        self.draw(self.group)
        self.query_one("#group-tasks").focus()
        self.set_interval(2, self.action_reload)

    def draw(self, group):
        self.group = group
        state = group["state"]
        title = " ".join(group["title"].split())
        self.query_one("#group-heading").update(plain(f"并行编码  /  {status(state)}  ·  {title}"))
        audit = " + " + group["audit_model"] if group.get("audit_model") else ""
        watch = group.get("watch")
        done = sum(t["state"] == "completed" and t["verdict"] == "pass" for t in group["tasks"])
        progress = f"{done}/{len(group['tasks'])} 已通过  ·  A 失败策略"
        if watch:
            progress += "   ·   W 值守  " + badge(watch)
            if watch["state"] == "attention" and watch.get("reason"):
                progress += "   " + watch["reason"][:40]
        self.query_one("#group-info").update(plain(
            f"v{group.get('revision', 1)} · "
            f"并发 {group['concurrency']} · {group['test_profile']} · 复核 {group.get('review_model') or '自动'}{audit} · "
            f"自动重试{'开' if group.get('auto_retry') else '关'}\n"
            f"Enter 打开 · G 依赖图 · E 调整 · O 目标 · T 时间线 · R 重试 · 剩余 {group.get('retries_left', 0)} 次\n{progress}"))
        self.members = group["tasks"] + ([group["integration"]] if group["integration"] else [])
        listing = self.query_one("#group-tasks")
        current = listing.highlighted or 0
        listing.clear_options().add_options([task_text(row) for row in self.members])
        listing.highlighted = current
        self.query_one("#group-quality").update(quality_text(group["quality"]))
        self.query_one("#merge").disabled = not (
            state == "ready_to_merge" or (group["integration"] and state != "discarded"))
        self.query_one("#resume-group").label = "立即启动" if group.get("deferred") and state == "paused" else "恢复"
        self.query_one("#resume-group").disabled = state not in ("paused", "running", "waiting", "integrating")
        self.query_one("#cancel-group").disabled = state not in (
            "running", "waiting", "paused", "ready_to_merge", "integrating")
        self.query_one("#discard-group").disabled = state not in (
            "reviewed", "published", "blocked", "cancelled", "ready_to_merge")

    @work(exclusive=True, group="board")
    async def action_reload(self):
        if self.app.screen is self:
            data = await self.app.request(self.path, quiet=True)
            if data and data != self.group:
                self.draw(data)

    def action_dismiss(self):
        self.dismiss()

    def on_option_list_option_selected(self, event):
        event.stop()
        item = self.members[event.option_index]
        if item["run_id"]:
            self.dismiss(item)
        else:
            self.notify("任务尚未启动，请查看依赖状态")

    def action_graph(self):
        self.app.push_screen(TaskGraph(self.group, False))

    def action_revise(self):
        if not self.group.get("can_revise"):
            self.notify("当前分组不支持调整。")
            return
        self.app.push_screen(TaskGraph(self.group, True), lambda data: self.draw(data) if data else None)

    def action_goal(self):
        self.app.push_screen(Details("完整开发目标", plain(self.group["title"])))

    def action_retry(self):
        index = self.query_one("#group-tasks").highlighted
        if index is None or not (task := self.members[index]).get("can_retry"):
            self.notify("请选择可重试的失败成员。未知回执需先核对。")
            return
        self.app.push_screen(RetryMember(task, self.group, self.path),
                             lambda data: self.draw(data) if data else None)

    def action_analysis(self):
        index = self.query_one("#group-tasks").highlighted
        detail = strategy_text(self.members[index]) if index is not None else None
        if detail:
            self.app.push_screen(Details("失败依据与策略", detail))
        else:
            self.notify("所选成员没有失败记录。")

    def action_watch_panel(self):
        if self.group.get("watch"):
            self.app.push_screen(WatchPanel(self.group), lambda data: self.draw(data) if data else None)

    @work(exclusive=True, group="activity")
    async def action_activity(self):
        view = Activity(self.group)
        await view.update_events()
        view.matches = view.rows
        self.app.push_screen(view, self.open_run)

    def open_run(self, item):
        if item:
            self.dismiss(item)

    @work(group="group-command")
    async def command(self, name, payload=None):
        result = await self.app.request(self.path + "/" + name, payload or {})
        if result:
            self.draw(result)

    @work(group="group-detail")
    async def action_diff(self):
        if self.query_one("#merge").disabled:
            self.notify("全部子任务通过复核且有修改后可合并")
            return
        info = await self.app.request(self.path + "/diff")
        if info is not None:
            self.app.push_screen(MergePreview(info, self.group["state"] == "ready_to_merge", self.path),
                                 self.open_run)

    def on_button_pressed(self, event):
        event.stop()
        name = event.button.id.split("-")[0]
        if name == "back":
            self.dismiss()
        elif name == "merge":
            self.action_diff()
        elif name == "resume":
            self.command(name)
        else:
            title = "清理整组副本" if name == "discard" else "取消任务组"
            warning = ("整合与子任务副本会被删除，未回写的修改将丢失。" if name == "discard"
                       else "组内待执行的任务将停止，已写入的文件会保留。")
            self.app.push_screen(Details(title, plain(self.group["title"]) + "\n\n" + warning, confirm=title),
                                 lambda yes: self.command(name) if yes else None)
