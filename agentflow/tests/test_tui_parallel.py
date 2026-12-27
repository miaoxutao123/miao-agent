"""Exercise parallel workflow with the same HTTP requests as the terminal client."""
import json
import unittest

import httpx

from miao.tui import MiaoApp
from miao.tui_adaptive import TaskGraph, Edges
from miao.tui_monitor import WatchPanel, WatchSetup
from miao.tui_merge import BlockMerge
from miao.tui_project import SourceFile, Symbols, progress_text
from miao.tui_merge import ManualMerge, baseline_lines
from miao.tui_checkpoints import Checkpoint
from miao.tui_parallel import SplitTask, RetryMember, MergePreview, NewParallel, ParallelBoard, quality_text, tasks_from_lines
from miao.tui_views import Details, Picker
from test_tui import click_ready, command, mounted_screen, response, until


def item(key):
    return {"id": key, "text": f"修改 {key}", "run_id": key, "session": key,
            "state": "completed", "verdict": "pass", "files": ["shop.py"], "depends_on": []}


class GroupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.posts = []
        self.point = dict(run_id="pause", session="demo", state="paused", action="resume", at=12345,
                          step_id="edit-2", title="处理南区", seq=7, files=1, steps=3, reason="上个阶段已通过",
                          completed=1, total=3)
        self.mode = "paused"
        self.after = False
        self.full_sources = False
        self.group = {"id": "gid", "state": "ready_to_merge", "title": "价格更新", "concurrency": 2,
                      "test_profile": "python_unittest", "tasks": [item("A"), item("B")], "integration": None,
                      "quality": {"runs": 2, "finished": 2, "full_passed": 2, "reviewed": 2,
                                  "rework_passed": 0, "first_pass_rate": 1, "test_coverage": 1, "review_pass_rate": 1,
                                  "rework_success_rate": None, "total_tokens": 1000, "cost_micros": None}}
        self.app = MiaoApp("test", transport=httpx.MockTransport(self.handle))

    def handle(self, req):
        path = req.url.path[4:]
        if req.method == "POST":
            self.posts.append((path, json.loads(req.content)))
        if path == "checkpoints":
            return response({"items": [self.point]})
        if path == "runs/pause/checkpoints":
            return response({"current": self.point, "history": [self.point | {"kind": "milestone"}]})
        if path == "runs/pause/pause":
            self.after = self.posts[-1][1]["after_step"]
        if path == "runs/pause/resume" and self.point["seq"] == 9:
            self.point["seq"] = 10
            return response({"error": "active run or stale checkpoint"}, status=409)
        if path in ("runs/pause", "runs/pause/pause", "runs/pause/resume"):
            return response({"id": "pause", "session": "demo", "mode": "isolated",
                             "pause_after_step": self.after, "state": self.mode})
        if path == "parallel/gid/watch":
            if req.method == "POST":
                data = self.posts[-1][1]
                if data["action"] == "start":
                    self.group["watch"] = data | dict(state="active", id="watch1", started_at=100,
                        expires_at=3700, used=1, history=[dict(at=102, task="A", name="edit_files",
                            run_id="A", operation_id="approved", paths=data["paths"])])
                else:
                    self.group["watch"]["state"] = "stopped"
            return response(self.group["watch"])
        if path == "parallel/gid/decompose":
            self.plan = {"task": "A", "run_id": "A", "decomposition_id": "split", "reason": "分别处理两个区域",
                         "previous_edits": [{"path": "north.py", "line": 1, "baseline": "n = 0", "failed": "n = 9"}],
                         "revision": 0, "planner_model": "reader", "max_tasks": 4, "downstream": ["B"],
                         "tasks": [{"id": i, "text": name, "depends_on": []} for i, name in [("C", "北区"), ("D", "南区")]]}
            return response(self.plan)
        if path == "parallel/gid/retry" and "decomposition_id" in self.posts[-1][1]:
            payload = self.posts[-1][1]
            self.group["decompositions"] = [self.plan | {"original": self.group["tasks"][0],
                                                          "revision": 1, "tasks": payload["tasks"], "leaves": ["D"]}]
            self.group.update(revision=1, tasks=[item("C"), item("D"), item("B")])
            return response(self.group)
        if path == "workspace":
            return response({"workspace": "/example"})
        if path == "models":
            return response({"worker": {"tools": True}, "reader": {"tools": False}})
        if path == "parallel/plan":
            return response(self.posts[-1][1] | {"model": "reader",
                "tasks": [{"id": "A", "text": "订单", "depends_on": []},
                          {"id": "B", "text": "购物车", "depends_on": ["A"]}],
                "evidence": [{"name": "pay", "path": "src/shop.py", "line": 1, "snippet": "def pay():"}]})
        if path == "quality/history":
            return response({"runs": [{"run_id": "abc", "state": "completed", "at": 100, "models": ["worker"], "test_profile": "pytest",
                                       "first_passed": False, "review_passed": True, "full_passed": True,
                                       "elapsed_s": 12, "cost_micros": None, "total_tokens": 34, "reworked": True}]})
        if path == "parallel/gid/revise":
            payload = self.posts[-1][1]
            self.group["tasks"][1]["depends_on"] = payload["dependencies"]["B"]
            self.group["tasks"].append(item("C") | payload["add"][0])
            self.group.update(revision=2, amendments=[payload | {"revision": 2}])
            return response(self.group)
        if path == "parallel/gid/repair":
            return response({"planner_model": "reader", "repair_id": "p1", "reason": "优惠存在误差",
                             "text": "修正价格", "depends_on": []})
        if path == "parallel/gid/retry":
            self.group["tasks"][0].update(state="waiting", run_id="retry", can_retry=False,
                                           history=[item("A")], attempt=2)
            self.group.update(retries_left=1, state="waiting")
            return response(self.group)
        if path == "runs/A/events":
            if self.group.get("live") and req.url.params["after"] == "4":
                return response([{"at": 121, "seq": 5, "kind": "approval", "body": {"actor": "watch", "allowed": True}}])
            return response([{"at": 120, "seq": 4, "kind": "review", "body": {"verdict": "changes_requested"}}])
        if path == "project/tree":
            return response({"files": [{"path": "src/shop.py", "language": "python", "lines": 2}], "truncated": False})
        if path == "project/file":
            self.assertEqual(req.url.params["path"], "src/shop.py")
            if getattr(self, "large_file", False):
                line = int(req.url.params["line"])
                start = max(1, line - 20)
                return response({"path": "src/shop.py", "start_line": start, "total_lines": 5000,
                                 "language": "python", "lines": [f"n = {i}" for i in range(start, min(5001, line + 100))]})
            return response({"path": "src/shop.py", "start_line": 1, "total_lines": 2,
                             "language": "python", "lines": ["def pay():", "    return 3"]})
        if path == "project/lsp":
            self.assertEqual(req.url.params["line"], "2")
            self.assertEqual(req.url.params["column"], "5")
            return response({"available": True, "server": "sample", "hover": "integer", "definitions": [],
                             "references": [], "diagnostics": [], "diagnostics_ready": True, "truncated": False})
        if path in ("sessions", "tools", "skills") or path.endswith("/events"):
            return response([])
        if path == "parallel":
            return response(self.group if req.method == "POST" else [self.group])
        if path == "parallel/gid":
            return response(self.group)
        if path == "parallel/gid/diff" and self.full_sources:
            return response({"conflicts": ["shop.py"], "files": [{"path": "shop.py", "conflict": True,
                "blocks": [{"conflict": False, "merged": "cost = "},
                           {"base": "0", "conflict": True, "variants": {"A": "1", "B": "2"}},
                           {"conflict": False, "merged": "\r\n"}],
                "base_text": "cost = 0\r\n", "base_sha256": "before", "agents": ["A", "B"], "diff": "", "variants": [
                {"agent": "A", "diff": "+1", "text": "cost = 1\r\n", "sha256": "one"},
                {"agent": "B", "diff": "+2", "text": "cost = 2\r\n", "sha256": "two"}]}]})
        if path == "parallel/gid/diff":
            return response({"conflicts": ["shop.py"], "files": [{"path": "shop.py", "conflict": True,
                "agents": ["A", "B"], "diff": "", "variants": [{"agent": "A", "diff": "+1"}, {"agent": "B", "diff": "+2"}]}]})
        if path == "parallel/gid/integrate":
            self.group.update(integration=item("merge"), state="reviewed")
            return response(self.group)
        for action, state in (("resume", "running"), ("cancel", "cancelled"), ("discard", "discarded")):
            if path == "parallel/gid/" + action:
                self.group["state"] = state
                return response(self.group)
        if path == "runs/merge":
            return response({"id": "merge", "state": "completed", "mode": "isolated",
                             "parallel": {"id": "gid", "task": None}})
        self.fail(path)

    async def asyncTearDown(self):
        await self.app.http.aclose()

    def test_disagreement(self):
        review = {"verdict": "changes_requested", "votes": [
            {"model": "worker", "verdict": "pass", "summary": "验证通过"},
            {"model": "reader", "verdict": "changes_requested", "summary": "类型不符"}]}
        output = progress_text({"review": review}).plain
        self.assertIn("worker · 通过", output)
        self.assertIn("reader · 需修改", output)
        self.assertIn("类型不符", output)

    def test_model_metadata(self):
        from miao.tui_team import model_label
        label = model_label("sample", dict(tools=True, window_tokens=262144, queued=2,
            price=dict(input_micros_per_million=1500000, output_micros_per_million=3000000)))
        self.assertIn("排队 2 · 窗口 262,144 · 每百万 Token 输入 1.5 / 输出 3", label)
        self.assertIn("未定价", model_label("local", dict(tools=False, price=None)))
        for tools, capability in ((True, "工具可用"), (False, "仅文本")):
            for name, remote, strata in (("qwen4", False, True), ("custom", False, False),
                                         ("qwen4", True, False), ("cloud", True, False)):
                with self.subTest(name=name, remote=remote, tools=tools):
                    info = dict(tools=tools, local_endpoint=not remote, local_strata=strata)
                    self.assertEqual(model_label(name, info), f"{name} · {capability} · 排队 0")
        self.assertIn("经代理连接", model_label("cloud", dict(tools=True, via_proxy=True)))

    def test_spec_and_billing(self):
        self.assertEqual(baseline_lines([{"diff": "@@ -1 +1 @@\n-old\n+new"}]), "    1  old")
        spec = tasks_from_lines("a: 北区\nb：南区\nc[a,b]: 合计")
        self.assertEqual(spec[2], {"id": "c", "text": "合计", "depends_on": ["a", "b"]})
        for invalid in ("a: 只一项", "A: 你好\nB: ", "A\nB", "ID.1: 测试\nB: 测试"):
            with self.assertRaises(ValueError):
                tasks_from_lines(invalid)
        text = quality_text(self.group["quality"]).plain
        self.assertIn("1,000 tokens", text)
        self.assertIn("费用 —", text)
        self.assertIn("首次通过 100%", text)
        self.assertIn("返工成功 —", text)

    async def test_create_resolve_and_select_integration(self):
        app = self.app
        async with app.run_test(size=(80, 24)) as pilot:
            await command(app, pilot, "新建并行编码组")
            await until(lambda: isinstance(app.screen, NewParallel))
            app.screen.query_one("#group-title").value = "价格更新"
            app.screen.query_one("#group-spec").text = "A: 订单\nB: 购物车"
            await pilot.click("#create-group")
            await until(lambda: isinstance(app.screen, ParallelBoard))
            self.assertEqual(self.posts[0][0], "parallel")
            self.assertEqual(self.posts[0][1]["tasks"][0]["id"], "A")
            await pilot.press("d")
            await until(lambda: isinstance(app.screen, MergePreview))
            self.assertTrue(app.screen.query_one("#integrate").disabled)
            self.assertFalse(app.screen.query("#manual-merge"))
            self.assertIn("+2", str(app.screen.query_one("#merge-diff").content))
            await pilot.click("#resolve")
            await until(lambda: isinstance(app.screen, Picker))
            app.screen.query_one("#search").value = "←   B"
            await pilot.pause()
            await pilot.press("enter")
            await mounted_screen(app, MergePreview)
            self.assertFalse(app.screen.query_one("#integrate").disabled)
            self.assertIn("采用 B", str(app.screen.query_one("#merge-diff").content))
            self.assertEqual(len(self.posts), 1)
            await pilot.click("#integrate")
            await until(lambda: app.run_view.get("parallel"))
            self.assertEqual(self.posts[1:], [("parallel/gid/integrate", {"resolutions": {"shop.py": "B"}})])
            self.assertEqual(app.active_session, "merge")
            await pilot.press("ctrl+g", "d")
            await until(lambda: isinstance(app.screen, MergePreview))
            self.assertFalse(app.screen.query("#integrate"))

    async def test_manual_merge_binds_all_inputs(self):
        self.full_sources = True
        app = self.app
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("ctrl+g", "enter")
            await until(lambda: isinstance(app.screen, ParallelBoard))
            await pilot.press("d")
            await until(lambda: isinstance(app.screen, MergePreview))
            panel = app.screen
            await pilot.click("#manual-merge")
            await until(lambda: isinstance(app.screen, ManualMerge))
            await pilot.pause()
            sources = str(app.screen.query_one("#merge-originals").content)
            self.assertTrue(all("cost = " + x in sources for x in "012"))
            await pilot.click("#seed")
            await until(lambda: isinstance(app.screen, Picker))
            app.screen.query_one("#search").value = "B"
            await pilot.pause()
            await pilot.press("enter")
            await until(lambda: isinstance(app.screen, ManualMerge))
            field = app.screen.query_one("#merge-edit")
            self.assertEqual(field.text, "cost = 2\r\n")
            await pilot.click("#blocks")
            await until(lambda: isinstance(app.screen, BlockMerge))
            self.assertTrue(app.screen.query_one("#generate").disabled)
            await pilot.click("#select-version")
            await until(lambda: isinstance(app.screen, Picker))
            app.screen.query_one("#search").value = "A"
            await pilot.pause()
            await pilot.press("enter")
            await pilot.press("0", "1")
            self.assertEqual(app.screen.choices, {1: "A"})
            await pilot.click("#generate")
            await until(lambda: isinstance(app.screen, ManualMerge))
            self.assertEqual(field.text, "cost = 1\r\n")
            field.text = "cost = 3\r\n"
            await pilot.click("#save-resolution")
            await until(lambda: app.screen is panel)
            self.assertEqual(self.posts, [])
            self.assertIn("cost = 3", str(panel.query_one("#merge-diff").content))
            await pilot.click("#manual-merge")
            await pilot.press("escape")
            self.assertEqual(self.posts, [])
            await pilot.click("#integrate")
            await until(lambda: app.run_view.get("parallel"))
            manual = {"text": "cost = 3\r\n", "base_sha256": "before", "variants_sha256": {"A": "one", "B": "two"}}
            self.assertEqual(self.posts, [("parallel/gid/integrate", {"resolutions": {"shop.py": manual}})])

    async def test_edit_plan_and_review_routing(self):
        app = self.app
        async with app.run_test(size=(80, 24)) as pilot:
            await command(app, pilot, "新建并行编码组")
            await until(lambda: isinstance(app.screen, NewParallel))
            panel = app.screen
            panel.query_one("#group-title").value = "更新订单"
            self.assertFalse(panel.query_one("#auto-retry").value)
            await pilot.click("#auto-retry")
            await pilot.click("#plan-group")
            await until(lambda: panel.preview)
            self.assertEqual(len(self.posts), 1)
            self.assertIs(self.posts[0][1]["auto_retry"], True)
            self.assertEqual(panel.query_one("#group-spec").text, "A: 订单\nB[A]: 购物车")
            await click_ready(app, pilot, panel, "#evidence")
            evidence = await mounted_screen(app, Details, "规划依据")
            self.assertIn("src/shop.py", str(evidence.query_one("#details").content))
            await pilot.press("escape")
            panel.query_one("#group-spec").text = "A: 订单\nB[A]: 修改购物车"
            for target, model in (("复核模型", "reader"), ("交叉复核模型", "worker"), ("B 编码模型", "worker")):
                await click_ready(app, pilot, panel, "#assign-model")
                picker = await mounted_screen(app, Picker, "选择分配对象")
                picker.query_one("#search").value = target
                await pilot.pause()
                await pilot.press("enter")
                await until(lambda: isinstance(app.screen, Picker) and app.screen.heading == "选择模型")
                if model == "worker":
                    self.assertNotIn("reader", [m[1] for m in app.screen.rows])
                app.screen.query_one("#search").value = model
                await pilot.pause()
                await pilot.press("enter")
                await until(lambda: app.screen is panel)
            self.assertEqual(panel.routing["audit"], "worker")
            await pilot.click("#create-group")
            await until(lambda: isinstance(app.screen, ParallelBoard))
            self.assertEqual([p for p, _ in self.posts], ["parallel/plan", "parallel"])
            payload = self.posts[-1][1]
            self.assertEqual(self.posts[0][1]["message_id"], payload["message_id"])
            self.assertIs(payload["auto_retry"], True)
            self.assertEqual(payload["audit_model"], "worker")
            self.assertEqual(payload["review_model"], "reader")
            self.assertEqual(payload["tasks"][1], {"id": "B", "text": "修改购物车", "depends_on": ["A"], "model": "worker"})

    async def test_adjust_preview_and_repair(self):
        self.group.update(state="blocked", revision=1, can_revise=True, retries_left=2)
        self.group["tasks"][0].update(state="blocked", verdict=None, can_retry=True)
        self.group["tasks"][1].update(state="queued", run_id=None, can_rewire=True)
        app = self.app
        async with app.run_test(size=(80, 24)) as pilot:
            await command(app, pilot, "项目质量趋势")
            await until(lambda: isinstance(app.screen, Details))
            self.assertIn("已返工", str(app.screen.query_one("#details").content))
            for control, value in [("#history-model", "worker"), ("#history-profile", "pytest")]:
                await pilot.pause()
                await pilot.click(control)
                await until(lambda: isinstance(app.screen, Picker))
                app.screen.query_one("#search").value = value
                await pilot.pause()
                await pilot.press("enter")
                await until(lambda: isinstance(app.screen, Details))
            self.assertIn("1/1 通过", str(app.screen.query_one("#details").content))
            app.screen.query_one("#quality-filter").value = "unknown-name"
            await pilot.pause()
            self.assertIn("没有匹配", str(app.screen.query_one("#details").content))
            await pilot.press("escape", "ctrl+g", "enter")
            await until(lambda: isinstance(app.screen, ParallelBoard))
            board = app.screen
            await pilot.press("e")
            await until(lambda: isinstance(app.screen, TaskGraph))
            field = app.screen.query_one("#adjust")
            field.text = "C[B]: 修改折扣\nB[C]"
            await pilot.pause()
            self.assertTrue(app.screen.query_one("#apply-revision").disabled)
            field.text = "C[A]: 修改折扣"
            await pilot.pause()
            await pilot.click("#edges")
            await until(lambda: isinstance(app.screen, Picker))
            await pilot.press("enter")
            await until(lambda: isinstance(app.screen, Edges))
            app.screen.query_one("#parents").deselect_all().select("C")
            await pilot.click("#set-edges")
            await until(lambda: isinstance(app.screen, TaskGraph))
            await pilot.pause()
            self.assertIn("B[C]", field.text)
            self.assertIn("第 3 层", str(app.screen.query_one("#dag").content))
            await pilot.click("#apply-revision")
            await until(lambda: app.screen is board)
            self.assertEqual(self.posts[0][1]["revision"], 1)
            self.assertEqual(self.posts[0][1]["dependencies"], {"B": ["C"]})
            await pilot.press("g")
            graph = await mounted_screen(app, TaskGraph)
            await click_ready(app, pilot, graph, "#group-log")
            await until(lambda: isinstance(app.screen, Details))
            self.assertIn("新增 C", str(app.screen.query_one("#details").content))
            await pilot.press("escape", "escape", "r")
            await until(lambda: isinstance(app.screen, RetryMember))
            await pilot.click("#repair")
            await until(lambda: isinstance(app.screen, Picker))
            await pilot.press("enter")
            await until(lambda: isinstance(app.screen, Details))
            self.assertIn("优惠存在误差", str(app.screen.query_one("#details").content))
            await pilot.click("#confirm")
            await until(lambda: isinstance(app.screen, RetryMember))
            self.assertEqual(app.screen.query_one("#retry-text").text, "修正价格")
            self.assertEqual(len(self.posts), 2)
            await pilot.click("#retry-task")
            await until(lambda: app.screen is board)
            self.assertEqual(self.posts[-1][1]["repair_id"], "p1")

    async def test_subgraph_editor(self):
        self.group.update(state="blocked", revision=0, retries_left=1)
        self.group["tasks"][0].update(state="blocked", verdict=None, can_retry=True, can_decompose=True)
        app = self.app
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("ctrl+g", "enter")
            await until(lambda: isinstance(app.screen, ParallelBoard))
            board = app.screen
            await pilot.press("r")
            await until(lambda: isinstance(app.screen, RetryMember))
            await pilot.pause()
            await pilot.click("#decompose")
            await until(lambda: isinstance(app.screen, Picker))
            app.screen.query_one("#search").value = "reader"
            await pilot.pause()
            await pilot.press("enter")
            await until(lambda: isinstance(app.screen, SplitTask))
            self.assertEqual(self.posts[0][1]["model"], "reader")
            self.assertEqual(len(self.posts), 1)
            await pilot.pause()
            await pilot.click("#split-proof")
            await until(lambda: isinstance(app.screen, Details))
            self.assertIn("n = 9", str(app.screen.query_one("#details").content))
            await pilot.press("escape")
            await mounted_screen(app, SplitTask)
            field = app.screen.query_one("#split-spec")
            field.text = "C[D]: 北区\nD[C]: 南区"
            await pilot.pause()
            self.assertTrue(app.screen.query_one("#start-split").disabled)
            field.text = "C: 北区\nD[C]: 调整南区"
            await pilot.pause()
            self.assertIn("D → B", str(app.screen.query_one("#split-graph").content))
            await pilot.click("#split-model")
            await until(lambda: isinstance(app.screen, Picker))
            await pilot.press("enter")
            await until(lambda: isinstance(app.screen, Picker) and "子任务编码" in app.screen.heading)
            app.screen.query_one("#search").value = "worker"
            await pilot.pause()
            await pilot.press("enter")
            split = await mounted_screen(app, SplitTask)
            await click_ready(app, pilot, split, "#start-split")
            await until(lambda: app.screen is board)
            self.assertEqual(self.posts[-1], ("parallel/gid/retry", {"task": "A", "run_id": "A", "decomposition_id": "split",
                "tasks": [{"id": "C", "text": "北区", "depends_on": [], "model": "worker"},
                          {"id": "D", "text": "调整南区", "depends_on": ["C"]}]}))
            await pilot.press("g")
            graph = await mounted_screen(app, TaskGraph)
            await click_ready(app, pilot, graph, "#group-log")
            await until(lambda: isinstance(app.screen, Details))
            self.assertIn("A · 已拆解", str(app.screen.query_one("#details").content))

    async def test_verified_restore_and_stage_pause(self):
        app = self.app
        async with app.run_test(size=(80, 24)) as pilot:
            await command(app, pilot, "任务断点")
            await until(lambda: isinstance(app.screen, Picker) and "任务断点" in app.screen.heading)
            await pilot.press("enter")
            await until(lambda: isinstance(app.screen, Checkpoint))
            self.assertIn("阶段完成", str(app.screen.query_one("#checkpoint-info").content))
            await pilot.pause()
            await pilot.click("#checkpoint-action")
            await until(lambda: app.run_view.get("id") == "pause")
            self.assertEqual(self.posts, [("runs/pause/resume", {"checkpoint_seq": 7})])
            self.point.update(action="restore", state="unknown", seq=9, reason="工具回执未确认")
            await command(app, pilot, "当前运行断点")
            panel = await mounted_screen(app, Checkpoint)
            await click_ready(app, pilot, panel, "#checkpoint-action")
            await mounted_screen(app, Details, "核验并恢复")
            self.assertEqual(len(self.posts), 1)
            await pilot.press("escape")
            await until(lambda: app.screen is panel)
            self.assertEqual(len(self.posts), 1)
            await click_ready(app, pilot, panel, "#checkpoint-action")
            dialog = await mounted_screen(app, Details, "核验并恢复")
            self.assertEqual(len(self.posts), 1)
            await click_ready(app, pilot, dialog, "#confirm")
            await until(lambda: isinstance(app.screen, Checkpoint) and app.screen.item["seq"] == 10)
            self.assertEqual(self.posts[-1], ("runs/pause/resume", {"checkpoint_seq": 9, "verify_receipt": True}))
            self.assertEqual(len(self.posts), 2)
            self.mode = "waiting"
            await click_ready(app, pilot, app.screen, "#checkpoint-action")
            dialog = await mounted_screen(app, Details, "核验并恢复")
            self.assertEqual(len(self.posts), 2)
            await click_ready(app, pilot, dialog, "#confirm")
            await until(lambda: app.run_view.get("state") == "waiting")
            self.assertEqual(self.posts[-1], ("runs/pause/resume", {"checkpoint_seq": 10, "verify_receipt": True}))
            await command(app, pilot, "本阶段通过后暂停")
            await until(lambda: self.after)
            await command(app, pilot, "撤销阶段后暂停")
            await until(lambda: not self.after)

    async def test_retry_and_activity(self):
        self.group.update(state="blocked", retries_left=2)
        self.group["tasks"][0].update(state="blocked", verdict=None, can_retry=True, analysis={"summary": "失败依据"})
        app = self.app
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("ctrl+g", "enter")
            await until(lambda: isinstance(app.screen, ParallelBoard))
            await pilot.press("r")
            retry = await mounted_screen(app, RetryMember)
            self.assertIsInstance(app.screen, RetryMember)
            self.assertIn("失败依据", str(app.screen.query_one("#retry-reason").content))
            app.screen.query_one("#retry-text").text = "修复订单"
            await pilot.click("#retry-model")
            await until(lambda: isinstance(app.screen, Picker))
            app.screen.query_one("#search").value = "worker"
            await pilot.pause()
            await pilot.press("enter")
            await click_ready(app, pilot, retry, "#retry-task")
            await until(lambda: self.group["state"] == "waiting")
            self.assertEqual(self.posts, [("parallel/gid/retry", {"task": "A", "text": "修复订单", "model": "worker",
                                                                   "run_id": "A", "depends_on": []})])
            await pilot.press("t")
            await until(lambda: isinstance(app.screen, Picker))
            self.assertIn("复核需要修改", app.screen.rows[0][0])
            self.assertEqual("A", app.screen.rows[0][1]["run_id"])

    async def test_monitor_scope_stop_and_strategy(self):
        self.group.update(state="waiting", watch={"state": "off"}, revision=3)
        cause = dict(label="断言失败", evidence="test_south", key="fixture")
        decisions = [dict(label=s, cause=cause, reason="复查断言", run_id=f"r{i}", streak=i)
                     for i, s in enumerate(("回执纠偏", "追踪调用链", "停止自动重试"), 1)]
        self.group["tasks"][0].update(attempt=3, history=[{"strategy": s} for s in decisions[:2]],
                                      strategy=decisions[-1], analysis=dict(cause=cause))
        app = self.app
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("ctrl+g", "enter", "a")
            await until(lambda: isinstance(app.screen, Details))
            await pilot.pause()
            text = str(app.screen.query_one("#details").content)
            for word in ("断言失败", "test_south", "回执纠偏", "追踪调用链", "停止自动重试"):
                self.assertIn(word, text)
            await pilot.press("escape", "w")
            await until(lambda: isinstance(app.screen, WatchPanel))
            await pilot.pause()
            panel = app.screen
            await pilot.click("#start-watch")
            await until(lambda: isinstance(app.screen, WatchSetup))
            await pilot.pause()
            setup = app.screen
            setup.query_one("#watch-files").text = "src/*.py"
            await pilot.click("#verify")
            self.assertIs(app.screen, setup)
            setup.query_one("#watch-files").text = "src/shop.py"
            await click_ready(app, pilot, setup, "#verify")
            await until(lambda: isinstance(app.screen, Details))
            await pilot.pause()
            self.assertIn("在本机运行测试", str(app.screen.query_one("#details").content))
            self.assertEqual(self.posts, [])
            await pilot.click("#confirm")
            await until(lambda: app.screen is panel and panel.watch["state"] == "active")
            await pilot.pause()
            self.assertIn("approved", str(panel.query_one("#watch-details").content))
            self.assertEqual(self.posts[0], ("parallel/gid/watch", dict(action="start", revision=3,
                 paths=["src/shop.py"], minutes=60, max_approvals=12, test_profile="python_unittest")))
            await pilot.click("#stop-watch")
            await until(lambda: isinstance(app.screen, Details))
            await pilot.pause()
            self.assertEqual(len(self.posts), 1)
            await pilot.click("#confirm")
            await until(lambda: app.screen is panel and panel.watch["state"] == "stopped")
            await pilot.pause()
            self.assertEqual(self.posts[1], ("parallel/gid/watch", {"action": "stop", "id": "watch1"}))
            await pilot.press("escape")
            self.assertIn("已停止", str(app.screen.query_one("#group-info").content))

    async def test_monitor_activity_refresh(self):
        self.group.update(state="running", live=True)
        app = self.app
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("ctrl+g", "enter", "t")
            await until(lambda: isinstance(app.screen, Picker) and "时间线" in app.screen.heading)
            await pilot.pause()
            view = app.screen
            view.query_one("#search").value = "批准"
            await pilot.pause()
            view.refresh_events()
            await until(lambda: len(view.rows) == 2)
            await pilot.pause()
            self.assertEqual(len(view.matches), 1)
            self.assertIn("值守自动批准", view.matches[0][0])
            self.assertEqual(view.cursors["A"], 5)

    async def test_source_segments(self):
        self.large_file = True
        app = self.app
        async with app.run_test(size=(80, 24)) as pilot:
            await command(app, pilot, "项目文件")
            await until(lambda: isinstance(app.screen, Picker))
            await pilot.press("enter")
            await until(lambda: isinstance(app.screen, SourceFile) and getattr(app.screen, "total", 0) == 5000)
            for key, number in [("alt+right", 101), ("alt+end", 5000), ("alt+home", 1)]:
                await pilot.press(key)
                await until(lambda: app.screen.line == number)
                self.assertIn(f"n = {number}", str(app.screen.query_one("#file-content").content))

    async def test_jump_source_and_lsp(self):
        app = self.app
        async with app.run_test(size=(80, 24)) as pilot:
            await command(app, pilot, "项目文件")
            await until(lambda: isinstance(app.screen, Picker) and "项目文件" in app.screen.heading)
            await pilot.press("enter")
            await until(lambda: isinstance(app.screen, SourceFile))
            await until(lambda: "return 3" in str(app.screen.query_one("#file-content").content))
            app.screen.query_one("#go-line").value = "2:5"
            await pilot.press("enter")
            await until(lambda: app.screen.line == 2)
            await pilot.click("#semantic")
            await until(lambda: isinstance(app.screen, Symbols))
            await until(lambda: "integer" in str(app.screen.query_one("#symbols").content))
            self.assertEqual(self.posts, [])

    async def test_resume_cancel_and_cleanup_require_confirmation(self):
        self.group["state"] = "paused"
        app = self.app
        async with app.run_test(size=(120, 35)) as pilot:
            await pilot.press("ctrl+g", "enter")
            board = await mounted_screen(app, ParallelBoard)
            await click_ready(app, pilot, board, "#resume-group")
            await until(lambda: board.group["state"] == "running")
            self.assertTrue(board.query_one("#discard-group").disabled)
            await click_ready(app, pilot, board, "#cancel-group")
            await mounted_screen(app, Details, "取消任务组")
            await pilot.press("escape")
            await until(lambda: app.screen is board)
            self.assertEqual(len(self.posts), 1)
            await click_ready(app, pilot, board, "#cancel-group")
            dialog = await mounted_screen(app, Details, "取消任务组")
            self.assertEqual(len(self.posts), 1)
            await click_ready(app, pilot, dialog, "#confirm")
            await until(lambda: board.group["state"] == "cancelled")
            await click_ready(app, pilot, board, "#discard-group")
            dialog = await mounted_screen(app, Details, "清理整组副本")
            self.assertEqual(len(self.posts), 2)
            await click_ready(app, pilot, dialog, "#confirm")
            await until(lambda: self.group["state"] == "discarded")
            self.assertEqual([p for p, _ in self.posts], ["parallel/gid/resume", "parallel/gid/cancel",
                                                         "parallel/gid/discard"])
