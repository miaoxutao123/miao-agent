"""Miao TUI. Connect to one owner daemon. Closing the terminal never stops a run."""
import argparse
import asyncio
import hashlib
import json
import os
import re
import time
from uuid import uuid4

import httpx
from rich.cells import cell_len
from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, OptionList, Static, TextArea

from .tui_views import (Details, GOLD, GRAY, JobLog, MINT, Picker, RED, approval_text,
                        diff_text, dump, plain, project_usage, receipt_text, remote_mcp, status, timeline,
                        variable_request)
from .tui_project import SourceFile, Symbols, isolation_text, progress_text, project_path, recovery_text, stats_text
from .tui_team import TeamModels, model_label
from .tui_variables import inspect_message, manage_variables
from . import tui_resources, tui_knowledge, tui_voice
from .tui_checkpoints import Checkpoint, checkpoint_line
from .tui_adaptive import QualityHistory
from .tui_overview import Overview
from .tui_study import ProjectStudy
from .tui_monitor import badge as watch_badge
from .tui_parallel import NewParallel, ParallelBoard, quality_text
from .tui_workspace import MODES, Workspace, auto_badge, escalation, judge_text, pending_decision

ACTIVE = {"ready", "inferring", "running", "delegating"}
AUTO_CHANGES = {"auto_enabled", "auto_judging", "auto_decision", "auto_stopped"}
CODING = {"code", "isolated"}


class MiaoApp(App):
    TITLE = "Miao · AgentFlow"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [
        Binding("ctrl+enter,f10", "send", "发送", priority=True),
        Binding("ctrl+n", "new_session", "新会话", priority=True),
        Binding("ctrl+p", "palette", "查找", priority=True),
        Binding("ctrl+k", "guide", "使用指南", priority=True),
        Binding("ctrl+o", "overview", "运行监控", priority=True),
        Binding("ctrl+g", "parallel", "任务组", priority=True),
        Binding("ctrl+c", "quit", "断开", priority=True),
        Binding("f1", "workspace_panel", "工作区与审批", priority=True),
        Binding("f2", "sessions", "会话", priority=True),
        Binding("f3", "runs", "历史", priority=True),
        Binding("f4", "jobs", "作业", priority=True),
        Binding("f5", "refresh", "重连", priority=True),
        Binding("f6", "toggle_team", "模式", priority=True),
        Binding("f7", "review", "审批", priority=True),
        Binding("f8", "receipts", "回执", priority=True),
        Binding("f9", "resume", "核对", priority=True),
        Binding("f11", "pause_run", "暂停", priority=True),
        Binding("f12", "cancel_run", "取消运行", priority=True),
        Binding("escape", "focus_log", "阅读"),
    ]
    CSS = """
    Screen {background:#12221f; color:#deeae4;}
    #header {height:2; padding:0 2; border-bottom:solid #425d52; text-style:bold; text-wrap:nowrap; text-overflow:ellipsis;}
    #main {height:1fr;}
    #sidebar {display:none; width:30; border-right:solid #40514b; padding:1;}
    #sidebar.wide {display:block;}
    .heading {color:#a7e6c4; text-style:bold; height:1; margin-bottom:1;}
    #task {padding:0 2; height:1fr;}
    #title, #budget, #keys {height:1; color:#a8c6b8;}
    #title {margin-top:1;}
    #keys {padding:0 2; background:#213d35;}
    #budget {margin-bottom:1;}
    #transcript {height:1fr; margin:1 0; scrollbar-size:1 1;}
    #transcript:focus {background:#162c26;}
    #proposal {border:round #867451; color:#f0ca83; padding:0 1; height:auto; max-height:5;}
    #prompt, Input {height:4; color:#fcfbf5; background:#172e28; border:round #537164;}
    #prompt:focus, Input:focus {border:round #9cd5b5;}
    Input {height:3;}
    .buttons {height:1; margin:0 0 1 0;}
    Button {height:1; min-width:7; padding:0 1; width:auto; border:none; margin-right:1;
            background:#28443d; color:#deeae4;}
    Button.accent {background:#a7e6c4; color:#10271d; text-style:bold;}
    Button:focus, Button:hover {background:#e6c68a; color:#12221f;}
    OptionList, OptionList:focus {height:1fr; background:#12221f; border:none; padding:0; scrollbar-size:1 1;}
    OptionList > .option-list--option {padding:0 1;}
    OptionList > .option-list--option-highlighted,
    OptionList:focus > .option-list--option-highlighted {background:#285749; color:#bde7d4;}
    ModalScreen {align:center middle; background:#061914 65%;}
    /* Nested editors are self-contained. Translucent workspaces can recursively redraw
       a stale underlying screen while another dialog is being dismissed. */
    ParallelBoard, TaskGraph, NewParallel, RetryMember, SplitTask, ManualMerge, BlockMerge,
    Edges, WatchPanel, WatchSetup, WatchSchedule, Activity, Overview,
    Checkpoint, QualityHistory, Contest, ProjectStudy, Workspace {background:#0c1e19;}
    .popup {width:94%; max-width:112; height:90%; padding:1 2; background:#162b25; border:round #749c8d;}
    .popup VerticalScroll {height:1fr; margin-bottom:1; scrollbar-size:1 1;}
    .popup .buttons {margin:0;}
    #expires {width:1fr; text-align:center; color:#e6c68a;}
    #job-state {color:#a8c6b8; margin-bottom:1;}
    """

    def __init__(self, token, port=8722, session=None, *, transport=None):
        super().__init__()
        self.http = httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}/v1/",
                                      headers={"Authorization": "Bearer " + token},
                                      timeout=httpx.Timeout(30, connect=4),
                                      trust_env=False, transport=transport)
        self.active_session = session
        self.run_view = {}
        self.events = []
        self._timeline = None
        self.drafts = {}
        self.outbox = {}
        self.index_rows = []
        self.next_mode = "single"
        self.preferences = {}
        self.reset_grant()
        self.model_choice = ""
        self.model_has_tools = True
        self.team_models = {}
        self.test_profile = "python_unittest"
        self.depends_on = None
        self.max_reworks = 1
        self.sending = False
        self.connected = False
        self.denied = False
        self.workspace = ""
        self.project_name = ""
        self.demo = False
        self.demo_reason = ""
        self.model = ""
        self.cursor = 0
        self.live_state = ""
        self.partial = ""
        self.budget = {}
        self.previous = False
        self.home = None

    def compose(self) -> ComposeResult:
        yield Static("miao   ·   正在连接 AgentFlow", id="header", markup=False)
        with Horizontal(id="main"):
            with Vertical(id="sidebar"):
                yield Static("近期会话", classes="heading")
                yield OptionList(id="sessions", markup=False)
                yield Button("Ctrl+N 新会话", id="new_session", compact=True)
            with Vertical(id="task"):
                yield Static(id="title", markup=False)
                with VerticalScroll(id="transcript"):
                    yield Static(id="content", markup=False)
                yield Static(id="proposal", markup=False)
                yield Static(id="budget", markup=False)
                yield TextArea(id="prompt", placeholder="输入任务 · Enter 换行 · F10 发送", highlight_cursor_line=False)
                with Horizontal(classes="buttons"):
                    yield Button("F10 发送", compact=True, id="send", classes="accent")
                    yield Button("F6 单人", compact=True, id="toggle_team")
                    yield Button("F7 审批", compact=True, id="review")
                    yield Button("F8 回执", compact=True, id="receipts")
                    yield Button("F9 核对", compact=True, id="resume")
                    yield Button("F4 作业", compact=True, id="jobs")
        yield Static("Ctrl+K 指南  Ctrl+P 查找  F1 工作区  F2 会话  F3 历史  Ctrl+N 新建  Ctrl+O 监控  Ctrl+C 断开", id="keys")

    def on_mount(self):
        self.home = self.screen
        self.home.query_one("#sidebar").set_class(self.size.width >= 120, "wide")
        self.prompt = self.query_one("#prompt", TextArea)
        self.prompt.focus()
        self.paint()
        self.watch_run()

    async def on_unmount(self):
        await self.http.aclose()

    def on_resize(self, event):
        if self.home:
            self.home.query_one("#sidebar").set_class(event.size.width >= 120, "wide")
            self.paint()

    def check_action(self, action, parameters):
        if action != "quit" and self.screen is not self.home:
            return False
        return True

    def on_button_pressed(self, event):
        if event.button.screen is self.home:
            self.run_worker(self.run_action(event.button.id))

    def on_option_list_option_selected(self, event):
        if event.option_list.id == "sessions":
            self.choose_session(self.index_rows[event.option_index]["session"])

    def on_key(self, event):
        if self.screen is self.home and self.focused is not self.prompt:
            if event.key == "i":
                self.prompt.focus()
            elif event.key in ("1", "2", "3") and int(event.key) <= len(self.index_rows):
                self.choose_session(self.index_rows[int(event.key) - 1]["session"])

    async def request(self, path, data=None, *, quiet=False):
        sensitive = path.startswith("variables") or "/messages?" in path
        try:
            slow = (path=="media" and data and data.get("action") in ("review_image","compare_images","refine_image","prepare_variants")) or path in ("parallel/plan", "project/study", "vectors", "voice", "recall") or path.endswith(("/repair", "/decompose"))
            response = await self.http.request("GET" if data is None else "POST", path, json=data,
                                               timeout=180 if slow else self.http.timeout)
            if response.is_error:
                if not quiet or self.connected:
                    if sensitive:
                        detail = ("会话或变量已变化，请核对后重试。" if response.status_code == 409
                                  else "请求失败，请核对本机服务。")
                    else:
                        try:
                            detail = response.json().get("error", response.status_code)
                        except json.JSONDecodeError:
                            detail = f"HTTP {response.status_code}"
                    self.notify(plain(detail), severity="warning")
                if response.status_code == 401:
                    self.connected = False
                    self.denied = True
                return None
            self.connected = True
            self.denied = False
            return response.json()
        except (httpx.HTTPError, ValueError):
            self.connected = False
            if not quiet:
                self.notify("连接中断，草稿已保留。请按 F5 重连。", severity="warning")
            return None

    def select_run(self, view):
        if view.get("id") != self.run_view.get("id"):
            self.reset_grant()
            self.events.clear()
            self._timeline = None
            self.cursor = 0
            self.partial = self.model = ""
            self.budget = {}
        elif self.run_view.get("state") in ACTIVE | {"waiting"} and view.get("state") in (
                "completed", "cancelled", "blocked", "unknown", "paused"):
            self.notify(f"{self.active_session}  ·  {status(view['state'])}")
        self.run_view = view
        self.live_state = ""

    def ingest(self, event):
        if event["seq"] <= self.cursor or event["run_id"] != self.run_view.get("id"):
            return
        self.cursor = event["seq"]
        kind, body = event["kind"], event["body"]
        if kind == "text_delta":
            self.partial += body
        else:
            self.events.append(event)
            self._timeline = None
            # A waiting state alone cannot authorize anything. Only the snapshot
            # has the corresponding operation and fingerprint for the review.
            if kind == "state":
                self.live_state = body
            elif kind == "native_recall":
                self.run_view["recall"] = body
            elif kind == "dispatched":
                self.live_state = "running"
            elif kind in ("cancel_requested", "pause_requested", "isolation", "plan", "review", "engineering"):
                self.run_view[kind] = body
            elif kind in ("published", "discarded"):
                self.run_view[kind] = True
            elif kind == "message" and body["role"] == "assistant":
                self.partial = ""
            elif kind == "context_budget" or kind == "team_request" and "input_tokens" in body:
                self.budget = body
            elif kind in ("model", "team_model") and body.get("phase") not in ("approval", "approval_review", "approval_prediction"):
                self.model = body["model"]

    async def stream(self, rid):
        loop = asyncio.get_running_loop()
        next_frame = 0
        pending = None

        def draw():
            nonlocal pending, next_frame
            if pending:
                pending.cancel()
                pending = None
            if self.run_view.get("id") == rid:
                self.paint()
                next_frame = loop.time() + .05

        try:
            async with self.http.stream("GET", f"runs/{rid}/stream?after={self.cursor}") as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    # Expiry has no event. Even a keepalive can return us to the snapshot loop.
                    auto = self.run_view.get("auto")
                    if auto and auto["state"] == "active" and time.time() >= auto["expires_at"]:
                        return
                    if line.startswith("data:"):
                        event = json.loads(line[5:])
                        first = not self.partial
                        self.ingest(event)
                        if event["kind"] in AUTO_CHANGES:
                            return
                        # Always consume every event. Only text redraws may be batched.
                        if event["kind"] != "text_delta" or first or loop.time() >= next_frame:
                            draw()
                        elif pending is None:
                            pending = loop.call_at(next_frame, draw)
        except httpx.HTTPError:
            self.connected = False
        finally:
            if pending:
                draw()

    def index(self, rows):
        options = self.home.query_one("#sessions", OptionList)
        if rows != self.index_rows:
            self.index_rows = rows
            titles = []
            for r in rows:
                item = Text(" ".join(plain(r["title"] or r["session"]).split()))
                item.truncate(24, overflow="ellipsis")
                titles.append(item.append("\n" + status(r["state"]) + "  ·  " + r["session"][:9] + "\n", GRAY))
            options.clear_options().add_options(titles)
        if not options.has_focus:
            options.highlighted = next((i for i, r in enumerate(rows) if r["session"] == self.active_session), None)

    @work(exclusive=True, group="watch")
    async def watch_run(self):
        # A single watcher owns the current cursor. Switching runs cancels only this subscription.
        while self.is_running:
            if not self.workspace:
                info = await self.request("workspace", quiet=True)
                if info:
                    self.workspace = plain(info["workspace"])
                    self.project_name = plain(info.get("project", ""))
                    self.demo = bool(info.get("demo"))
                    self.demo_reason = info.get("demo_reason")
                    self.preferences = info.get("preferences", {})
            rows = await self.request("sessions?limit=50", quiet=True)
            if not self.is_running:
                return
            if rows is None:
                self.paint()
                await asyncio.sleep(2)
                continue
            if self.active_session is None:
                self.active_session = rows[0]["session"] if rows else self.new_id()
                if not rows:
                    self.use_defaults()
            self.index(rows)
            rid = self.run_view.get("id")
            if not self.previous:
                rid = next((r["run_id"] for r in rows if r["session"] == self.active_session), rid)
            if rid:
                view = await self.request("runs/" + rid, quiet=True)
                if view:
                    self.select_run(view)
                    batch = await self.request(f"runs/{rid}/events?after={self.cursor}", quiet=True)
                    for event in batch or []:
                        self.ingest(event)
                    if view["state"] in ACTIVE:
                        self.paint()
                        if any(event["kind"] in AUTO_CHANGES for event in batch or ()):
                            continue
                        before = self.cursor
                        await self.stream(rid)
                        await asyncio.sleep(.15 if self.connected and self.cursor > before else 1)
                        continue
            self.paint()
            await asyncio.sleep(2)

    def paint(self):
        if not self.is_running:
            return
        def widget(key):
            return self.home.query_one("#" + key)
        view = self.run_view
        phase = view.get("state", "")
        pending = view.get("pending")
        cancelling = view.get("cancel_requested") and phase in ACTIVE | {"waiting"}
        ready = phase == "waiting" and pending is not None and not cancelling
        label = "● 在线" if self.connected else "○ 离线 · 自动重连"
        if self.denied:
            label = "○ 令牌无效 · 核对 MIAO_DAEMON_TOKEN 后重启客户端"
        head = Text("miao  ", "bold " + MINT, no_wrap=True, overflow="ellipsis")
        head.append(label, MINT if self.connected else RED)
        head.append("   " + ("离线演示" if self.demo else self.model or "AgentFlow") + "    工作区  ", GRAY)
        path = self.workspace
        if head.cell_len + cell_len(path) > self.size.width - 4:
            path = "…/" + path.replace("\\", "/").rsplit("/", 1)[-1]
        head.append(path)
        widget("header").update(head)
        tag = "历史" if self.previous else "当前"
        mode = MODES[view.get("mode", self.next_mode)]
        auto = auto_badge(view["auto"]) + "  /  " if view.get("auto") else ""
        widget("title").update(f"› {auto}{tag}  /  {mode}   {status(self.live_state or phase) or '新会话'}"
                               f"    {(self.active_session or '…')[:32]}    {view.get('id', '')[:10]}")
        content = progress_text(view)
        if self._timeline is None:
            self._timeline = timeline(self.events)
        content.append(self._timeline)
        if view.get("recall"):
            from .tui_recall import source_note
            content.append_text(source_note(view["recall"]))
        if self.partial:
            if phase in ("unknown", "blocked", "cancelled"):
                content.append("流中断 · 以下为未完成的片段\n", GOLD)
            content.append(plain(self.partial) + " ▌", MINT)
        elif not content:
            content.append(plain(view.get("text", "准备好开始工作。")) + "\n", MINT)
            if not view:
                if self.demo:
                    content.append("\n当前为离线演示，使用固定回复。\n", GOLD)
                    content.append("Ctrl+P 搜索「模型与 API」，保存默认配置后重启。\n", MINT)
                    content.append("\n1  F1 核对工作区，保持单人模式。\n"
                                   "2  输入 demo 并按 F10，演示读取「说明.txt」与写入审批。\n"
                                   "3  F7 核对写入「结果.txt」的请求。仅练习时可拒绝。\n", GRAY)
                else:
                    content.append("\n1  F1 核对工作区，F6 切换任务模式。\n"
                                   "2  输入任务，按 F10 发送。先试试「列出这个项目的目录结构」。\n"
                                   "3  F7 核对待审批操作，F8 查看执行回执。\n", GRAY)
                content.append("\nCtrl+K 使用指南   ·   Ctrl+P 查找功能与关于", GRAY)
        scroll = widget("transcript")
        follow = scroll.is_vertical_scroll_end
        widget("content").update(content)
        if follow:
            scroll.scroll_end(animate=False)
        notice = ""
        if cancelling:
            notice = "已请求取消  ·  正在等待执行结果"
        elif ready:
            body = pending["body"]
            if body["name"].startswith("mcp__"):
                remote = remote_mcp(body.get("binding"))
                target = "远程 MCP · " + remote["origin"] if remote else "MCP · 单次授权"
            else:
                target = body["arguments"].get("target", "隔离副本" if view.get("mode") == "isolated" else "主工作区")
            notice = f"◇ {body['name']}   /   {target}     F7 查看完整参数与差异，再决定是否允许"
            if body["name"] == "variable_request":
                req = variable_request(body)
                notice = (f"◇ F7 核对单次授权  ·  宿主取用 {req['ref']}\n网络目标  {req['origin']}\n"
                          f"查询正文  {dump(req['query'])}" if req else "无法核对变量引用或网络目标，请按 F7 拒绝。")
            if reason := escalation(view):
                notice += "\nAuto 转人工 · " + reason
        elif phase == "paused":
            notice = "已暂停  ·  F9 继续运行"
        elif view.get("pause_requested") and phase in ACTIVE:
            notice = "已请求暂停  ·  等待当前步骤结束"
        elif phase in ("unknown", "blocked"):
            reason = (view.get("failure") or {}).get("reason", "")
            notice = f"{status(phase)} · {reason}    F8 查看回执"
        widget("proposal").display = bool(notice)
        widget("proposal").update(plain(notice))
        b = self.budget
        budget = (f"输入 {b['input_tokens']:,} / {b['effective_tokens']:,} tokens   ·   "
                  f"输出预留 {b['max_output_tokens']:,}" if b else "等待模型用量")
        target = "    ·    " + plain(self.model_choice) if self.model_choice else ""
        if self.next_mode == "team" and self.team_models:
            planner = self.team_models.get("planner") or "主模型"
            members = " → ".join(self.team_models.get("workers", [])) or "主模型"
            target += plain(f" · 规划 {planner} · 成员 {members}")
        if self.next_mode in CODING:
            target += "  ·  " + self.test_profile
        if self.next_mode == "isolated":
            target += f"  ·  返工 ≤ {self.max_reworks}"
        dependency = f"前序 {self.depends_on[:10]}  ·  " if self.depends_on else ""
        policy = ("下一轮智能监督" if self.next_auto == "smart" else "下一轮 Auto") if self.next_auto else ""
        if self.next_engineering:
            policy += " 自主工程"
        if policy:
            policy += " · F1 管理  /  "
        widget("budget").update(f"{policy}{dependency}{budget}" + target + f"  ·  #{self.cursor}")
        widget("send").disabled = (self.sending or not self.active_session or phase in ACTIVE
                                   or phase in ("waiting", "unknown", "paused"))
        widget("review").disabled = not ready
        widget("receipts").disabled = not view
        widget("resume").disabled = phase not in ("ready", "unknown", "paused")
        widget("resume").label = "F9 继续" if phase == "paused" else "F9 核对"

    def action_focus_log(self):
        self.home.query_one("#transcript").focus()

    def action_model_setup(self):
        from .tui_setup import ModelSetup
        self.push_screen(ModelSetup())

    def action_guide(self):
        text = Text("开始一项任务\n", "bold " + MINT)
        if self.demo:
            text.append("离线演示使用模拟模型。F1 核对工作区后，在单人模式下发送 demo。\n"
                        "这会在当前工作区演示读取「说明.txt」并申请写入「结果.txt」。\n"
                        "若只想熟悉流程，按 F7 查看请求后可以拒绝写入。\n"
                        "Ctrl+P 搜索「模型与 API」，填写服务地址并拉取模型，设为默认后重启。\n", GOLD)
        else:
            text.append("F1 核对工作区。第一次使用可直接输入「请先解释这个项目，再给出建议」。\n")
        text.append("Enter 换行，F10 或 Ctrl+Enter 发送。Ctrl+N 新建会话，F2 选择会话，F3 浏览历史。\n")
        text.append("\n选择模式与工具\n", "bold " + MINT)
        text.append("Ctrl+P 搜索「模型与 API」，配置地址、密钥和模型。默认配置在重启后生效。\n")
        text.append("真实模型可用时按 F6 切换单人、团队、编码或隔离开发。隔离开发需可用的 Git 项目。\n"
                    "用 Ctrl+P 查找模型、跨应用任务、知识库、项目记忆、媒体和语音。\n"
                    "跨应用任务需先选定允许使用的程序。团队模式可能外发材料并产生费用。\n")
        text.append("\n核对与恢复\n", "bold " + MINT)
        text.append("F7 核对目标、参数和影响，确认后再允许。F8 查看回执。\n"
                    "F5 重新连接，F9 核对中断或恢复暂停，F12 申请取消。Ctrl+C 只断开终端。\n"
                    "状态不明时先检查已有产物，避免重复执行。", GOLD)
        text.append("\n\nCtrl+K 可随时重看。按 Esc 返回输入框。", GRAY)
        self.push_screen(Details("Miao 使用指南", text))

    def action_about(self):
        text = Text("MiaoAgent  1.1.0\n", "bold " + MINT)
        text.append("GitHub  @miaoxutao123\nhttps://github.com/miaoxutao123\n")
        text.append("\n本机工作台\n", "bold " + MINT)
        text.append("Go 模型网关 · Python AgentFlow · Rust 工具层\n")
        text.append("终端通过本机服务连接项目。启用云模型后，所选模型会接收本轮请求。\n"
                    "不要在普通消息中粘贴密钥。Ctrl+P 搜索「变量管理」核对已存引用。\n")
        text.append("\n许可与文档\n", "bold " + MINT)
        text.append("非商业使用，不授权 Anthropic 及其控制的实体使用，详见 LICENSE。第三方组件保留各自许可。\n"
                    "文档位于应用目录下的 README.md 和 docs/TUI.md。")
        self.push_screen(Details("关于 Miao", text))

    def action_refresh(self):
        self.watch_run()

    def action_workspace_panel(self):
        self.push_screen(Workspace())

    def reset_grant(self):
        self.next_auto = False
        self.next_paths = ()
        self.next_engineering = False

    def use_defaults(self):
        if self.preferences:
            self.next_mode = "isolated" if self.preferences["isolated"] else "single"
            self.test_profile = self.preferences["test_profile"]
            self.max_reworks = self.preferences["max_reworks"]
            self.home.query_one("#toggle_team", Button).label = "F6 " + MODES[self.next_mode]

    @work(group="workspace-inbox", exclusive=True)
    async def action_inbox(self):
        hub = await self.request("workspace/hub")
        if not hub:
            return
        self.preferences = hub["preferences"]
        rows = [(status(r["state"]) + "  ·  " + plain(r["title"]), ("runs", r["id"])) for r in hub["inbox"]]
        if rows:
            self.push_screen(Picker("任务收件箱", rows), self.open_monitor_item)
        else:
            self.notify("没有待审批、已暂停或待核对的任务")

    @work(group="workspace-settings")
    async def action_save_preferences(self):
        prefs = {"test_profile": self.test_profile, "isolated": self.next_mode == "isolated",
                 "max_reworks": self.max_reworks}
        result = await self.request("workspace/hub", {"action": "preferences", "preferences": prefs})
        if result:
            self.preferences = result["preferences"]
            self.notify("已保存默认模式、测试和返工次数。审批每轮单独选择。")

    def action_toggle_team(self):
        self.reset_grant()
        self.next_mode = {"single": "team", "team": "code", "code": "isolated", "isolated": "single"}[self.next_mode]
        self.home.query_one("#toggle_team", Button).label = "F6 " + MODES[self.next_mode]
        self.paint()

    def new_id(self):
        return "chat_" + uuid4().hex[:10]

    def action_new_session(self):
        self.use_defaults()
        self.choose_session(self.new_id())

    def choose_session(self, session, selected=None, *, history=False):
        if self.active_session:
            self.drafts[self.active_session] = self.prompt.text
        self.active_session = session
        self.reset_grant()
        self.previous = history
        self.select_run(selected or {})
        self.prompt.load_text(self.drafts.get(session, ""))
        self.prompt.focus()
        self.paint()
        self.watch_run()

    def action_send(self):
        if self.sending or self.home.query_one("#send").disabled or not self.prompt.text.strip():
            return
        if self.next_mode == "team" and not self.model_has_tools and not self.team_models.get("planner"):
            self.notify("请选择支持工具的主模型或指定团队规划模型")
            return
        self.sending = True
        self.prompt.display = False
        auto, paths, engineering = self.next_auto, self.next_paths, self.next_engineering
        self.reset_grant()
        selector = self.model_choice or ("role:code" if self.next_mode in CODING else "role:main")
        self.paint()
        self.submit(self.active_session, self.prompt.text, self.next_mode, selector,
                    self.test_profile if self.next_mode in CODING else None, self.depends_on,
                    self.max_reworks if self.next_mode == "isolated" else None,
                    self.team_models if self.next_mode == "team" else None, auto, paths, engineering)

    @work(group="send")
    async def submit(self, session, text, mode, selector, profile, depends_on, max_reworks, team_models=None, auto=False, paths=(), engineering=False):
        # Keep a lost acknowledgement retry idempotent. The first write can
        # make a variable appear as existing when the owner retries.
        try:
            decision = await inspect_message(self, session, text)
            if decision is None or self.active_session != session or self.prompt.text != text:
                return
            body = {"text": text, "mode": mode, "role_or_model": selector}
            if auto and mode == "isolated":
                body["approval_mode"] = "smart" if auto == "smart" else "auto"
                if auto == "smart" and paths:
                    body["approval_paths"] = list(paths)
            if engineering and mode == "isolated":
                body["engineering"] = True
            if team_models:
                body["team_models"] = team_models
            if profile:
                body["test_profile"] = profile
            if depends_on:
                body["depends_on"] = depends_on
            if max_reworks is not None:
                body["max_reworks"] = max_reworks
            key = (session, hashlib.sha256(json.dumps(body, sort_keys=True).encode()).digest())
            body.update(decision)
            body["message_id"] = self.outbox.setdefault(key, uuid4().hex)
            view = await self.request(f"sessions/{session}/messages?async=1", body)
            if view:
                self.outbox.pop(key)
                if self.depends_on == depends_on:
                    self.depends_on = None
                if self.active_session == session:
                    if self.prompt.text == text:
                        self.prompt.load_text("")
                        self.drafts.pop(session, None)
                    self.previous = False
                    self.select_run(view)
                elif self.drafts.get(session) == text:
                    self.drafts.pop(session)
        finally:
            self.sending = False
            self.prompt.display = True
            if self.screen_stack and self.screen is self.home:
                self.prompt.focus()
            if self.screen_stack:
                self.paint()
                self.watch_run()

    def action_review(self):
        op = self.run_view.get("pending")
        if self.run_view.get("state") != "waiting" or not op or self.run_view.get("cancel_requested"):
            return
        rid = self.run_view["id"]
        def vote(allow):
            if allow is None:
                return
            if allow and op["body"]["name"] == "variable_request" and not variable_request(op["body"]):
                self.notify("变量引用或网络目标无效，未批准。", severity="warning")
                return
            latest = self.run_view.get("pending") or {}
            if (self.run_view.get("id") != rid or self.run_view.get("state") != "waiting"
                    or self.run_view.get("cancel_requested") or latest.get("id") != op["id"]
                    or latest.get("fingerprint") != op["fingerprint"]):
                self.notify("待审操作已变化，请核对当前操作")
                return
            self.post(rid, "approvals/" + op["id"], {"fingerprint": op["fingerprint"], "allow": allow})
        scope = "隔离副本" if self.run_view.get("mode") == "isolated" else "核对操作、目标和参数"
        if op["body"]["name"] == "variable_request":
            scope = "允许使用变量向远程服务查询？"
        details = approval_text(op, self.events)
        if decision := pending_decision(self.run_view):
            note = Text("Auto 转人工 · " + plain(decision["reason"]) + "\n", GOLD)
            if judge := decision.get("judge"):
                note.append(judge_text(judge)).append("\n")
            details = note.append("\n").append(details)
        self.push_screen(Details("本次审批  /  " + scope, details, op), vote)

    def action_resume(self):
        op = self.run_view.get("pending") or {}
        if self.run_view.get("state") == "unknown" and op.get("body", {}).get("name") in (
                "edit_files", "apply_patch", "write_file", "rollback_changes"):
            self.project_action("recovery")
        elif self.run_view.get("state") in ("ready", "unknown", "paused"):
            self.post(self.run_view["id"], "resume", {})

    @work(group="checkpoints", exclusive=True)
    async def open_checkpoint(self, rid):
        result = await self.request(f"runs/{rid}/checkpoints")
        if result:
            def visit(view):
                if view:
                    self.choose_session(view["session"], view, history=True)
            self.push_screen(Checkpoint(result), visit)

    def action_current_checkpoint(self):
        if self.run_view.get("mode") == "isolated":
            self.open_checkpoint(self.run_view["id"])
        else:
            self.notify("请选择隔离运行。")

    def action_stage_pause(self):
        view = self.run_view
        step = next((t for t in view.get("plan") or [] if t["state"] == "active"), {})
        if (view.get("mode") != "isolated" or view.get("state") not in ("ready", "inferring", "waiting")
                or step.get("id") == "review" or view.get("cancel_requested") or view.get("pause_requested")):
            self.notify("请在隔离任务的执行阶段设置暂停。")
            return
        self.post(view["id"], "pause", {"after_step": not view.get("pause_after_step")})

    def action_pause_run(self):
        view = self.run_view
        if (view.get("mode") != "isolated" or view.get("state") not in ("ready", "inferring")
                or view.get("pause_requested") or view.get("cancel_requested")):
            self.notify("只能暂停进行中的隔离任务")
            return
        self.post(view["id"], "pause", {})

    def action_cancel_run(self):
        view = self.run_view
        if view.get("state") not in ACTIVE | {"waiting", "paused"} or view.get("cancel_requested"):
            self.notify("没有可取消的当前运行")
            return
        rid = view["id"]
        details = (f"{self.active_session}  /  {rid}\n\n" + plain(view.get("text", "")) +
                   "\n\n取消会停止后续步骤。已经写入的文件将保留，执行中的操作需要等待回执。"
                   "\n\n按 Tab 定位确认按钮，Esc 返回。")
        self.push_screen(Details("取消当前运行", details, confirm="确认取消运行"),
                         lambda yes: self.post(rid, "cancel", {}) if yes else None)

    @work(group="operations")
    async def post(self, rid, path, data):
        suffix = "" if path in ("cancel", "pause", "auto/stop") else "?async=1"
        view = await self.request(f"runs/{rid}/{path}" + suffix, data)
        if view and self.run_view.get("id") == rid:
            self.select_run(view)
            self.paint()
        self.watch_run()

    def action_receipts(self):
        if self.run_view:
            self.push_screen(Details("运行快照与回执  /  Esc 返回",
                                     plain(self.workspace) + "\n\n" + receipt_text(self.run_view, self.events)))

    def action_sessions(self):
        self.picker("sessions")

    def action_runs(self):
        if self.active_session:
            self.picker("runs")

    def action_jobs(self):
        self.picker("jobs")

    def action_palette(self):
        self.picker("palette")

    @work(group="variables", exclusive=True)
    async def action_variables(self):
        if self.active_session:
            await manage_variables(self, self.active_session)

    def action_overview(self):
        self.push_screen(Overview(), self.open_monitor_item)

    @work(group="resources", exclusive=True)
    async def action_capabilities(self):
        await tui_resources.capabilities(self)

    @work(group="resources", exclusive=True)
    async def action_workflows(self):
        from .tui_flow import workflows
        await workflows(self)

    @work(group="resources", exclusive=True)
    async def action_media(self):
        await tui_resources.media(self)

    @work(group="resources", exclusive=True)
    async def action_recall(self):
        from .tui_recall import recall
        await recall(self)

    @work(group="resources", exclusive=True)
    async def action_knowledge(self):
        await tui_knowledge.knowledge(self)

    @work(group="resources", exclusive=True)
    async def action_voice(self):
        await tui_voice.voice(self)

    @work(group="resources", exclusive=True)
    async def action_library(self):
        await tui_resources.library(self)

    @work(group="monitor-open")
    async def open_monitor_item(self, item):
        if not item:
            return
        kind, key = item
        if kind == "groups":
            self.open_group(key)
        elif run := await self.request("runs/" + key):
            self.choose_session(run["session"], run)

    def action_parallel(self):
        if link := self.run_view.get("parallel"):
            self.open_group(link["id"])
        else:
            self.picker("parallel")

    def action_new_parallel(self):
        self.push_screen(NewParallel(), self.show_group)

    @work(group="group")
    async def open_group(self, gid):
        self.show_group(await self.request("parallel/" + gid))

    def show_group(self, data):
        if data:
            def select(item):
                if item:
                    self.choose_session(item["session"], {"id": item["run_id"]})
            self.push_screen(ParallelBoard(data), select)

    @work(group="operations")
    async def manual(self, path):
        view = await self.request(path, {"profile": self.test_profile} if path == "tests" else {})
        if view:
            self.choose_session(view["session"], view)

    @work(group="operations")
    async def project_action(self, action):
        view = self.run_view
        rid = view.get("id") if view.get("mode") == "isolated" and not view.get("discarded") else ""
        if action == "files":
            files = await self.request(project_path("tree", rid))
            if files is not None:
                rows = [(f"{item['path']}   ·   {item['language']}  ·  {item['lines']} 行", item["path"])
                        for item in files["files"]]
                name = "隔离副本" if rid else "主工作区"
                name += "  ·  项目文件" + ("  ·  列表已截断" if files["truncated"] else "")
                self.push_screen(Picker(name, rows), lambda path: self.push_screen(SourceFile(rid, path)) if path else None)
            return
        if action in ("symbols", "lsp"):
            self.push_screen(Symbols(rid, lsp=action == "lsp"))
            return
        if action == "recovery":
            if view.get("state") != "unknown" or not view.get("pending"):
                self.notify("请先选中待核对的中断操作")
                return
            data = await self.request(f"runs/{view['id']}/recovery")
            if data:
                self.push_screen(Details("中断操作  /  文件核对", recovery_text(data)))
            return
        if action == "index":
            stats = await self.request(project_path("index", rid))
            if stats:
                where = "隔离副本" if rid else "主工作区"
                self.push_screen(Details("项目索引  /  " + where, stats_text(stats)))
            return
        if not rid:
            self.notify("请选中保留隔离副本的运行")
            return
        if view.get("parallel") and (action == "discard" or action == "publish" and view["parallel"]["task"]):
            self.notify("请按 Ctrl+G 统一清理或切到整合运行后申请回写")
            return
        info = await self.request(f"runs/{rid}/isolation")
        if not info:
            return
        title, confirm = "隔离差异", None
        content = isolation_text(info)
        if action == "publish":
            if (view["state"] != "completed" or (view.get("review") or {}).get("verdict") != "pass"
                    or view.get("published") or info.get("published") or not any(f["eligible"] for f in info["files"])):
                self.notify("回写需运行完成、审查通过且有尚未回写的合格变更")
                return
            title, confirm = "只回写符合条件的文件  /  仍需 F7 审批", "创建回写审批"
        elif action == "discard":
            if view["state"] not in ("completed", "blocked", "cancelled"):
                self.notify("请等待隔离运行结束")
                return
            title, confirm = "将删除副本和未回写的内容  /  Esc 返回", "确认丢弃副本"

        def decided(yes):
            if yes and action == "publish":
                self.manual(f"runs/{rid}/publish")
            elif yes and action == "discard":
                self.discard_copy(rid)
        self.push_screen(Details(title, content, confirm=confirm), decided)

    @work(group="operations")
    async def discard_copy(self, rid):
        result = await self.request(f"runs/{rid}/discard", {})
        if result and result["discarded"]:
            self.notify("已丢弃隔离副本")
            self.watch_run()

    @work(group="operations")
    async def inspect_project(self, path, title):
        result = await self.request(path)
        if result is None:
            return
        if path == "usage":
            content = project_usage(result)
        elif path == "quality/history":
            self.push_screen(QualityHistory(result))
            return
        elif path == "quality":
            content = quality_text(result)
            content.append("\n\n仅统计编码与隔离运行。测试覆盖表示有全量测试回执的修改任务比例。\n"
                           "— 表示暂缺数据。费用与 Token 为已有计量回执的合计。\n", GRAY)
        elif path.endswith("/export"):
            content = plain(result["markdown"])
        else:
            content = Text()
            if result["truncated"]:
                content.append("输出已截断\n", GOLD)
            if path == "git/status":
                content.append(plain(result["status"]) or "工作区干净")
            else:
                for key, label in (("staged", "已暂存"), ("unstaged", "未暂存")):
                    content.append(label + "\n", MINT)
                    content.append(diff_text((result[key] or "无差异").splitlines()))
        self.push_screen(Details(title + "  /  Esc 返回", content))

    @work(exclusive=True, group="picker")
    async def picker(self, kind, offset=0):
        session = self.active_session
        if kind == "sessions":
            rows = await self.request(f"sessions?limit=50&offset={offset}")
            items = [(f"{status(r['state'])}   {r['session']}   {r['title']}", r) for r in rows or []]
            title = "会话"
        elif kind == "runs":
            rows = await self.request(f"sessions/{session}/runs?limit=50&offset={offset}")
            items = [(f"{status(r['state'])}    {r['text'][:120]}", r) for r in rows or []]
            title = "运行历史"
        elif kind == "jobs":
            rows = await self.request("jobs")
            items = [(f"{j['target']}   {j['profile']}    {j['job_id']}", j) for j in rows or []]
            title = "作业 · 选择查看状态与日志"
        elif kind == "models":
            models = await self.request("models")
            if models is None:
                return
            items = [("自动选择  ·  按模式匹配角色", "")]
            for alias, m in models.items():
                items.append((model_label(alias, m), "model:" + alias))
            title = "选择后续消息的模型"
        elif kind == "checkpoints":
            result = await self.request("checkpoints")
            if result is None:
                return
            items = [(checkpoint_line(point), point) for point in result["items"]]
            title = "任务断点 · 最近 50 个未结束的隔离任务"
        elif kind == "changes":
            changes = await self.request("changes")
            items = [(row["change_id"] + "   " + "、".join(f["path"] for f in row["files"]), row)
                     for row in changes or [] if not row["rolled_back"]]
            title = "可回滚的变更 · 选择后提交审批"
        elif kind == "predecessor":
            items = [("不关联前序任务", "")]
            if self.run_view.get("state") == "completed":
                rid = self.run_view["id"]
                items.append((f"当前选中   {rid}   {self.run_view.get('text', '')[:120]}", rid))
            items.extend((f"{r['session']}   {r['run_id']}   {r['title']}", r["run_id"])
                         for r in self.index_rows if r["state"] == "completed"
                         and r["run_id"] != self.run_view.get("id"))
            title = "下一条消息的前序任务  ·  隔离任务须通过审查，有修改时须已回写"
        elif kind == "parallel":
            groups = await self.request("parallel")
            items = []
            for g in groups or []:
                watch = g.get("watch") or {}
                note = "   ·   " + watch_badge(watch) if watch.get("state") in ("active", "attention") else ""
                items.append((f"{status(g['state'])}{note}   {g['title'][:100]}   ·   {len(g['tasks'])} 项   {g['id'][:10]}", g))
            items.append(("＋ 新建并行编码组", "new_parallel"))
            title = "并行任务组"
        elif kind == "reworks":
            items = [(f"{n} 次" + ("   当前上限" if n == self.max_reworks else ""), str(n)) for n in range(3)]
            title = "隔离任务自动返工上限  ·  每次测试仍需人工审批"
        elif kind == "profiles":
            profiles = await self.request("test-profiles")
            items = []
            for p in profiles or []:
                state = "可用" if p["available"] else "不可用"
                cmd = " ".join([p["command"], *p["args"]])
                items.append((f"{p['label']}  ·  {p['name']}   {state}  ·  {p['timeout_ms']} ms\n  {cmd}", p))
            title = "选择测试预设  ·  编码、隔离与手动测试"
        else:
            source = "tools?mode=code" if self.next_mode in CODING else "tools"
            test_name = "Python 单元测试" if self.test_profile == "python_unittest" else self.test_profile
            items = [("新建会话", "new_session"), ("使用指南 · Ctrl+K", "guide"), ("关于 Miao · 版本与许可", "about"),
                     ("模型与 API · 配置网关、密钥与默认模型", "model_setup"),
                     ("历史记录", "runs"), ("作业与日志", "jobs"),
                     ("切换消息模式 · F6", "toggle_team"), ("审批详情", "review"), ("继续或核对运行", "resume"),
                     ("工作区与受监督 Auto · 智能监督与自主工程 · F1", "workspace_panel"),
                     ("任务收件箱 · 待审批与暂停", "inbox"),
                     ("变量管理 · 查看引用或移除变量", "variables"),
                     ("能力管理 · 已受信插件、Skill、MCP 与变量绑定", "capabilities"),
                     ("跨应用任务 · 材料、权限与文件核验", "workflows"),
                     ("媒体工作台 · 生成任务、素材与 GPU", "media"),
                     ("会话知识库 · 跨会话与分支检索", "library"),
                     ("多模态知识库 · 资料与检索", "knowledge"),
                     ("项目记忆 · 核对、检索和遗忘", "recall"),
                     ("本机语音 · 朗读与转写", "voice"),
                     ("保存项目默认设置 · 隔离或单人、测试预设与返工次数", "save_preferences"),
                     ("运行回执", "receipts"), ("压缩当前会话", "compact"), ("取消当前运行 · F12", "cancel_run"),
                     ("查询项目符号", "symbols"), ("项目文件 · 浏览源码并跳转", "files"), ("刷新项目索引", "index"), ("选择测试预设", "profiles"),
                     ("语言服务 LSP · 定义、引用、类型与诊断", "lsp"), ("中断操作文件核对", "recovery"),
                     ("选择前序任务", "predecessor"), ("设置隔离返工上限", "reworks"),
                     ("运行监控 · Ctrl+O", "overview"),
                     ("并行任务组 · Ctrl+G", "parallel"), ("新建并行编码组", "new_parallel"), ("项目质量指标", "quality"),
                     ("项目质量趋势", "quality/history"), ("项目分析 · 递归任务与分层记忆", "study"),
                     ("任务断点", "checkpoints"), ("当前运行断点", "current_checkpoint"),
                     ("撤销阶段后暂停" if self.run_view.get("pause_after_step") else "本阶段通过后暂停", "stage_pause"),
                     ("Git 状态", "git/status"), ("Git 差异", "git/diff"), ("运行 " + test_name, "tests"),
                     ("暂停隔离任务 · F11", "pause_run"), ("隔离差异", "isolation"),
                     ("申请回写", "publish"), ("丢弃隔离副本", "discard"),
                     ("回滚变更", "changes"), ("选择模型", "models"), ("项目用量", "usage")]
            if session:
                items.append(("会话导出预览", f"sessions/{session}/export"))
            items += [(f"会话   {r['session']}  {r['title']}", r) for r in self.index_rows]
            title = "命令与能力"
        if offset:
            items.append(("‹ 上一页", offset - 50))
        if kind in ("sessions", "runs") and len(rows or []) == 50:
            items.append(("下一页 ›", offset + 50))
        if not items:
            self.notify("暂无" + title.split(" · ")[0])
            return

        def pick(result):
            if result is None:
                return
            if isinstance(result, int):
                self.picker(kind, result)
            elif kind == "models":
                self.model_choice = result
                self.model_has_tools = not result or models[result.removeprefix("model:")]["tools"]
                self.paint()
            elif kind == "predecessor":
                self.depends_on = result or None
                self.paint()
            elif kind == "reworks":
                self.max_reworks = int(result)
                self.paint()
            elif kind == "changes":
                self.manual("changes/" + result["change_id"] + "/rollback")
            elif kind == "profiles":
                if result["available"]:
                    self.test_profile = result["name"]
                    self.paint()
                    self.notify("已选择 " + plain(result["label"]))
                else:
                    self.notify("此测试预设在当前机器不可用")
            elif isinstance(result, str):
                if result in ("models", "changes", "profiles", "predecessor", "reworks", "parallel", "checkpoints"):
                    self.picker(result)
                elif result == "team_models":
                    def assign(routes):
                        if routes is not None:
                            self.team_models = routes
                            self.paint()
                    self.push_screen(TeamModels(catalog, self.team_models), assign)
                elif result == "study":
                    self.push_screen(ProjectStudy())
                elif result == "tests":
                    self.manual(result)
                elif result in ("symbols", "files", "lsp", "recovery", "index", "isolation", "publish", "discard"):
                    self.project_action(result)
                elif result in ("usage", "quality") or "/" in result:
                    self.inspect_project(result, next(title for title, value in items if value == result))
                else:
                    self.run_worker(self.run_action(result))
            elif kind == "checkpoints":
                self.open_checkpoint(result["run_id"])
            elif kind == "parallel":
                self.open_group(result["id"])
            elif kind == "jobs":
                self.push_screen(JobLog(result))
            elif kind == "runs":
                self.choose_session(session, result, history=True)
            elif "session" in result:
                self.choose_session(result["session"], {"id": result["run_id"]})
            else:
                self.push_screen(Details(result["name"], dump(result)))
        picker = Picker(title, items)
        await self.push_screen(picker, pick)
        if kind == "palette":
            # Help and local actions are usable even while the daemon is reconnecting.
            requests = [self.request(source, quiet=True), self.request("skills", quiet=True)]
            if self.next_mode == "team":
                requests.append(self.request("models", quiet=True))
            tools, skills, *models = await asyncio.gather(*requests)
            if self.screen is not picker:
                return
            catalog = (models[0] if models else None) or {}
            extra = [("团队模型 · 规划与成员顺序", "team_models")] if len(catalog)>1 else []
            for label, group in (("工具", tools), ("技能", skills)):
                extra.extend((f"{label}   {v['name']}   {v['description']}", v) for v in group or [])
            picker.append_rows(extra)

    @work(group="operations")
    async def action_compact(self):
        if self.run_view:
            info = await self.request(f"sessions/{self.active_session}/compact", {})
            if info:
                self.push_screen(Details("压缩结果", dump(info)))
                self.watch_run()


def main():
    parser = argparse.ArgumentParser(description="Miao · AgentFlow 终端")
    parser.add_argument("--port", type=int, default=int(os.environ.get("MIAO_PORT", "8722")))
    parser.add_argument("--session")
    args = parser.parse_args()
    token = os.environ.get("MIAO_DAEMON_TOKEN")
    if args.session is not None and not re.fullmatch("[a-zA-Z0-9_-]{1,96}", args.session):
        parser.error("会话名应为 1 至 96 个英文字母、数字、连字符或下划线")
    if not token:
        parser.error("请先设置 MIAO_DAEMON_TOKEN")
    MiaoApp(token, args.port, args.session).run()


if __name__ == "__main__":
    main()
