"""One-shot supervision, separate from manual votes and group watches."""
import json
import time
import unittest

import httpx

from miao.tui import MiaoApp
from miao.tui_views import Details, Picker
from miao.tui_workspace import Workspace, escalation
from test_tui import command, event, response, until


class WorkspaceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.posts = []
        self.view = {"id": "r", "state": "completed", "mode": "isolated",
                     "isolation": {"workspace": "D:/state/work", "head": "abcdef0123456789"}}
        self.auto = {"state": "active", "used": 1, "limit": 3, "expires_at": int(time.time()) + 600,
                     "history": [
                         {"at": 1, "operation_id": "op1", "fingerprint": "fp1", "name": "edit_files",
                          "paths": ["[red]例子.py"], "allowed": True, "reason": "已核对版本"},
                         {"at": 2, "operation_id": "op2", "fingerprint": "fp2", "name": "bg_start",
                          "paths": [], "allowed": False, "reason": "测试会执行代码"}]}
        self.app = MiaoApp("offline", transport=httpx.MockTransport(self.handle), session="chat")

    def handle(self, req):
        path = req.url.path[4:]
        if path == "variables/inspect":
            return response({"matches": []})
        if req.method == "POST":
            self.posts.append((path, json.loads(req.content)))
        if path == "usage":
            return response({"project":"shop", "budget_micros":1_000_000, "spent_micros":300_000,
                             "reserved_micros":100_000, "models":[]})
        if path == "workspace/hub":
            return response({"preferences":{"isolated":True, "test_profile":"pytest","max_reworks":2},
                             "git":{"branch":"work", "head":"abcdef12345", "dirty":False},
                             "environment":[{"name":"go","available":False}],
                             "instructions":"只改调用方 [red]\u001b",
                             "recent":[{"current":False,"path":"E:/其他","pending":3,"observed_at":200}],
                             "inbox":[{"id":"r","title":"待核对工程","state":"waiting"}]})
        if path == "workspace":
            return response({"workspace": "D:/现有工程", "project": "示例项目"})
        if path in ("tools", "skills", "sessions", "runs/r/events"):
            return response([])
        if path.endswith("/messages"):
            if getattr(self, "offline", False):
                raise httpx.ReadError("missing receipt")
            return response(self.view, 202)
        if path == "runs/r":
            return response(self.view)
        if path == "runs/r/stream":
            if self.auto["state"] == "expired":
                self.view.update(auto=self.auto, state="paused")
                return httpx.Response(200, text=": keepalive\n\n")
            self.view["auto"] = self.auto
            change = event(1, "auto_decision", {"allowed": False, "reason": "仅事件"})
            return httpx.Response(200, text=f"data: {json.dumps(change)}\n\n")
        if path == "runs/r/approvals/op2":
            self.view.update(state="completed", pending=None)
            return response(self.view)
        if path == "runs/r/auto/stop":
            self.assertFalse(req.url.query)
            self.auto["state"] = "stopped"
            return response(self.view)
        if path == "project/tree":
            self.assertEqual(req.url.params.get("run_id"), "r")
            return response({"files": [{"path": "server.py", "language": "Python", "lines": 8}],
                             "truncated": False})
        if path == "git/diff":
            return response({"truncated": False, "staged": "", "unstaged": "+new"})
        self.fail(path)

    async def test_smart_scope_esc_and_mode_change_clear_grants(self):
        app = self.app
        async with app.run_test(size=(100, 32)) as pilot:
            await until(lambda: app.workspace)
            await pilot.press("f6", "f6", "f6", "f1", "alt+s")
            app.screen.query_one("#scope-paths").value = "src/a.py"
            await pilot.press("escape")
            self.assertIsInstance(app.screen, Workspace)
            self.assertFalse(app.next_auto or app.next_paths)
            await pilot.press("alt+e", "alt+s", "enter")
            await until(lambda: app.next_auto == "smart")
            self.assertTrue(app.next_engineering)
            await pilot.press("f6")
            self.assertFalse(app.next_engineering or app.next_auto or app.next_paths)

    async def test_smart_scope_and_engineering_one_turn(self):
        app = self.app
        async with app.run_test(size=(100, 32)) as pilot:
            await until(lambda: app.workspace)
            app.prompt.text = "同步接口"
            await pilot.press("f6","f6","f6","f1","alt+e","alt+s")
            app.screen.query_one("#scope-paths").value = "src/a.py,b.py"
            await pilot.press("enter")
            await until(lambda: app.next_auto == "smart")
            await pilot.press("f10")
            await until(lambda: self.posts and not app.sending)
            body = self.posts[0][1]
            self.assertEqual(body["approval_mode"], "smart")
            self.assertEqual(body["approval_paths"], ["b.py", "src/a.py"])
            self.assertTrue(body["engineering"])
            self.assertFalse(app.next_engineering or app.next_auto or app.next_paths)

    def test_judge_signals_and_original_rationale(self):
        from miao.tui_workspace import workspace_text
        self.auto["history"][1]["judge"] = {"model":"qwen4","intent":"match","risk":"low",
                                            "signals":["新增文件写入"],"model_reason":"已完成报价修改"}
        self.app.run_view = self.view | {"auto":self.auto}
        detail = str(workspace_text(self.app, False))
        self.assertIn("风险信号  新增文件写入", detail)
        self.assertIn("模型原判断  已完成报价修改", detail)

    async def test_hub_summary_and_readonly_project_instructions(self):
        app = self.app
        async with app.run_test(size=(90, 26)) as pilot:
            await until(lambda: app.workspace)
            await pilot.press("f1")
            await until(lambda: app.screen.hub)
            detail = str(app.screen.query_one("#workspace-info").content)
            for text in ("work  ·  abcdef1234", "工作区干净", "go 未找到", "3  ·  E:/其他", "Alt+I"):
                self.assertIn(text, detail)
            await pilot.press("alt+i")
            await until(lambda: isinstance(app.screen, Details))
            note = str(app.screen.query_one("#details").content)
            self.assertIn("只改调用方 [red]", note)
            self.assertNotIn("\x1b", note)
            await pilot.press("escape", "escape")
            self.assertFalse(self.posts)

    async def test_readonly_desk_and_pending_evidence(self):
        app = self.app
        self.auto["history"][1]["judge"] = {
            "model": "qwen4", "intent": "match", "risk": "low",
            "routing": {"policy":"risk", "target":"strong", "factors":["mapping","units"]},
            "checks": [{"path": "cart.py", "kind": "折扣边界", "count": 12, "passed": False,
                        "example": {"input": "100 [red]\x1b", "expected": "80", "actual": "120"}}],
            "review": {"model": "reviewer", "verdict": "manual", "request_id": "request-id",
                       "reason": "方向相反"},
        }
        self.view.update(state="waiting", auto=self.auto, plan=[{"id":"test","title":"补齐调用","state":"active"}],
                         pending={"id":"op2", "fingerprint":"fp2", "expires":int(time.time())+120,
                                  "body":{"name":"bg_start", "arguments":{"profile":"python_unittest"}}})
        async with app.run_test(size=(92, 29)) as pilot:
            app.choose_session("chat", {"id": "r"})
            await until(lambda: app.run_view.get("auto"))
            app.ingest(event(4, "model", {"phase": "work", "model":"qwen4", "usage":{"input_tokens":201,"output_tokens":30}}))
            app.ingest(event(5, "model", {"phase": "approval_review", "model":"reviewer", "usage":{}}))
            self.assertEqual(app.model, "qwen4")
            await pilot.press("f1", "r")
            await until(lambda: isinstance(app.screen, Details))
            detail = str(app.screen.query_one("#details").content)
            for part in ("补齐调用", "输入  100 [red]", "实际结果  120", "强模型复核", "方向相反", "231 tokens",
                         "1 次未计量", "40% 已占用", "0.600000", "按风险分流 → 强模型复核", "字段或参数对应、单位换算", "符合任务 / 低风险"):
                self.assertIn(part, detail)
            self.assertNotIn("\x1b", detail)
            await pilot.press("y", "n", "escape", "escape", "f7")
            self.assertIn("实际结果  120", str(app.screen.query_one("#details").content))
            await pilot.press("escape")
            app.run_view["pending"]["fingerprint"] = "changed"
            await pilot.press("f7")
            self.assertNotIn("实际结果  120", str(app.screen.query_one("#details").content))
            self.assertFalse(self.posts)

    async def test_desk_approves_only_after_opening_matching_operation(self):
        app = self.app
        self.view.update(state="waiting", auto=self.auto, pending={
            "id": "op2", "fingerprint":"fp2", "expires":int(time.time())+120,
            "body":{"name":"bg_start", "arguments":{"profile":"python_unittest"}}})
        async with app.run_test(size=(100, 34)) as pilot:
            app.choose_session("chat", {"id":"r"})
            await until(lambda: app.run_view.get("pending"))
            await pilot.press("f1", "r", "m")
            self.assertNotIn("已核对版本", str(app.screen.query_one("#details").content))
            await pilot.press("y", "n")
            self.assertFalse(self.posts)
            await pilot.press("f7")
            self.assertEqual(app.screen.op["id"], "op2")
            self.assertNotIn('"arguments"', str(app.screen.query_one("#details").content))
            await pilot.press("d")
            self.assertIn('"arguments"', str(app.screen.query_one("#details").content))
            await pilot.press("y", "n")
            self.assertFalse(self.posts)
            await pilot.press("escape", "n")
            await until(lambda: self.posts)
            self.assertEqual(self.posts, [("runs/r/approvals/op2", {"fingerprint":"fp2","allow":False})])
            await until(lambda: not app.screen.query_one("#inspect").display)
            await pilot.press("f7")
            self.assertIsNone(app.screen.op)

    async def test_desk_members_update_without_reopening(self):
        app = self.app
        self.view.update(mode="team", state="completed")
        async with app.run_test(size=(100, 34)) as pilot:
            app.choose_session("chat", {"id":"r"})
            await until(lambda: app.run_view.get("mode") == "team")
            item = {"agent":"A3","task":"检查边界"}
            app.ingest(event(3, "team_plan", {"tasks":[item]}))
            await pilot.press("f1", "r")
            details = app.screen.query_one("#details")
            self.assertIn("0/1 完成", str(details.content))
            app.ingest(event(4, "team_agent", item | {"model":"runner", "state":"completed"}))
            await until(lambda: "1/1 完成" in str(details.content))
            self.assertIn("runner", str(details.content))

    def test_branch_and_dependency_snapshot(self):
        from miao.tui_workspace import project_summary
        hub = {"git":{"head":"a123", "branch":"main", "dirty":True,
                      "worktrees":[{"branch":"topic", "path":"D:/checkout", "current":False}]},
               "dependency":{"id":"tools", "head":"9cabc"},
               "dependency_status":{"state":"changed", "head":"abc123"},
               "recent":[{"id":"tools", "path":"D:/tools", "current":False}]}
        summary = str(project_summary(hub))
        self.assertIn("topic · D:/checkout", summary)
        self.assertIn("D:/tools · 9cabc", summary)
        self.assertIn("上游提交已变化 · abc123", summary)

    async def test_inbox_and_project_defaults(self):
        app = self.app
        async with app.run_test(size=(100, 32)) as pilot:
            await until(lambda: app.workspace)
            await pilot.press("f1", "i")
            await until(lambda: isinstance(app.screen, Picker))
            self.assertIn("待核对工程", app.screen.matches[0][0])
            await pilot.press("escape", "ctrl+n")
            self.assertEqual(app.next_mode,"isolated")
            self.assertEqual((app.test_profile,app.max_reworks),("pytest",2))
            self.assertFalse(app.next_auto)

    async def test_auto_requires_isolation_and_does_not_follow_another_run_or_draft(self):
        app = self.app
        async with app.run_test(size=(80, 24)) as pilot:
            await until(lambda: app.workspace)
            await pilot.press("f1", "alt+a")
            self.assertIsInstance(app.screen, Workspace)
            self.assertFalse(app.next_auto)
            self.assertFalse(app.screen.query_one("#auto-toggle").display)
            await pilot.press("f6", "f6", "f6")
            self.assertEqual(app.next_mode, "isolated")
            info = str(app.screen.query_one("#workspace-info").content)
            for part in ("D:/现有工程", "示例项目", "15 分钟", "手动审批", "4096 字节"):
                self.assertIn(part, info)
            self.assertLessEqual(app.screen.query_one("#auto-toggle").region.right, 80)
            await pilot.click("#auto-toggle")
            self.assertIn("下一轮 Auto", str(app.home.query_one("#budget").content))
            await pilot.press("f6", "f6", "f6", "f6")
            self.assertFalse(app.next_auto)
            await pilot.press("f1", "alt+a")
            self.assertTrue(app.next_auto)
            await pilot.press("ctrl+n")
            self.assertFalse(app.next_auto)
            app.prompt.text = "改动一个文件"
            await pilot.press("f1", "alt+a", "f10")
            await until(lambda: self.posts and not app.sending)
            self.assertFalse(app.next_auto)
            app.prompt.text = "下一条"
            await pilot.press("f10")
            await until(lambda: len(self.posts) == 2 and not app.sending)
            self.assertEqual(self.posts[0][1]["approval_mode"], "auto")
            self.assertNotIn("approval_mode", self.posts[1][1])

    async def test_retry_keys_include_authorization_and_auto_must_be_reselected(self):
        app = self.app
        self.offline = True
        async with app.run_test() as pilot:
            app.prompt.text = "同一条消息"
            await pilot.press("f6", "f6", "f6", "f1", "alt+a", "f10")
            await until(lambda: self.posts and not app.sending)
            self.assertFalse(app.next_auto)
            await pilot.press("f10")
            await until(lambda: len(self.posts) == 2 and not app.sending)
            self.assertNotIn("approval_mode", self.posts[1][1])
            self.assertNotEqual(self.posts[0][1]["message_id"], self.posts[1][1]["message_id"])
            self.offline = False
            await pilot.press("f1", "alt+a", "f10")
            await until(lambda: len(self.posts) == 3 and not app.sending)
            self.assertEqual(self.posts[0], self.posts[2])

    async def test_audit_matches_pending_and_stop_does_not_answer_it(self):
        app = self.app
        self.view.update(state="waiting", auto=self.auto, pending={
            "id": "op2", "fingerprint": "fp2", "expires": int(time.time()) + 60,
            "body": {"name": "bg_start", "arguments": {"profile": "python_unittest"}}})
        bad = self.view["pending"] | {"fingerprint": "other"}
        self.assertEqual(escalation(self.view | {"pending": bad}), "")
        async with app.run_test(size=(80, 24)) as pilot:
            app.choose_session("chat", {"id": "r"})
            await until(lambda: app.run_view.get("auto"))
            self.assertIn("测试会执行代码", str(app.home.query_one("#proposal").content))
            await pilot.press("f7")
            self.assertIn("测试会执行代码", str(app.screen.query_one("#details").content))
            await pilot.press("escape")
            await command(app, pilot, "受监督 Auto")
            await until(lambda: isinstance(app.screen, Workspace))
            detail = str(app.screen.query_one("#workspace-info").content)
            for part in ("D:/state/work", "Auto 生效中 1/3", "[red]例子.py", "自动批准", "转为人工", "fp2"):
                self.assertIn(part, detail)
            self.assertFalse(app.screen.query_one("#auto-toggle").display)
            await pilot.press("y", "n", "s")
            await until(lambda: app.run_view["auto"]["state"] == "stopped")
            self.assertEqual(app.run_view["pending"]["id"], "op2")
            self.assertIn("已停止", str(app.home.query_one("#title").content))
            await pilot.press("f1", "s")
            self.assertFalse(app.screen.query_one("#auto-stop").display)
            self.assertEqual(self.posts, [("runs/r/auto/stop", {})])

    async def test_selected_scope_actions_and_untrusted_event(self):
        app = self.app
        async with app.run_test() as pilot:
            await pilot.press("f1", "d")
            await until(lambda: isinstance(app.screen, Details))
            self.assertIn("+new", str(app.screen.query_one("#details").content))
            await pilot.press("escape")
            app.choose_session("chat", {"id": "r"})
            await until(lambda: app.run_view.get("state"))
            app.ingest(event(1, "auto_enabled", self.auto))
            self.assertIsNone(app.run_view.get("auto"))
            self.assertFalse(app.next_auto)
            await pilot.press("f1", "f")
            await until(lambda: isinstance(app.screen, Picker))
            self.assertIn("隔离副本", app.screen.heading)
            self.assertFalse(self.posts)

    async def test_live_auto_event_refreshes_authoritative_snapshot(self):
        app = self.app
        self.view.update(state="inferring", auto=self.auto | {"used": 0, "history": []})
        async with app.run_test():
            app.choose_session("chat", {"id": "r"})
            await until(lambda: app.cursor == 1 and app.run_view["auto"]["used"] == 1)
            self.assertEqual(app.run_view["auto"], self.auto)
            self.assertIn("Auto 生效中 1/3", str(app.home.query_one("#title").content))
            self.assertFalse(self.posts)

    async def test_expiry_during_inference_refreshes_on_keepalive(self):
        app = self.app
        self.auto.update(state="expired", expires_at=1, reason="自动审批时限已到")
        self.view.update(state="inferring", auto=self.auto | {"state": "active", "reason": None})
        async with app.run_test():
            app.choose_session("chat", {"id": "r"})
            await until(lambda: "已到期" in str(app.home.query_one("#title").content))
            self.assertEqual(app.cursor, 0)
            self.assertFalse(self.posts)
