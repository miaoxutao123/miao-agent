"""Read-only task history and an editable, version-bound dependency preview."""
from datetime import datetime
import re
from uuid import uuid4

from rich.text import Text
from textual import work
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, SelectionList, Static, TextArea

from .tui_monitor import automation_text, strategy_text
from .tui_team import model_label
from .tui_comparison import Ranking, budget
from .tui_views import Details, GOLD, GRAY, MINT, Picker, RED, plain, status


def quality_history(data):
    rows = data["runs"]
    if not rows:
        return Text("暂无已结束的编码任务。")
    result = Text(f"最近 {data.get('size', len(rows))} 次，匹配 {len(rows)} 次，按完成时间排列   ✓ 通过   × 未通过   · 无记录\n\n", GRAY)
    signals = [("首次", "first_passed"), ("全量", "full_passed"), ("复核", "review_passed")]
    for name, key in signals:
        result.append(name + "  ")
        for run in rows:
            flag = run[key]
            result.append("·" if flag is None else "✓" if flag else "×", GRAY if flag is None else MINT if flag else RED)
        count = sum(row[key] is not None for row in rows)
        passed = sum(row[key] is True for row in rows)
        summary = f"  {passed}/{count} 通过  {passed / count:.0%}" if count else "  —"
        result.append(summary + "\n", GRAY)
    tokens = [row["total_tokens"] for row in rows if row["total_tokens"] is not None]
    if tokens:
        result.append(f"已计量 {sum(tokens):,} tokens · {len(tokens)} 条\n", GRAY)
    result.append("\n")
    for item in reversed(rows):
        when = datetime.fromtimestamp(item["at"]).strftime("%m-%d %H:%M")
        model = " + ".join(item["models"]) or item["selector"]
        if item.get("test_profile"):
            model += " · " + item["test_profile"]
        result.append(plain(f"{when}  {item['run_id'][:10]}  {status(item['state'])}  {model}\n"), MINT)
        for name, key in signals:
            if item[key] is not None:
                result.append(name + ("通过   " if item[key] else "未通过   "), MINT if item[key] else RED)
        if item["reworked"]:
            result.append("已返工", GOLD)
        result.append("\n")
        for key, unit in (("elapsed_s", "秒"), ("total_tokens", "tokens"), ("cost_micros", "微单位")):
            result.append(f"{item[key] if item[key] is not None else '—'} {unit}   ", GRAY)
        result.append("\n\n")
    return result


class Contest(ModalScreen):
    DEFAULT_CSS = """
    Contest #limits {height:3;}
    Contest #limits Input {width:1fr;}
    """
    LIMITS = {"limit": "候选上限 · 默认 4", "max_calls": "调用上限", "max_tokens": "Token 上限"}
    BINDINGS = [("escape", "dismiss", "返回")]
    REASONS = {"verified": "已验证", "equivalent": "语法树一致", "semantic_duplicate": "语法树一致", "incomplete": "证据不完整", "duplicate": "补丁重复",
               "review_rejected": "复核未通过", "review_missing": "缺少复核", "unapproved": "未经批准",
               "test_failed": "测试失败", "test_missing": "缺少测试", "no_files": "无修改"}

    def __init__(self, samples):
        super().__init__()
        self.samples = samples

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("对比隔离方案 · 用空格选择 2 至 6 项", classes="heading")
            yield Static("需原任务、测试预设和基线一致。只比较回执，不执行回写。")
            items = []
            for row in reversed(self.samples):
                label = " + ".join(row["models"]) or row["selector"]
                when = datetime.fromtimestamp(row["at"]).strftime("%m-%d %H:%M")
                items.append((Text(plain(f"{row['run_id'][:10]}   {label} · {row['test_profile']}   {when}")), row["run_id"]))
            yield SelectionList(*items, id="candidates")
            yield Static("上限可选，仅用于本次追加建议，不会启动推理或修改项目配额。")
            with Horizontal(id="limits"):
                for key, title in self.LIMITS.items():
                    yield Input(id=key, placeholder=title, tooltip=title, restrict=r"[0-9]*", max_length=15)
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="back", compact=True)
                yield Button("比较候选", id="rank", compact=True, classes="accent", disabled=True)

    def action_dismiss(self):
        self.dismiss()

    def on_selection_list_selected_changed(self):
        self.query_one("#rank").disabled = not 2 <= len(self.query_one("#candidates").selected) <= 6

    @work(group="compare")
    async def on_button_pressed(self, event):
        event.stop()
        if event.button.id == "back":
            self.dismiss()
            return
        caps = {key: int(value) for key in self.LIMITS if (value := self.query_one("#" + key).value)}
        if not 2 <= caps.get("limit", 4) <= 6:
            self.notify("候选上限需在 2 至 6 之间。")
            self.query_one("#limit").focus()
            return
        event.button.disabled = True
        payload = {"runs": self.query_one("#candidates").selected}
        if caps:
            payload["budget"] = caps
        result = await self.app.request("quality/contest", payload)
        self.on_selection_list_selected_changed()
        if not result:
            return
        head = "建议查看 " + result["selected"][:10] if result["selected"] else "没有符合条件的方案"
        body = Text(f"{head}   {result['distinct']} 份不同补丁   {result['duplicates']} 份重复\n", MINT)
        body.append_text(budget(result))
        for r in result["ranked"]:
            reason = self.REASONS.get(r["reason"], r["reason"])
            body.append(plain(f"\n#{r['rank']}   {r['id'][:10]}   {r['model']}   {reason}\n"), GOLD)
            test = {"pass": "通过", "fail": "失败"}.get(r["test"], "未知")
            review = {"pass": "通过", "changes_requested": "需修改"}.get(r["review"], "未知")
            lines = r["changed_lines"] if r["changed_lines"] is not None else "—"
            body.append(f"{lines} 行改动 · 测试 {test} · 复核 {review}")
            if r["duplicate_of"]:
                body.append(" · 与 " + r["duplicate_of"][:10] + " 字节相同")
            elif r.get("semantic_of"):
                body.append(" · 与 " + r["semantic_of"][:10] + " 语法树一致")
            body.append("\n")
        self.app.push_screen(Ranking(body, result["ranked"]))


class QualityHistory(Details):
    def __init__(self, data):
        self.data = data
        self.candidates = [r for r in data["runs"] if r.get("comparable")]
        self.model_name = self.profile_name = ""
        super().__init__("项目质量趋势", quality_history(data))

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("项目质量趋势 · 使用 Tab 切换到筛选框", classes="heading")
            yield Input(id="quality-filter", placeholder="筛选模型、状态、运行编号或返工")
            with VerticalScroll(id="details-pane"):
                yield Static(self.content, id="details", markup=False)
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="back", compact=True)
                yield Button("全部模型", id="history-model", compact=True)
                yield Button("全部预设", id="history-profile", compact=True)
                if len(self.candidates) >= 2:
                    yield Button("对比方案", id="compare", compact=True)

    def select(self, key):
        if key == "back":
            return super().select(key)
        if key == "compare":
            self.app.push_screen(Contest(self.candidates))
            return
        models = key == "history-model"
        values = {m for r in self.data["runs"] for m in r["models"]} if models else {
            r["test_profile"] for r in self.data["runs"] if r.get("test_profile")}
        initial = "全部模型" if models else "全部预设"

        def filter_by(value):
            if value is not None:
                if models:
                    self.model_name = value
                else:
                    self.profile_name = value
                self.query_one("#" + key).label = Text(value or initial)
                self.update_rows()

        options = [(initial, "")] + [(name, name) for name in sorted(values)]
        self.app.push_screen(Picker("选择实际模型" if models else "选择测试预设", options), filter_by)

    def on_input_changed(self):
        self.update_rows()

    def update_rows(self):
        needle = self.query_one("#quality-filter").value.casefold().strip()
        rows = []
        for item in self.data["runs"]:
            if self.model_name and self.model_name not in item["models"]:
                continue
            if self.profile_name and item.get("test_profile") != self.profile_name:
                continue
            terms = [item["run_id"], status(item["state"]), *item["models"], item.get("test_profile") or ""]
            if item["reworked"]:
                terms.append("已返工")
            if needle in " ".join(terms).casefold():
                rows.append(item)
        self.query_one("#details").update(quality_history({"runs": rows, "size": len(self.data["runs"])}) if rows else "没有匹配记录")
        self.query_one("#details-pane").scroll_home(animate=False)


def changes(group):
    text = automation_text(group.get("automations", []), group.get("verifications", []))
    for revision in group.get("amendments", []):
        text.append(f"编排版本 {revision['revision']}\n", MINT)
        for task in revision.get("add", []):
            text.append(plain(f"新增 {task['id']}   {task['text']}\n"))
        for key, deps in revision.get("dependencies", {}).items():
            text.append(plain(f"{key} ← {' + '.join(deps) or '独立'}\n"))
            if key in revision.get("before", {}):
                text.append(plain("  原前置   " + (" + ".join(revision["before"][key]) or "独立启动") + "\n"), GRAY)
        text.append("\n")
    confirmed = {d["decomposition_id"]: d for d in group.get("decompositions", [])}
    pending = [p for p in group.get("decomposition_previews", []) if p["decomposition_id"] not in confirmed]
    for item in [*confirmed.values(), *pending]:
        original = item.get("original")
        label = original["id"] + " · 已拆解" if original else item["task"] + " · 仅预览"
        text.append(plain(f"{label} · {item['planner_model']} · 版本 {item['revision']}\n"), GOLD)
        if original and (prior := strategy_text(original)):
            text.append_text(prior)
            text.append("\n")
        if summary := ((original or item).get("analysis") or {}).get("summary"):
            text.append(plain(summary + "\n"), GRAY)
        text.append(plain(item["reason"] + "\n"))
        for part in item["tasks"]:
            deps = " ← " + " + ".join(part["depends_on"]) if part["depends_on"] else ""
            text.append(plain(f"  {part['id']}{deps}   {part['text']}\n"))
        if item["downstream"]:
            text.append(plain("后续任务  " + ", ".join(item["downstream"]) + "\n"), MINT)
        text.append("\n")
    adopted = {h.get("repair_id") for t in group["tasks"] for h in t.get("history", [])}
    for repair in group.get("repairs", []):
        state = "已用于重试" if repair["repair_id"] in adopted else "仅预览"
        text.append(plain(f"{repair['task']} · 修复建议 · {repair['planner_model']} · {repair['repair_id'][:8]} · {state}\n"), GOLD)
        if summary := (repair.get("analysis") or {}).get("summary"):
            text.append(plain(summary + "\n"), GRAY)
        text.append(plain(repair["reason"] + "\n" + repair["text"] + "\n"))
        text.append(plain("前置  " + (" + ".join(repair["depends_on"]) or "独立") + "\n\n"), GRAY)
    return text or Text("暂无调整记录。")


def parse_revision(tasks, draft):
    """A line without a colon changes only the prerequisites of a queued task."""
    known = {row["id"]: row for row in tasks}
    additions, dependencies = [], {}
    for line in draft.splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"([a-zA-Z0-9_-]{1,32})(?:\[([^\]]*)\])?(?:\s*[:：]\s*(.*))?", line.strip())
        if not match:
            raise ValueError("请使用 C[A,B]: 目标 追加任务，或使用 B[A] 调整依赖。")
        key, uses, text = match.groups()
        deps = [v.strip() for v in uses.split(",")] if uses else []
        if key in known:
            if not known[key].get("can_rewire") or text is not None or uses is None:
                raise ValueError(f"{key} 已存在，仅能调整尚未开始任务的前置关系。")
            if key in dependencies:
                raise ValueError(f"{key} 出现多次。")
            dependencies[key] = deps
        else:
            if not text:
                raise ValueError(f"请填写 {key} 的目标。")
            additions.append({"id": key, "text": text, "depends_on": deps})
    if len(tasks) + len(additions) > 6:
        raise ValueError("上限为 6 项任务。")
    if len({item["id"] for item in additions}) != len(additions):
        raise ValueError("新增任务的 ID 不能重复。")
    return additions, dependencies


def diagram(tasks, additions, dependencies):
    rows = {t["id"]: t | {"depends_on": dependencies.get(t["id"], t["depends_on"])}
            for t in [*tasks, *additions]}
    text, done, level = Text(), set(), 0
    while len(done) < len(rows):
        layer = [t for key, t in rows.items() if key not in done and set(t["depends_on"]) <= done]
        if not layer:
            raise ValueError("存在循环依赖或引用了不存在的任务。")
        level += 1
        text.append(f"第 {level} 层\n", MINT)
        for task in layer:
            key = task["id"]
            parents = " + ".join(task["depends_on"])
            path = f"{parents} → {key}" if parents else key
            phase = status(task["state"]) if "state" in task else "新增"
            text.append(plain(f"  {path}   ·   {phase}   {task.get('model') or ''}\n"),
                        GOLD if key in dependencies or phase in ("待审批", "新增") else "")
            done.add(key)
    return text


class Edges(ModalScreen):
    BINDINGS = [("escape", "dismiss", "返回")]

    def __init__(self, target, tasks, parents):
        super().__init__()
        self.target, self.tasks, self.parents = target, tasks, parents

    def compose(self):
        with Vertical(classes="popup"):
            yield Static(f"{self.target} 的前置 · 空格切换 · Tab 到应用", classes="heading")
            choices = [(Text(plain(t["id"] + "    " + t["text"].splitlines()[0][:52])),
                        t["id"], t["id"] in self.parents) for t in self.tasks if t["id"] != self.target]
            yield SelectionList(*choices, id="parents")
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="back", compact=True)
                yield Button("应用到草稿", id="set-edges", classes="accent", compact=True)

    def action_dismiss(self):
        self.dismiss()

    def on_button_pressed(self, event):
        event.stop()
        self.dismiss(self.query_one("#parents").selected if event.button.id == "set-edges" else None)


class TaskGraph(ModalScreen):
    BINDINGS = [("escape", "dismiss", "返回"), ("f5", "reload", "刷新")]
    DEFAULT_CSS = """
    TaskGraph #adjust {height:1fr; background:#12221f;}
    TaskGraph #dag-help {color:#a7e6c4;}
    """

    def __init__(self, group, edit):
        super().__init__()
        self.group, self.edit = group, edit
        self.endpoint = "parallel/" + group["id"]
        self.models = {}
        self.message = uuid4().hex
        self.stale = False
        self.submitting = False

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("", classes="heading", id="dag-title", markup=False)
            with VerticalScroll(id="dag-scroll"):
                yield Static("", id="dag", markup=False)
            if self.edit:
                yield Static("每行一项。C[A,B]: 新目标  追加任务。B[C] 改前置，B[] 清空。", id="dag-help", markup=False)
                yield TextArea(id="adjust", tab_behavior="focus", soft_wrap=True)
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="back", compact=True)
                if self.edit:
                    yield Button("选前置", id="edges", compact=True)
                    yield Button("指定模型", id="assign", compact=True)
                    yield Button("确认调整", id="apply-revision", compact=True, classes="accent")
                yield Button("编排与修复记录", id="group-log", compact=True)

    def on_mount(self):
        self.draw()
        self.query_one("#adjust" if self.edit else "#dag-scroll").focus()
        self.set_interval(2, self.action_reload)

    def action_dismiss(self):
        self.dismiss()

    def draw(self):
        label = "预览调整" if self.edit else "实时依赖图"
        self.query_one("#dag-title").update(f"{label} · 版本 {self.group.get('revision', 1)} · F5 刷新")
        self.additions, self.dependencies = [], {}
        ready = False
        try:
            if self.edit:
                if self.stale:
                    raise ValueError("编排已更新，请退出后重新打开。")
                self.additions, self.dependencies = parse_revision(self.group["tasks"], self.query_one("#adjust").text)
                for task in self.additions:
                    if model := self.models.get(task["id"]):
                        task["model"] = model
            chart = diagram(self.group["tasks"], self.additions, self.dependencies)
            ready = bool(self.additions or self.dependencies)
        except ValueError as exc:
            chart = Text(str(exc), RED)
        self.query_one("#dag").update(chart)
        if self.edit:
            self.query_one("#apply-revision").disabled = not ready or self.submitting
            self.query_one("#assign").disabled = not self.additions or self.submitting
            self.query_one("#edges").disabled = self.stale or self.submitting

    def edit_edges(self):
        try:
            added, deps = parse_revision(self.group["tasks"], self.query_one("#adjust").text)
        except ValueError as exc:
            self.notify(str(exc))
            return
        tasks = self.group["tasks"] + added
        rows = [(t["id"] + "   " + t["text"][:60], t) for t in tasks if t.get("can_rewire") or t in added]
        if not rows:
            self.notify("先在草稿中追加一个新任务。")
            return

        def choose(task):
            if not task:
                return
            target = task["id"]

            def apply(selected):
                if selected is None:
                    return
                field = self.query_one("#adjust")
                line = target + "[" + ",".join(selected) + "]"
                if task in added:
                    line += ": " + task["text"]
                lines = field.text.splitlines()
                for i, item in enumerate(lines):
                    if re.match(r"\s*" + re.escape(target) + r"(?=\[|\s*[:：])", item):
                        lines[i] = line
                        break
                else:
                    lines.append(line)
                field.text = "\n".join(lines)
                field.focus()

            self.app.push_screen(Edges(target, tasks, deps.get(target, task["depends_on"])), apply)

        self.app.push_screen(Picker("选择待调整的任务", rows), choose)

    def on_text_area_changed(self):
        self.message = uuid4().hex
        self.draw()

    @work(group="dag-refresh", exclusive=True)
    async def action_reload(self):
        if self.app.screen is not self or self.submitting:
            return
        data = await self.app.request(self.endpoint, quiet=True)
        if not data or data == self.group or self.submitting:
            return
        if self.edit and (not data.get("can_revise") or data["revision"] != self.group["revision"]):
            self.stale = True
        else:
            self.group = data
        self.draw()

    @work(group="dag-model")
    async def choose_member(self, key):
        if not key:
            return
        models = await self.app.request("models")
        if models is None:
            return
        rows = [("自动路由", "")]
        rows.extend((model_label(name, meta), name) for name, meta in models.items() if meta["tools"])

        def assign(name):
            if name is not None:
                self.models[key] = name
                self.message = uuid4().hex
                self.draw()

        self.app.push_screen(Picker("指定追加任务的编码模型", rows), assign)

    @work(group="dag-submit")
    async def on_button_pressed(self, event):
        event.stop()
        key = event.button.id
        if key == "back":
            self.dismiss()
        elif key == "group-log":
            self.app.push_screen(Details("编排与修复记录", changes(self.group)))
        elif key == "edges":
            self.edit_edges()
        elif key == "assign":
            rows = [(t["id"] + "   " + t["text"][:60], t["id"]) for t in self.additions]
            self.app.push_screen(Picker("选择新增任务", rows), self.choose_member)
        elif key == "apply-revision" and not self.submitting:
            self.submitting = True
            payload = {"message_id": self.message, "revision": self.group["revision"],
                       "add": self.additions, "dependencies": self.dependencies}
            event.button.disabled = True
            result = await self.app.request(self.endpoint + "/revise", payload)
            self.submitting = False
            if result:
                self.dismiss(result)
            else:
                self.draw()
