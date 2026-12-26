"""Inspect the selected run and choose a one-shot policy for the next message."""
from datetime import datetime

from rich.text import Text
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Static

from .tui_views import (Details, GOLD, GRAY, MINT, RED, coding_recovery, model_role, plain,
                        plugin_scope, project_usage, source_history, status, variable_scope)


MODES = {"single": "单人", "team": "团队", "code": "编码", "isolated": "隔离"}
AUTO_STATES = {"active": "生效中", "stopped": "已停止", "expired": "已到期",
               "exhausted": "已用完", "ended": "已结束"}


def auto_badge(auto):
    name = "智能监督" if auto.get("mode") == "smart" else "Auto"
    phase = "本机评估中" if auto.get("judging") else AUTO_STATES[auto["state"]]
    return f"{name} {phase} {auto['used']}/{auto['limit']}"


def pending_decision(view):
    """Only display an escalation alongside its own pending operation."""
    pending = view.get("pending")
    if view.get("state") == "waiting" and pending and view.get("auto"):
        for entry in reversed(view["auto"]["history"]):
            if (not entry["allowed"] and entry["operation_id"] == pending["id"]
                    and entry["fingerprint"] == pending["fingerprint"]):
                return entry


def escalation(view):
    entry = pending_decision(view)
    return plain(entry["reason"]) if entry else ""


ROUTE_FACTORS = {"engineering":"工程步骤", "multi_file":"多文件", "interface":"调用或接口",
                 "mapping":"字段或参数对应", "units":"单位换算", "boundary":"分支或边界",
                 "arithmetic":"数值计算", "evidence":"证据冲突", "first_vote":"首审未通过"}


def judge_text(judge, *, codes=False):
    result = Text()
    intent, risk = judge.get("intent", "—"), judge.get("risk", "—")
    if not codes:
        intent = {"match":"符合任务", "unclear":"意图待核对", "other":"与任务无关"}.get(intent, intent)
        risk = {"low":"低风险", "high":"高风险", "unclear":"风险待核对"}.get(risk, risk)
    result.append(plain(f"  {judge['model']} · {intent} / {risk}"))
    if route := judge.get("routing"):
        source = {"risk":"按风险分流", "always":"逐次复核", "local":"仅本机"}[route["policy"]]
        target = {"manual":"人工确认", "strong":"强模型复核", "local":"本机核对"}[route["target"]]
        result.append(f"\n  {source} → {target}", MINT)
        if route["factors"]:
            result.append(" · " + plain("、".join(ROUTE_FACTORS.get(k, k) for k in route["factors"])), GRAY)
    if prediction := judge.get("prediction"):
        verdict = "一致" if prediction["agrees"] else "未确认一致"
        basis = "（整数等价）" if prediction.get("basis") == "integer_equivalence" else ""
        result.append(f"\n  本机独立预测 · {verdict}{basis}", GRAY)
    if signals := judge.get("signals"):
        result.append("\n  风险信号  " + plain("、".join(signals)), GOLD)
    if original := judge.get("model_reason"):
        result.append("\n  模型原判断  " + plain(original), GRAY)
    for check in judge.get("checks", []):
        label = "通过" if check["passed"] else "未通过" if check["count"] else "无法核验"
        result.append(plain(f"\n  {check['kind']} · {check['path']} · {check['count']} 例 · {label}"),
                      MINT if check["passed"] else RED)
        if example := check.get("example"):
            result.append("\n    反例输入  " + plain(example["input"]))
            result.append("\n    预期结果  " + plain(example["expected"]), MINT)
            result.append("\n    实际结果  " + plain(example["actual"]), RED)
    if review := judge.get("review"):
        verdict = {"allow": "建议通过", "manual": "需确认", "unavailable": "不可用"}[review["verdict"]]
        result.append(plain(f"\n  强模型复核  {review['model']} · {verdict} · {review['reason']}"), GOLD)
        result.append("\n  请求  " + plain(review["request_id"][:12]), GRAY)
    return result


def topology_text(events, group):
    members = {}
    for event in events:
        data = event["body"]
        if event["kind"] == "team_plan":
            members = {m["agent"]: m | {"state": "queued"} for m in data["tasks"]}
        elif event["kind"] == "team_agent":
            members[data["agent"]] = data
    text = Text()
    if members:
        done = sum(m["state"] == "completed" for m in members.values())
        text.append(f"\n实时协作  ·  任务规划 → 成员 → 汇总答复  ·  {done}/{len(members)} 完成\n", "bold " + MINT)
        for n, (name, member) in enumerate(members.items(), 1):
            branch = "└" if n == len(members) else "├"
            text.append(plain(f" {branch} {name} · {member.get('model') or '自动路由'} · {status(member['state'])}"))
            text.append(plain("  " + member["task"] + "\n"), GRAY)
    if group:
        text.append("\n并行任务  ·  " + plain(group["title"]) + "\n", "bold " + MINT)
        for task in group["tasks"]:
            parent = " + ".join(task["depends_on"]) or "起点"
            step = task.get("pending") or task.get("verdict") or task["state"]
            text.append(plain(f"  {parent} → {task['id']} · {task.get('model') or '自动路由'} · {status(step)}\n"))
        if merge := group.get("integration"):
            text.append("  → 整合 · " + plain(status(merge["state"])) + "\n", GRAY)
    return text


def review_text(view, events, usage, group=None, manual=False):
    report = Text()
    current = pending_decision(view)
    if view.get("state") == "waiting" and (pending := view.get("pending")):
        report.append(plain(f"当前待审  {pending['body']['name']} · {pending['fingerprint'][:12]}"), "bold " + GOLD)
        report.append("  ·  F7 核对本次操作\n", GRAY)
        if pending["body"]["name"].startswith("mcp__"):
            report.append(plugin_scope(pending["body"]))
        elif pending["body"]["name"] == "variable_request":
            report.append(variable_scope(pending["body"]))
        elif pending["body"]["name"] == "create_landscape":
            report.append("本机 Qwen4 · 参数风景画  /  仅本次生成\n", GOLD)
            report.append("画面描述  " + plain(pending["body"]["arguments"].get("prompt")) + "\n")
        if current:
            report.append(plain(current["reason"]) + "\n")
            if current.get("judge"):
                report.append(judge_text(current["judge"])).append("\n")
    report.append(topology_text(events, group))
    report.append(source_history(events))
    recoveries = [event["body"] for event in events if event["kind"] == "coding_recovery"]
    if recoveries:
        report.append(f"\n编码恢复  ·  最近 {min(len(recoveries), 4)} / {len(recoveries)} 条\n", "bold " + MINT)
        for item in reversed(recoveries[-4:]):
            report.append(coding_recovery(item)).append("\n")
    if plan := view.get("plan"):
        report.append("\n任务步骤\n", "bold " + MINT)
        for step in plan:
            mark = {"completed": "✓", "active": "◆", "failed": "×"}.get(step["state"], "○")
            report.append(plain(f"  {mark} {status(step['state'])}  {step['title']}\n"))
    history = [r for r in (view.get("auto") or {}).get("history", []) if r is not current]
    if history:
        report.append("\n历史审批  ·  " + ("仅转人工" if manual else "最新在前") + "\n", "bold " + MINT)
        if manual and all(row["allowed"] for row in history):
            report.append("  没有转人工记录。\n", GRAY)
        for row in reversed(history):
            if manual and row["allowed"]:
                continue
            report.append("  代批  " if row["allowed"] else "  转人工  ", MINT if row["allowed"] else GOLD)
            report.append(plain(f"{row['name']} · {row['fingerprint'][:12]}  {row['reason']}\n"))
            if judge := row.get("judge"):
                report.append(judge_text(judge)).append("\n")
    if review := view.get("review"):
        report.append("\n交付复核  ·  " + ("通过" if review["verdict"] == "pass" else "需修改") + "\n", "bold " + MINT)
        for vote in review.get("votes") or [review]:
            report.append(plain(f"  {vote.get('model','')} · {vote['verdict']} · {vote['summary']}\n"))
    calls = {}
    for event in events:
        if event["kind"] in ("model", "team_model"):
            body = event["body"]
            receipt = body.get("usage") or {}
            total = receipt.get("total_tokens")
            incoming = receipt.get("input_tokens", receipt.get("prompt_tokens"))
            outgoing = receipt.get("output_tokens", receipt.get("completion_tokens"))
            if total is None and incoming is not None and outgoing is not None:
                total = incoming + outgoing
            calls.setdefault((body["model"], model_role(body)), []).append(total)
    if calls:
        report.append("\n本轮模型协作\n", "bold " + MINT)
        for (model, role), values in calls.items():
            measured = [n for n in values if n is not None]
            text = f"  {model} · {role} · {len(values)} 次"
            if measured:
                text += f" · {sum(measured):,} tokens"
            if len(measured) < len(values):
                text += f" · {len(values)-len(measured)} 次未计量"
            report.append(plain(text + "\n"))
    report.append("\n")
    report.append(project_usage(usage) if usage else "项目预算暂不可用")
    return report


def timestamp(at):
    return datetime.fromtimestamp(at).strftime("%H:%M:%S")


def project_summary(hub):
    info = Text()
    if git := hub.get("git"):
        branch = git["branch"] or "分离 HEAD"
        state = "有未提交改动" if git["dirty"] else "工作区干净"
        info.append(plain(f"\n当前分支    {branch}  ·  {git['head'][:10]}  ·  {state}"), MINT)
        for tree in git.get("worktrees", []):
            if not tree["current"]:
                info.append(plain(f"\n独立工作树  {tree['branch'] or '分离 HEAD'} · {tree['path']}"), GRAY)
    if dep := hub.get("dependency"):
        path = next((p["path"] for p in hub["recent"] if p["id"] == dep["id"]), "上游已移出最近项目")
        info.append(plain(f"\n上游项目    {path} · {dep['head'][:12]}"), GOLD)
        if latest := hub.get("dependency_status"):
            state = latest["state"]
            label = {"ready":"上游与固定版本一致", "changed":"上游提交已变化",
                     "dirty":"上游有未提交改动", "unavailable":"上游暂不可用"}[state]
            info.append(" · " + label, MINT if state=="ready" else RED)
            if latest["head"] and latest["head"] != dep["head"]:
                info.append(" · " + plain(latest["head"][:12]))
    if env := hub.get("environment"):
        values = [plain(t["name"]) + (" ✓" if t["available"] else " 未找到") for t in env]
        info.append("\n本机环境    " + "  ·  ".join(values), GRAY)
    if note := hub.get("instructions"):
        info.append(f"\n项目指令    {len(note)} 字  ·  Alt+I 查看本机独立任务指令", GOLD)
    others = [p for p in hub.get("recent", []) if not p["current"] and p.get("pending")]
    if others:
        info.append("\n其他项目    最近记录的待处理任务数", MINT)
        for row in others:
            last = datetime.fromtimestamp(row["observed_at"]).strftime("%m-%d %H:%M") if row.get("observed_at") else ""
            info.append(plain(f"\n  {row['pending']}  ·  {row['path']}  {last}"), GRAY)
    return info


def workspace_text(app, can_send, hub=None):
    view = app.run_view
    text = Text("主工作区    ", "bold " + MINT)
    text.append(app.workspace or "等待连接")
    if app.project_name:
        text.append("\n项目        " + app.project_name, GRAY)
    if hub:
        text.append(project_summary(hub))
    if view.get("state"):
        text.append("\n\n所选运行    ", "bold " + MINT)
        mode = view.get("mode", "single")
        text.append(plain(f"{MODES[mode]} · {status(view['state'])} · {view['id']}"))
        if mode == "isolated":
            copy = view.get("isolation") or {}
            if view.get("discarded"):
                text.append("\n副本已丢弃，文件与差异入口已切回主工作区。", GRAY)
            else:
                text.append("\n隔离副本    " + plain(copy.get("workspace", "暂无副本")), MINT)
                if copy.get("head"):
                    text.append("  ·  " + plain(copy["head"][:12]), GRAY)
                text.append("\n已回写主工作区。" if view.get("published") else "\n回写主工作区需要单独批准。", GOLD)
        if view.get("parallel"):
            text.append("\n并行组的值守授权由 Ctrl+G 管理。", GOLD)
        elif not view.get("auto"):
            text.append("\n需审批的操作交由你决定。", GRAY)
    if gate := view.get("engineering"):
        summary = {"planning":"规划中", "editing":"编辑中", "repair":"修复中", "passed":"已通过", "blocked":"已阻断"}
        text.append("\n\n自主工程    " + summary.get(gate["state"], gate["state"]), "bold " + MINT)
        text.append(f"  ·  编译 {len(gate['compiled'])} 个文件  ·  修复 {gate['repairs']} 次")
        text.append("  ·  完整检查" + ("通过" if gate["full_passed"] else "未通过"))
        for row in gate["interfaces"]:
            text.append(plain(f"\n{row['path']}  {row['before']} → {row['after']}"))
        if gate["callers"]:
            text.append("\n调用方    " + plain("、".join(gate["callers"])), GRAY)
        for row in gate["findings"]:
            text.append(plain(f"\n{row['path']}:{row['line']}  {row['message']}"), GOLD)
    if auto := view.get("auto"):
        text.append("\n\n本轮监督    " + auto_badge(auto), "bold " + GOLD)
        if auto.get("paths"):
            text.append("\n代批范围    " + plain("、".join(auto["paths"])))
        if auto["state"] == "active":
            text.append("  ·  截止 " + timestamp(auto["expires_at"]))
            text.append("\n停止仅影响后续审批，已派发的操作继续执行。", GRAY)
        elif auto.get("reason"):
            text.append("  ·  " + plain(auto["reason"]), GRAY)
    if can_send:
        text.append("\n\n下一条消息  ", "bold " + MINT)
        policy = "受监督 Auto" if app.next_auto else "手动审批"
        if app.next_auto == "smart":
            policy = "智能监督 · 本机 Qwen4"
        text.append(f"{MODES[app.next_mode]} · {policy}", GOLD if app.next_auto else "")
        if app.next_mode == "isolated":
            text.append("  ·  " + plain(app.test_profile))
            text.append("\nAlt+E 自主工程  " + ("已开" if app.next_engineering else "已关") +
                        "    ·    Alt+S 智能监督，限定路径", MINT)
            if app.next_paths:
                text.append("\n智能代批范围    " + plain("、".join(app.next_paths)))
            text.append("\n仅在下一轮的隔离副本生效，15 分钟内最多代批 3 次。"
                        "\n默认单文件。智能监督可限定至多 3 个已读、版本一致的文件。"
                        "\n新旧片段合计最多 4096 字节。测试和回写交给你决定。", GRAY)
        else:
            text.append("\n本地文件操作使用主工作区。按 F6 切换到隔离后可选受监督 Auto。", GRAY)
    if auto:
        text.append("\n\n审批记录    最新在前", "bold " + MINT)
        if not auto["history"]:
            text.append("\n尚无自动判断记录。", GRAY)
        for row in reversed(auto["history"]):
            text.append("\n" + timestamp(row["at"]) + "  ", GRAY)
            text.append("自动批准  " if row["allowed"] else "转为人工  ", MINT if row["allowed"] else GOLD)
            text.append(plain(row["name"] + "  " + "、".join(row["paths"])))
            if judge := row.get("judge"):
                text.append("\n").append(judge_text(judge, codes=True))
            text.append("\n  " + plain(row["reason"]))
            text.append(plain(f"\n  操作 {row['operation_id']}  ·  指纹 {row['fingerprint'][:12]}\n"), GRAY)
    return text


class Scope(ModalScreen):
    BINDINGS = [("escape", "dismiss", "取消")]

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("下一轮智能监督  /  本机 Qwen4", classes="heading")
            yield Static("输入 1 至 3 个相对路径，用英文逗号分隔。留空沿用单文件范围。\n"
                         "只允许隔离副本小改动，测试和回写仍需确认。按 Enter 开启，Esc 取消。")
            yield Input(placeholder="pricing.py, invoice.py", id="scope-paths")
            yield Static("", id="scope-error")

    def on_input_submitted(self, event):
        from .auto_approval import owner_paths
        try:
            paths = event.value.strip()
            self.dismiss(tuple(owner_paths("smart", [p.strip() for p in paths.split(",")])) if paths else ())
        except ValueError:
            self.query_one("#scope-error").update("请选择至多 3 个不同的普通源码或文档文件。")


class ReviewDesk(Details):
    """Watching a run is read-only until the user explicitly opens its current approval."""
    BINDINGS = [("f7", "inspect", "核对本次操作"), ("m", "manual", "仅转人工")]

    def __init__(self, rid, usage):
        super().__init__("审查工作台  /  本轮实时更新", Text())
        self.rid, self.usage = rid, usage
        self.group, self.manual = None, False

    def compose(self):
        with Vertical(classes="popup"):
            yield Static(self.heading, classes="heading")
            with VerticalScroll(id="details-pane"):
                yield Static(self.content, id="details", markup=False)
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="back", compact=True)
                yield Button("M 仅转人工", id="manual", compact=True)
                yield Button("F7 核对本次操作", id="inspect", compact=True, classes="accent")

    def on_mount(self):
        super().on_mount()
        self.draw()
        self.set_interval(.6, self.draw)
        self.set_interval(6, self.update_usage)
        if self.app.run_view.get("parallel"):
            self.run_worker(self.update_group())
            self.set_interval(2, self.update_group)

    async def update_usage(self):
        self.usage = await self.app.request("usage", quiet=True)

    async def update_group(self):
        view = self.app.run_view
        if view.get("id") == self.rid and (link := view.get("parallel")):
            self.group = await self.app.request("parallel/" + link["id"], quiet=True)

    def draw(self):
        view = self.app.run_view
        same = view.get("id") == self.rid
        self.query_one("#inspect").display = bool(same and view.get("state") == "waiting"
                                                and view.get("pending") and not view.get("cancel_requested"))
        self.query_one("#manual").display = bool(same and (view.get("auto") or {}).get("history"))
        body = self.query_one("#details", Static)
        current = (review_text(view, self.app.events, self.usage, self.group, self.manual)
                   if same else Text("当前运行已切换，请返回后重新打开。", GOLD))
        if current != body.content:
            body.update(current)

    def action_inspect(self):
        if self.app.run_view.get("id") == self.rid:
            self.app.action_review()

    def action_manual(self):
        self.manual = not self.manual
        self.query_one("#manual", Button).label = "M 查看全部" if self.manual else "M 仅转人工"
        self.draw()

    def select(self, key):
        if key == "manual":
            self.action_manual()
        elif key == "inspect":
            self.action_inspect()
        else:
            super().select(key)


class Workspace(ModalScreen):
    BINDINGS = [("escape", "back", "返回"), ("f6", "mode", "切换模式"),
                ("alt+a", "toggle", "下一轮审批"), ("s", "stop_auto", "停止代批"),
                ("alt+e", "engineering", "自主工程"), ("alt+s", "smart", "智能监督"),
                ("i", "inbox", "任务收件箱"), ("alt+i", "instructions", "项目指令"),
                ("r", "review_desk", "审查工作台"),
                ("f", "files", "文件"), ("d", "diff", "差异")]

    def compose(self):
        with Vertical(classes="popup"):
            yield Static(id="workspace-title", classes="heading")
            with VerticalScroll(id="workspace-scroll"):
                yield Static(id="workspace-info", markup=False)
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="back", compact=True)
                yield Button("F 文件", id="files", compact=True)
                yield Button("D 差异", id="diff", compact=True)
                yield Button("Alt+A 下一轮 Auto", id="auto-toggle", compact=True)
                yield Button("S 停止代批", id="auto-stop", compact=True, classes="accent")
                yield Button("I 收件箱", id="inbox", compact=True)

    def on_mount(self):
        self.hub = None
        self.draw()
        self.query_one("#workspace-scroll").focus()
        self.set_interval(1, self.draw)
        self.run_worker(self.load_hub())

    async def load_hub(self):
        self.hub = await self.app.request("workspace/hub", quiet=True)
        self.draw()

    async def action_review_desk(self):
        usage = await self.app.request("usage", quiet=True)
        self.app.push_screen(ReviewDesk(self.app.run_view.get("id"), usage))

    def action_instructions(self):
        note = (self.hub or {}).get("instructions")
        if note:
            self.app.push_screen(Details("项目指令  /  后续本机独立任务", Text(plain(note))))
        else:
            self.notify("尚未设置项目指令，请在 App 项目设置中编辑。")

    def draw(self):
        view = self.app.run_view
        self.rid = view.get("id")
        can_send = not self.app.home.query_one("#send").disabled
        hint = "F6 切换消息模式" if can_send else "↑ ↓ 滚动查看"
        self.query_one("#workspace-title", Static).update("工作区  /  受监督 Auto    ·    R 审查工作台    ·    " + hint)
        info = self.query_one("#workspace-info", Static)
        content = workspace_text(self.app, can_send, self.hub)
        if content != info.content:
            info.update(content)
        self.copy = view.get("mode") == "isolated" and not view.get("discarded")
        self.query_one("#diff", Button).label = "D 副本差异" if self.copy else "D Git 差异"
        toggle = self.query_one("#auto-toggle", Button)
        toggle.label = "Alt+A 恢复手动" if self.app.next_auto else "Alt+A 下一轮 Auto"
        toggle.display = self.app.next_mode == "isolated" and can_send
        self.query_one("#auto-stop").display = (view.get("auto") or {}).get("state") == "active"

    def on_button_pressed(self, event):
        event.stop()
        action = {"auto-stop": "stop_auto", "auto-toggle": "toggle"}.get(event.button.id, event.button.id)
        getattr(self, "action_" + action)()

    def action_back(self):
        self.dismiss()

    def action_mode(self):
        if not self.app.home.query_one("#send").disabled:
            self.app.action_toggle_team()
            self.draw()

    def action_toggle(self):
        self.draw()
        if self.query_one("#auto-toggle").display:
            self.app.next_paths = ()
            self.app.next_auto = not self.app.next_auto
            self.app.paint()
            self.dismiss()

    def action_smart(self):
        if not self.query_one("#auto-toggle").display:
            return
        if self.app.next_auto == "smart":
            self.action_toggle()
            return
        session = self.app.active_session

        def apply(paths):
            self.draw()
            if paths is not None and self.app.active_session == session and self.query_one("#auto-toggle").display:
                self.app.next_auto = "smart"
                self.app.next_paths = paths
                self.app.paint()
                self.dismiss()

        self.app.push_screen(Scope(), apply)

    def action_engineering(self):
        if self.query_one("#auto-toggle").display:
            self.app.next_engineering = not self.app.next_engineering
            self.draw()
            self.app.paint()

    def action_inbox(self):
        self.dismiss()
        self.app.action_inbox()

    def action_stop_auto(self):
        if self.query_one("#auto-stop").display:
            self.app.post(self.rid, "auto/stop", {})
            self.dismiss()

    def action_files(self):
        self.dismiss()
        self.app.project_action("files")

    def action_diff(self):
        self.dismiss()
        if self.copy:
            self.app.project_action("isolation")
        else:
            self.app.inspect_project("git/diff", "主工作区  /  Git 差异")
