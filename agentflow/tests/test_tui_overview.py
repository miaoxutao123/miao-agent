"""Offline monitoring, scheduled delegation and comparison using the real terminal UI."""
from datetime import datetime, timedelta
import json
import unittest

import httpx

from miao.tui import MiaoApp
from miao.tui_adaptive import Contest, QualityHistory
from miao.tui_monitor import WatchPanel, WatchSchedule, WatchSetup
from miao.tui_overview import Overview
from miao.tui_comparison import PatchPair, same_patch
from miao.tui_inspect import Trail, trace
from miao.tui_monitor import verification_text
from miao.tui_parallel import ParallelBoard, NewParallel
from miao.tui_views import Details, Picker
from test_tui import command, response, until
from test_tui_parallel import item


class OverviewTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.posts = []
        self.group = {"id": "monitor", "title": "账户额度", "deferred": True, "state": "paused", "revision": 0,
                      "watch": {"state": "off"}, "tasks": [item(k) | {"model": "worker"} for k in ("seed", "core")],
                      "test_profile": "python_unittest", "auto_retry": True, "retries_left": 3, "max_retries": 3,
                      "integration": None, "concurrency": 2, "quality": {"runs": 2, "finished": 2, "full_passed": 2,
                          "reviewed": 2, "rework_passed": 0}}
        self.app = MiaoApp("offline", transport=httpx.MockTransport(self.handle))

    async def asyncTearDown(self):
        await self.app.http.aclose()

    def handle(self, req):
        path = req.url.path[4:]
        if req.method == "POST":
            self.posts.append((path, json.loads(req.content)))
        if path == "parallel":
            return response(self.group if req.method == "POST" else [*getattr(self, "peers", []), self.group])
        if path == "parallel/monitor":
            return response(self.group)
        if path == "parallel/monitor/watch":
            data = self.posts[-1][1]
            self.group["watch"] = dict(data, id="active", state="active", used=0, history=[],
                started_at=data["start_at"], next_start_at=data["start_at"], expires_at=data["start_at"] + 3600)
            return response(self.group["watch"])
        if path == "models":
            return response({"worker": {"tools": True, "reliability": {"completed": 4, "failed": 1, "unknown": 0}}, "other": {"tools": True, "via_proxy": True, "retry_at": 2099912345},
                             "critic": {"tools": False}})
        if path == "usage":
            return response({"project": "sample", "budget_micros": None, "reserved_micros": 0,
                 "spent_micros": 0, "models": [dict(model="worker", requests=2, metered=2, completed=2,
                     unknown=0, unmetered=0, cost_micros=None, input_tokens=4000, output_tokens=200)]})
        if path == "activity":
            return response({"runs": [], "local_jobs": []})
        if path == "quality/history":
            return response({"runs": [dict(run_id=k, at=123, state="completed", models=["worker"],
                selector="role:code", first_passed=True, full_passed=True, review_passed=True,
                test_profile="pytest", total_tokens=42, cost_micros=None, reworked=False,
                elapsed_s=2, comparable=k != "group") for k in ["x", "y", "group"]]})
        if path in ("runs/x/isolation", "runs/y/isolation"):
            return response({"files": [{"eligible": True}], "diff": "-old\n+new\n"})
        if path == "quality/contest":
            return response({"selected": "x", "distinct": 1, "duplicates": 1,
                "decision": {"action": "stop", "reason": "verified", "remaining_tokens": 6000, "remaining_calls": 3},
                "totals": {"calls": 2, "tokens": 84},
                "ranked": [dict(id=k, rank=n, model="worker", reason="verified" if n == 1 else "duplicate",
                    test="pass", review="pass", changed_lines=1, patch_sha256="identical", duplicate_of=None if n == 1 else "x")
                    for n, k in enumerate(("x", "y"), 1)]})
        if path == "workspace":
            return response({"workspace": "/example"})
        if path in ("sessions", "tools", "skills"):
            return response([])
        self.fail(path)

    async def test_tracking_and_takeover(self):
        self.peers = [self.group | {"id": name, "state": "waiting"} for name in ("first", "second")]
        self.group["tasks"][1].update(model="other", depends_on=["seed"])
        self.group["verifications"] = [dict(revision=1, task="core", status="verified", reason="继承后通过",
            test="test_limits", inputs=[{"task":"seed", "path":"seed.py", "symbol":"EPOCH"}],
            checked=["core"], expected=["core"])]
        self.group["watch"] = dict(id="night", state="finished", test_profile="python_unittest", started_at=123,
            expires_at=3700, used=2, max_approvals=3, elapsed_seconds=3419, idle_seconds=7,
            receipts=[dict(seq=12, at=3420, run_id="r", task="core", kind="review", result="pass"),
                      dict(seq=11, at=3405, run_id="r", task="core", kind="test_result", result=0)])
        self.group.update(automations=[dict(kind="retry", task="core", from_model="worker", model="other",
            before=[], depends_on=["seed"], reason="添加上游依赖", job_id="test", children=[], planner="critic",
            revision=1, at=123)], state="running", revision=1)
        app = self.app
        async with app.run_test(size=(132, 42)) as pilot:
            await pilot.press("ctrl+o")
            await until(lambda: isinstance(app.screen, Overview) and app.screen.current)
            panel = app.screen
            self.assertEqual(panel.current, "first")
            panel.query_one("#fleet-search").value = self.group["id"]
            await until(lambda: panel.current == self.group["id"] and len(panel.items) == 1)
            self.assertIn("seed → core", str(panel.query_one("#fleet-view").content))
            self.assertIn("根因已核验 1/1", str(panel.query_one("#fleet-view").content))
            await pilot.press("n")
            await until(lambda: isinstance(app.screen, Trail) and len(app.screen.query("#trail-rows")))
            await pilot.pause()
            await pilot.press("down")
            self.assertIn("全部上游   seed", str(app.screen.query_one("#trail-content").content))
            await pilot.press("escape", "r")
            await until(lambda: isinstance(app.screen, Trail) and app.screen.replay)
            await pilot.pause()
            await pilot.press("up")
            self.assertIn("退出码 0", str(app.screen.query_one("#trail-content").content))
            await pilot.press("escape", "h")
            await until(lambda: isinstance(app.screen, Details))
            await pilot.pause()
            text = str(app.screen.query_one("#details").content)
            self.assertIn("worker → other", text)
            self.assertIn("独立启动 → seed", text)
            await pilot.press("escape", "m")
            for hint in ("4,000", "经代理连接", "上游限流", "完成 4"):
                self.assertIn(hint, str(panel.query_one("#fleet-view").content))
            await pilot.press("g")
            panel.query_one("#fleet-search").value = self.group["id"]
            await until(lambda: panel.current == self.group["id"] and len(panel.items) == 1)
            await pilot.press("enter")
            await until(lambda: isinstance(app.screen, ParallelBoard))
            self.assertFalse(self.posts)

    async def test_schedule_requires_explicit_policy_and_confirmation(self):
        app = self.app
        async with app.run_test(size=(80, 24)) as pilot:
            await command(app, pilot, "运行监控")
            await until(lambda: isinstance(app.screen, Overview) and app.screen.current)
            await pilot.pause()
            await pilot.click("#watch_group")
            await until(lambda: isinstance(app.screen, WatchPanel))
            await pilot.pause()
            await pilot.click("#start-watch")
            await until(lambda: isinstance(app.screen, WatchSetup))
            await pilot.pause()
            app.screen.query_one("#watch-files").text = "account.py"
            await pilot.click("#watch-options")
            await until(lambda: isinstance(app.screen, WatchSchedule))
            await pilot.pause()
            form = app.screen
            self.assertFalse(form.query_one("#authorize").value)
            self.assertTrue(form.query_one("#planner").disabled)
            start = (datetime.now() + timedelta(minutes=15)).replace(second=0, microsecond=0)
            form.query_one("#start-at").value = start.strftime("%Y-%m-%d %H:%M")
            form.query_one("#idle-minutes").value = "10"
            await pilot.click("#authorize")
            await pilot.click("#split")
            await pilot.click("#rewire")
            for key, alias in [("planner", "critic"), ("takeover", "other")]:
                await pilot.click("#" + key)
                await until(lambda: isinstance(app.screen, Picker))
                await pilot.pause()
                if key == "takeover":
                    self.assertNotIn("critic", [x[1] for x in app.screen.rows])
                app.screen.query_one("#search").value = alias
                await pilot.pause()
                await pilot.press("enter")
                await until(lambda: app.screen is form)
                await pilot.pause()
            await pilot.click("#save-schedule")
            await until(lambda: isinstance(app.screen, WatchSetup))
            await pilot.pause()
            await pilot.click("#verify")
            await until(lambda: isinstance(app.screen, Details))
            await pilot.pause()
            self.assertFalse(self.posts)
            self.assertIn("接管 other", str(app.screen.query_one("#details").content))
            await pilot.click("#confirm")
            await until(lambda: bool(self.posts))
            payload = self.posts[-1][1]
            self.assertEqual(payload["start_at"], int(start.timestamp()))
            self.assertEqual(payload["idle_minutes"], 10)
            self.assertEqual(payload["autonomy"], dict(planner="critic", takeover="other", decompose=True, rewire=True))

    async def test_deferred_creation(self):
        app = self.app
        async with app.run_test(size=(80, 24)) as pilot:
            await command(app, pilot, "新建并行编码组")
            await until(lambda: isinstance(app.screen, NewParallel))
            await pilot.pause()
            app.screen.query_one("#group-title").value = "先建图"
            app.screen.query_one("#group-spec").text = "A: 订单\nB: 账单"
            await pilot.click("#defer-group")
            await pilot.click("#create-group")
            await until(lambda: isinstance(app.screen, ParallelBoard) and
                        any("立即启动" in str(b.label) for b in app.screen.query("#resume-group")))
            self.assertTrue(self.posts[0][1]["deferred"])

    async def test_comparison(self):
        app = self.app
        async with app.run_test(size=(80, 24)) as pilot:
            await command(app, pilot, "项目质量趋势")
            await until(lambda: isinstance(app.screen, QualityHistory))
            await pilot.pause()
            await pilot.click("#compare")
            await until(lambda: isinstance(app.screen, Contest))
            await pilot.pause()
            self.assertTrue(app.screen.query_one("#rank").disabled)
            app.screen.query_one("#candidates").select_all()
            await pilot.pause()
            await pilot.click("#rank")
            await until(lambda: isinstance(app.screen, Details))
            await pilot.pause()
            text = str(app.screen.query_one("#details").content)
            self.assertIn("建议查看 x", text)
            self.assertIn("补丁重复", text)
            self.assertIn("建议停止", text)
            self.assertIn("6,000 Token", text)
            await pilot.press("p")
            await until(lambda: isinstance(app.screen, PatchPair) and len(app.screen.query("#diff-1")))
            await pilot.pause()
            for index in (0, 1):
                self.assertIn("+new", str(app.screen.query_one("#diff-" + str(index)).content))
            self.assertIn("字节相同", str(app.screen.query_one("#pair-status").content))
            self.assertEqual(self.posts, [("quality/contest", {"runs": ["y", "x"]})])
            await pilot.press("escape", "escape")
            await pilot.pause()
            app.screen.query_one("#limit").value = "1"
            await pilot.click("#rank")
            await pilot.pause()
            self.assertEqual(len(self.posts), 1)
            app.screen.query_one("#limit").value = "3"
            app.screen.query_one("#max_calls").value = "0"
            # Textual suppresses a second mouse press during the first press animation.
            await until(lambda: not app.screen.query_one("#rank").has_class("-active"))
            await pilot.click("#rank")
            await until(lambda: isinstance(app.screen, Details))
            self.assertEqual(self.posts[-1][1], {"runs": ["y", "x"], "budget": {"limit": 3, "max_calls": 0}})

    def test_route_closure_and_evidence_labels(self):
        rows = [item(k) | {"depends_on": deps} for k, deps in
                (("seed", []), ("a", ["seed"]), ("b", ["seed"]), ("sum", ["a", "b"]))]
        self.assertIn("全部上游   a、b、seed", str(trace(rows, rows[-1])))
        self.assertIn("影响下游   a、b、sum", str(trace(rows, rows[0])))
        self.assertIn("语法树一致", same_patch({"id": "a"}, {"id": "b", "semantic_of": "a"}))
        for key, name in (("pending", "核验中"), ("contradicted", "与证据不符"), ("unresolved", "证据不足")):
            text = verification_text(dict(status=key, inputs=[], checked=[], expected=["core"], test="", reason="原因"))
            self.assertIn(name, str(text))
