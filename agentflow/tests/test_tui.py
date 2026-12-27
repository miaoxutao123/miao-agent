"""Textual headless integration with real HTTP request/stream handling."""
import asyncio
import json
import os
from pathlib import Path
import time
import unittest

import httpx
from textual import active_app
from textual.widgets import Static

from miao.tui import MiaoApp
from miao.tui_team import TeamModels
from miao.tui_project import Symbols
from miao.tui_views import Details, JobLog, Picker, plain, timeline


def event(seq, kind, body):
    return {"seq": seq, "at": 1, "kind": kind, "body": body, "run_id": "r"}


def response(value, status=200):
    return httpx.Response(status, json=value)


async def until(condition):
    # run_test exposes the active app before a pushed screen has composed its
    # children. Its region is empty until the first layout has placed them.
    app = active_app.get(None)
    async with asyncio.timeout(5):
        while not ((app is None or app.screen.is_mounted and app.screen.region) and condition()):
            await asyncio.sleep(.03)


async def mounted_screen(app, screen_type, heading=""):
    await until(lambda: isinstance(app.screen, screen_type)
                and (not heading or heading in app.screen.heading))
    return app.screen


async def click_ready(app, pilot, owner, selector):
    # Textual ignores clicks during the previous press animation, even if the
    # confirmation screen has already been dismissed and its parent is back.
    def ready():
        if app.screen is not owner:
            return False
        button = owner.query_one(selector)
        return button.region and button.display and not button.disabled and not button.has_class("-active")

    await until(ready)
    await pilot.click(selector)


async def command(app, pilot, name):
    await pilot.press("ctrl+p")
    picker = await mounted_screen(app, Picker)
    picker.query_one("#search").value = name
    await pilot.pause()
    await pilot.press("enter")


class TTYSuite(unittest.IsolatedAsyncioTestCase):
    def app(self, handle, session="demo"):
        async def serve(req):
            self.assertEqual(req.headers["Authorization"], "Bearer test")
            path = req.url.path[4:]
            if path == "variables/inspect":
                return response({"matches": []})
            if path == "workspace":
                return response({"workspace": "D:/测试 工作区"})
            if path == "sessions":
                return response([{"title": "测试", "session": "demo", "run_id": "r",
                                  "state": "completed"}])
            return handle(path, req)
        return MiaoApp("test", session=session, transport=httpx.MockTransport(serve))

    async def test_disconnect_replays_from_cursor_and_merges_final(self):
        partial = event(8, "text_delta", "临时片段")
        class Interrupted(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield f"data: {json.dumps(event(6, 'state', 'inferring'))}\n\n".encode()
                yield f"id: 8\nevent: text_delta\ndata: {json.dumps(partial)}\n\n".encode()
                raise httpx.ReadError("lost")

        cursors = []
        def handle(path, req):
            if path == "runs/r":
                return response({"id": "r", "state": "ready" if not cursors else "completed"})
            if path == "runs/r/events":
                cursors.append(req.url.params["after"])
                if len(cursors) > 1:
                    return response([partial, event(13, "message", {"role": "assistant", "content": "最终答复"})])
                return response([event(3, "context_budget", {"input_tokens": 111, "effective_tokens": 4096,
                                                             "max_output_tokens": 2048})])
            if path == "runs/r/stream":
                self.assertEqual(req.url.params["after"], "3")
                return httpx.Response(200, stream=Interrupted())
            self.fail(path)

        app = self.app(handle)
        async with app.run_test(size=(80, 24)):
            await until(lambda: app.partial)
            self.assertIn("临时片段", str(app.query_one("#content", Static).content))
            self.assertIn("推理中", str(app.query_one("#title", Static).content))
            await until(lambda: app.cursor == 13)
            self.assertEqual(cursors[:2], ["0", "8"])
            self.assertEqual(app.partial, "")
            self.assertEqual([e["seq"] for e in app.events], [3, 6, 13])
            self.assertIn("最终答复", str(app.query_one("#content", Static).content))
            self.assertIn("4,096", str(app.query_one("#budget", Static).content))
            self.assertFalse(app.query_one("#sidebar").display)
            self.assertLessEqual(app.query_one("#jobs").region.right, 80)

    async def test_review_only_inside_modal_and_stale_approval_conflict(self):
        votes = []
        def handle(path, req):
            if path == "runs/r":
                if len(votes) == 2:
                    return response({"id": "r", "state": "completed"})
                op = {"id": "op" + str(len(votes)), "fingerprint": "digest" + str(len(votes)),
                      "expires": int(time.time()) + 300, "body": {"name": "apply_patch",
                          "arguments": {"path": "示例.py", "old": "a + b", "new": "a * b"}}}
                return response({"id": "r", "state": "waiting", "pending": op})
            if path == "runs/r/events":
                return response([])
            if path.startswith("runs/r/approvals/"):
                self.assertEqual(req.url.params["async"], "1")
                votes.append((path, json.loads(req.content)))
                if len(votes) == 1:
                    return response({"error": "duplicate"}, 409)
                return response({"id": "r", "state": "completed"}, 202)
            self.fail(path)

        app = self.app(handle)
        async with app.run_test(size=(120, 32)) as pilot:
            await until(lambda: app.run_view.get("state") == "waiting")
            self.assertTrue(app.query_one("#sidebar").display)
            await pilot.press("y", "n")
            self.assertFalse(votes)
            await pilot.press("f7")
            self.assertIsInstance(app.screen, Details)
            detail = str(app.screen.query_one("#details", Static).content)
            self.assertIn("-a + b", detail)
            self.assertIn("+a * b", detail)
            app.screen.op["expires"] = 0
            await pilot.press("y")
            self.assertFalse(votes)
            self.assertTrue(app.screen.query_one("#allow").disabled)
            app.screen.op["expires"] = int(time.time()) + 300
            await pilot.press("y")
            await until(lambda: app.run_view["pending"]["id"] == "op1")
            self.assertIs(app.screen, app.home)
            await pilot.press("f7", "n")
            await until(lambda: app.run_view["state"] == "completed")
            self.assertEqual(votes, [("runs/r/approvals/op0", {"fingerprint": "digest0", "allow": True}),
                                     ("runs/r/approvals/op1", {"fingerprint": "digest1", "allow": False})])

    async def test_remote_mcp_review_and_plain_text_receipt(self):
        votes = []
        origin = "https://api.anysearch.com"
        query = "Python 标准库 tomllib 使用示例"
        meta = dict(transport="streamable_http", origin=origin, server="anysearch", tool="search",
                    headers={"Authorization": "private-fixture"})
        body = dict(name="mcp__anysearch__search", arguments=dict(query=query, max_results=2),
                    binding=dict(meta, version="1.0", connection="5f43c78bdeae1099", schema_sha256="e41277ec98fe63b1"))
        op = dict(id="op", fingerprint="abc123", expires=int(time.time())+300, body=body)
        result = ["## Search Results\n\n### 1. tomllib — Parse TOML files\n[bold]示例文本[/bold]"]
        def handle(path, req):
            if path == "runs/r":
                return response(dict(id="r", state="completed") if votes else dict(id="r", state="waiting", pending=op))
            if path == "runs/r/events":
                events = [event(1, "message", dict(role="user", content="请用 AnySearch 查询 Python 标准库 tomllib 的用法。"))]
                if votes:
                    events.extend([event(2, "tool_result", dict(status="ok", operation_id="op")),
                                   event(3, "message", dict(role="tool", tool_call_id="search1",
                                         content=json.dumps(dict(status="ok", result=result, mcp=meta))))])
                return response(events)
            if path == "runs/r/approvals/op":
                votes.append(json.loads(req.content))
                return response(dict(id="r", state="completed"), 202)
            self.fail(path)

        app = self.app(handle)
        def details():
            text = str(app.screen.query_one("#details", Static).content)
            self.assertNotIn("private-fixture", text)
            return text

        def shot(name):
            if folder := os.environ.get("MIAO_TUI_SHOTS"):
                Path(folder, name+".svg").write_text(app.export_screenshot(title="Miao · AgentFlow"), "utf-8")

        async with app.run_test(size=(116, 32)) as pilot:
            await until(lambda: app.run_view.get("state") == "waiting")
            self.assertIn(origin, str(app.query_one("#proposal", Static).content))
            await pilot.press("f7")
            for word in ("网络目标", origin, "发送给远程服务", "查询正文", query, "max_results", "abc123"):
                self.assertIn(word, details())
            self.assertNotIn("以当前用户权限运行", details())
            shot("tui-anysearch-approval")
            await pilot.press("d", "y")
            self.assertIn("streamable_http", details())
            self.assertFalse(votes)
            await pilot.press("escape", "y")
            await until(lambda: app.cursor == 3)
            self.assertEqual(votes, [dict(fingerprint="abc123", allow=True)])
            self.assertIn("远程回执", str(app.query_one("#content", Static).content))
            await pilot.press("f8")
            self.assertIn(origin, details())
            self.assertIn(result[0], details())
            shot("tui-anysearch-receipt")

    async def test_drafts_and_retry_reuse_id_and_team_mode(self):
        posts = []
        def handle(path, req):
            if path.endswith("/messages"):
                posts.append(json.loads(req.content))
                if len(posts) == 1:
                    raise httpx.ConnectError("offline")
                return response({"id": "new", "state": "completed"}, 202)
            if path == "runs/new":
                return response({"id": "new", "state": "completed"})
            if path == "runs/new/events":
                return response([])
            if path == "runs/r":
                return response({"id": "r", "state": "completed"})
            if path == "runs/r/events":
                return response([])
            self.fail(path)

        app = self.app(handle, session="another")
        async with app.run_test() as pilot:
            app.prompt.text = "分析两个目录"
            await pilot.press("f6", "ctrl+enter")
            await until(lambda: posts and not app.sending)
            self.assertEqual(app.prompt.text, "分析两个目录")
            await pilot.press("f10")
            await until(lambda: len(posts) == 2 and not app.sending)
            self.assertEqual(posts[0], posts[1])
            self.assertEqual(posts[1]["mode"], "team")
            self.assertNotIn("team_models", posts[1])
            self.assertEqual(app.prompt.text, "")
            app.prompt.text = "我的草稿"
            await pilot.press("f2", "enter")
            self.assertEqual(app.active_session, "demo")
            app.choose_session("another")
            self.assertEqual(app.prompt.text, "我的草稿")

    async def test_team_models_optional_ordered_members(self):
        posts = []
        def handle(path, req):
            if path in ("tools", "skills", "runs/new/events"):
                return response([])
            if path == "models":
                return response({"local": {"tools": True, "queued": 2}, "reader": {"tools": False}})
            if path == "sessions/team/messages":
                posts.append(json.loads(req.content))
                return response({"id": "new", "state": "completed"}, 202)
            if path == "runs/new":
                return response({"id": "new", "state": "completed"})
            self.fail(path)

        app = self.app(handle, session="team")
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("f6")
            await command(app, pilot, "团队模型")
            await until(lambda: isinstance(app.screen, TeamModels))
            for target, name in (("#team-planner", "local"), ("#team-add", "reader"), ("#team-add", "local")):
                await pilot.click(target)
                await mounted_screen(app, Picker)
                if target == "#team-planner":
                    self.assertEqual([x[1] for x in app.screen.rows], ["", "local"])
                    self.assertIn("排队 2", app.screen.rows[1][0])
                app.screen.query_one("#search").value = name
                await pilot.pause()
                await pilot.press("enter")
                await until(lambda: isinstance(app.screen, TeamModels))
            await pilot.click("#team-save")
            app.prompt.text = "安排团队调查"
            await pilot.press("f10")
            await until(lambda: posts and not app.sending)
            self.assertEqual(posts[0]["team_models"], {"planner": "local", "workers": ["reader", "local"]})

    def test_diff_count_excludes_file_headers_but_counts_prefixes_in_code(self):
        from miao.tui_views import diff_text
        files = ["--- a/x", "+++ b/x", "@@ -1 +1 @@", "--- old", "+++ new",
                 "--- a/y", "+++ b/y", "@@ -0,0 +4 @@", "+new"]
        self.assertIn("＋ 2  − 1", str(diff_text(files)))

    def test_windows_log_newlines_preserve_plain_text(self):
        self.assertEqual(plain("abc\r\ndef\rghi\x1b"), "abc\ndef\ufffdghi\ufffd")

    async def test_job_logs_page_switch_and_plain_text(self):
        def handle(path, req):
            if path == "jobs":
                return response([{"job_id": "job", "target": "local", "profile": "audit", "receipt": "ok"}])
            if path == "jobs/job":
                return response({"state": "succeeded", "exit_code": 0, "stdout_bytes": 10, "stderr_bytes": 0,
                                 "stdout_tail": "甲乙", "stderr_tail": ""})
            if path == "jobs/job/logs":
                if req.url.params["stream"] == "stderr":
                    return response({"text": "stderr", "next_offset": 0})
                if req.url.params["offset"] == "0":
                    return response({"text": "\x1b[2J[link=foo]甲", "next_offset": 7})
                return response({"text": "乙", "next_offset": 10})
            self.fail(path)

        app = self.app(handle, session="another")
        async with app.run_test() as pilot:
            await pilot.press("f4", "enter")
            self.assertIsInstance(app.screen, JobLog)
            log = app.screen.query_one("#log", Static)
            await until(lambda: "甲" in str(log.content))
            self.assertIn("已收到启动回执", str(app.screen.query_one("#job-state", Static).content))
            self.assertNotIn("\x1b", str(log.content))
            self.assertIn("[link=foo]", str(log.content))
            await pilot.press("l")
            await until(lambda: log.content == "乙")
            await pilot.press("t")
            await until(lambda: log.content == "甲乙")
            self.assertTrue(app.screen.query_one("#page").disabled)
            app.screen.refresh_tail()
            await pilot.press("t")
            await until(lambda: log.content == "乙")
            await pilot.press("h")
            await until(lambda: "甲" in str(log.content))
            await pilot.press("e")
            await until(lambda: log.content == "stderr")
            await pilot.press("escape")
            self.assertIs(app.screen, app.home)

    def test_team_state_is_replaced_and_summary_is_not_a_second_answer(self):
        task = {"agent": "A1", "task": "查看配置"}
        text = timeline([event(1, "team_agent", task | {"state": "running"}),
                         event(2, "team_agent", task | {"state": "completed", "answer": "直接证据"}),
                         event(4, "team_summary", "internal prompt"),
                         event(5, "message", {"role": "assistant", "content": "最终结果"})]).plain
        self.assertEqual(text.count("查看配置"), 1)
        self.assertNotIn("internal prompt", text)
        self.assertLess(text.index("直接证据"), text.index("最终结果"))

    async def test_mode_model_batch_review_and_confirm_cancel(self):
        posts = []
        edits = [{"path": name, "old": "one", "new": "two", "expected_sha256": "v1"}
                 for name in ("a.py", "b.py")]
        op = {"id": "o", "fingerprint": "fp", "expires": int(time.time()) + 60,
              "body": {"name": "edit_files", "arguments": {"edits": edits}}}
        view = {"id": "x", "mode": "code", "state": "waiting", "pending": op}

        def handle(path, req):
            if path in ("tools", "skills", "runs/x/events"):
                return response([])
            if path == "models":
                return response({"local": {"tools": True, "inflight": 0, "max_inflight": 1}})
            if path == "sessions/new/messages":
                posts.append(json.loads(req.content))
                return response(view, 202)
            if path == "runs/x":
                return response(view)
            if path == "runs/x/cancel":
                posts.append(path)
                view.update(state="cancelled", pending=None, cancel_requested=True)
                return response(view)
            self.fail(path)

        app = self.app(handle, session="new")
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("f6", "f6")
            self.assertEqual(app.next_mode, "code")
            await command(app, pilot, "选择模型")
            await pilot.press("l", "enter")
            app.prompt.text = "修改两个文件"
            await pilot.press("f10")
            await until(lambda: app.run_view.get("state") == "waiting")
            self.assertEqual((posts[0]["mode"], posts[0]["role_or_model"]), ("code", "model:local"))
            await pilot.press("f7")
            detail = str(app.screen.query_one("#details", Static).content)
            self.assertIn("+++ b/a.py", detail)
            self.assertIn("+++ b/b.py", detail)
            await pilot.press("escape", "f12", "y", "escape")
            self.assertEqual(len(posts), 1)
            await pilot.press("f12")
            await pilot.click("#confirm")
            await until(lambda: app.run_view["state"] == "cancelled")
            self.assertEqual(posts[1:], ["runs/x/cancel"])
            await pilot.press("f6")
            self.assertEqual(app.next_mode, "isolated")
            await pilot.press("f6")
            self.assertEqual(app.next_mode, "single")

    async def test_palette_git_export_and_usage(self):
        usage = {"project": "P", "budget_micros": None, "spent_micros": 0, "reserved_micros": 0,
                 "models": [{"model": "local", "requests": 2, "completed": 1, "metered": 1,
                             "unmetered": 1, "unknown": 1, "input_tokens": 1200, "output_tokens": 200,
                             "cost_micros": None, "reserved_micros": 0}]}
        results = {"tools": [], "skills": [], "usage": usage,
                   "git/status": {"status": "M  a.py", "truncated": False},
                   "git/diff": {"staged": "+done", "unstaged": "-old", "truncated": True},
                   "sessions/new/export": {"markdown": "# 用户 [link=foo]"}}
        app = self.app(lambda path, req: response(results[path]), session="new")
        async with app.run_test(size=(120, 32)) as pilot:
            for cmd, values in (("Git 状态", ["M  a.py"]), ("Git 差异", ["+done", "-old", "已截断"]),
                                ("用量", ["1,200", "暂无结算金额"]), ("导出", ["# 用户 [link=foo]"])):
                await command(app, pilot, cmd)
                await until(lambda: isinstance(app.screen, Details))
                detail = str(app.screen.query_one("#details", Static).content)
                for value in values:
                    self.assertIn(value, detail)
                await pilot.press("escape")

    async def test_manual_jobs_only_create_approval_requests(self):
        posted = []
        files = [{"path": "a.py", "sha256": "v2", "before_sha256": "v1"},
                 {"path": "new.py", "sha256": "v3", "before_sha256": None}]
        view = {"id": "x", "session": "local", "state": "waiting", "mode": "code"}

        def handle(path, req):
            if path in ("tools", "skills", "runs/x/events"):
                return response([])
            if path == "changes":
                return response([{"change_id": "c", "files": files, "rolled_back": False}])
            if path in ("changes/c/rollback", "tests"):
                posted.append((path, json.loads(req.content)))
                body = ({"name": "bg_start", "arguments": {"profile": "python_unittest"}} if path == "tests"
                        else {"name": "rollback_changes", "arguments": {"change_id": "c"}, "binding": {"files": files}})
                view["pending"] = {"id": "op", "fingerprint": "v", "expires": int(time.time()) + 30, "body": body}
            else:
                self.assertEqual(path, "runs/x")
            return response(view)

        app = self.app(handle, session="new")
        async with app.run_test() as pilot:
            await command(app, pilot, "回滚")
            await pilot.press("enter", "f7")
            detail = str(app.screen.query_one("#details", Static).content)
            self.assertIn("恢复原文  a.py", detail)
            self.assertIn("删除新建文件  new.py", detail)
            await pilot.press("escape")
            await command(app, pilot, "单元测试")
            await pilot.press("f7")
            self.assertIn("信任这些代码", str(app.screen.query_one("#details", Static).content))
            self.assertEqual(posted, [("changes/c/rollback", {}), ("tests", {"profile": "python_unittest"})])

    def test_zero_tests_is_not_success(self):
        result = {"job_id": "x", "state": "succeeded", "exit_code": 0,
                  "stderr_tail": "Ran 0 tests in 0s", "error": "no_tests"}
        content = timeline([event(1, "test_result", result)]).plain
        self.assertIn("未发现测试", content)
        self.assertIn("Ran 0 tests", content)
        self.assertNotIn("测试通过", content)

    async def test_lsp_and_recovery_are_read_only(self):
        gets = []
        def handle(path, req):
            self.assertEqual(req.method, "GET")
            if path == "runs/r":
                return response({"id": "r", "state": "unknown", "mode": "isolated",
                                 "pending": {"body": {"name": "edit_files"}}})
            if path == "project/lsp":
                gets.append(dict(req.url.params))
                return response({"server": "pyright", "hover": "def cost()", "available": True,
                                 "truncated": False, "diagnostics_ready": True, "references": [],
                                 "definitions": [{"path": "lib.py", "line": 3, "column": 5, "snippet": "def cost():"}],
                                 "diagnostics": [{"path": "报价.py", "line": 4, "column": 8,
                                                  "severity": "error", "message": "类型不匹配"}]})
            if path == "runs/r/recovery":
                return response({"name": "edit_files", "state": "mixed", "applied": False,
                                 "rolled_back": False, "operation_id": "op1", "change_id": "op1",
                                 "files": [{"path": "test.py", "state": "after", "before_sha256": "old",
                                            "sha256": "sha", "actual_sha256": "sha"}]})
            if path in ("runs/r/events", "skills", "tools"):
                return response([])
            self.fail(path)

        app = self.app(handle)
        async with app.run_test(size=(80, 24)) as pilot:
            await until(lambda: app.run_view.get("state") == "unknown")
            await command(app, pilot, "LSP")
            await until(lambda: isinstance(app.screen, Symbols))
            field = app.screen.query_one("#symbol-query")
            field.value = "报价.py:0:1"
            await pilot.press("enter")
            self.assertFalse(gets)
            field.value = "报价.py:4:8"
            await pilot.press("enter")
            await until(lambda: "lib.py:3:5" in str(app.screen.query_one("#symbols").content))
            result = str(app.screen.query_one("#symbols").content)
            self.assertIn("def cost()", result)
            self.assertIn("类型不匹配", result)
            self.assertEqual(gets, [{"path": "报价.py", "line": "4", "column": "8", "run_id": "r"}])
            await pilot.press("escape", "f9")
            await until(lambda: isinstance(app.screen, Details))
            detail = str(app.screen.query_one("#details").content)
            self.assertIn("部分文件已变更", detail)
            self.assertIn("test.py  ·  与修改后一致", detail)
            self.assertFalse(app.screen.query("#allow"))
            self.assertFalse(app.screen.query("#confirm"))

    async def test_handoff_reworks_and_targeted_checks(self):
        posts = []
        review = {"round": 1, "summary": "修复接口", "verdict": "changes_requested",
                  "findings": [{"path": "shop.py", "line": 4, "severity": "error", "message": "类型不符"}]}
        final = {"round": 2, "summary": "通过", "verdict": "pass", "checked": ["shop.py"]}
        op = {"id": "op", "fingerprint": "fp", "expires": int(time.time()) + 60, "body": {
            "name": "bg_start", "arguments": {"profile": "python_unittest"}, "binding": {"targets": ["test_shop.py"]}}}
        view = {"id": "iso", "mode": "isolated", "state": "waiting", "depends_on": "r", "pending": op,
                "reviews": [review, final], "review": final, "handoff": {"run_id": "r", "summary": "上次已验证"}}

        def handle(path, req):
            if path in ("tools", "skills"):
                return response([])
            if path == "sessions/new/messages":
                posts.append(json.loads(req.content))
                return response(view, 202)
            if path == "runs/iso":
                return response(view)
            if path == "runs/iso/events":
                return response([event(1, "test_result", {"scope": "targeted", "targets": ["test_shop.py"],
                                   "exit_code": 0, "state": "succeeded"}) | {"run_id": "iso"}])
            self.fail(path)

        app = self.app(handle, session="new")
        async with app.run_test(size=(130, 35)) as pilot:
            await until(lambda: app.index_rows)
            await command(app, pilot, "前序任务")
            await mounted_screen(app, Picker)
            app.screen.query_one("#search").value = "demo"
            await pilot.pause()
            await pilot.press("enter", "f6", "f6", "f6")
            self.assertEqual(app.depends_on, "r")
            await command(app, pilot, "返工上限")
            await pilot.press("enter")
            app.prompt.text = "继续实现"
            await pilot.press("f10")
            await until(lambda: posts and not app.sending and app.cursor == 1)
            self.assertEqual(posts[0]["depends_on"], "r")
            self.assertEqual(posts[0]["max_reworks"], 0)
            self.assertIsNone(app.depends_on)
            content = str(app.home.query_one("#content").content)
            for phrase in ("上次已验证", "第 1 轮", "shop.py:4", "第 2 轮", "已比对诊断", "定向测试通过"):
                self.assertIn(phrase, content)
            await pilot.press("f7")
            self.assertIn("定向测试  test_shop.py", str(app.screen.query_one("#details").content))

    async def test_symbols_profile_and_pause_resume_isolated(self):
        posted = []
        view = {"id": "iso", "mode": "isolated", "state": "ready"}

        def handle(path, req):
            if path in ("tools", "skills", "runs/iso/events"):
                return response([])
            if path == "test-profiles":
                return response([{"name": "go", "available": True, "label": "Go test", "command": "go",
                                  "args": ["test", "./..."], "timeout_ms": 120000}])
            if path == "sessions/new/messages":
                posted.append(json.loads(req.content))
                return response(view, 202)
            if path == "runs/iso":
                return response(view)
            if path == "runs/iso/stream":
                return httpx.Response(200, text="")
            if path in ("runs/iso/pause", "runs/iso/resume"):
                posted.append(path)
                view["state"] = "paused" if path.endswith("pause") else "completed"
                return response(view)
            if path == "project/symbols":
                self.assertEqual(dict(req.url.params), {"q": "Cost", "path": "报价.go", "run_id": "iso"})
                return response({"stats": {"files": 1, "symbols": 1, "changed": 0, "removed": 0, "skipped": 0},
                                 "ambiguous": False, "truncated": False, "references": [], "imports": [],
                                 "imported_by": [], "callers": [], "callees": [],
                                 "impact": [{"path": "cost_test.go", "call_line": 3, "is_test": True,
                                             "chain": [{"qualified": "Cost"}, {"qualified": "TestCost"}]}],
                                 "definitions": [{"qualified": "Cost", "path": "报价.go", "line": 2,
                                                  "snippet": "func Cost() {}"}]})
            self.fail(path)

        app = self.app(handle, session="new")
        async with app.run_test() as pilot:
            await command(app, pilot, "选择测试预设")
            await pilot.press("enter", "f6", "f6", "f6")
            app.prompt.text = "检查计算逻辑"
            await pilot.press("f10")
            await until(lambda: posted and not app.sending)
            self.assertEqual((posted[0]["mode"], posted[0]["test_profile"]), ("isolated", "go"))
            await pilot.press("f11")
            await until(lambda: app.run_view["state"] == "paused")
            self.assertTrue(app.home.query_one("#send").disabled)
            await command(app, pilot, "查询项目符号")
            await until(lambda: isinstance(app.screen, Symbols))
            app.screen.query_one("#symbol-query").value = "报价.go#Cost"
            await pilot.press("enter")
            await until(lambda: "报价.go:2" in str(app.screen.query_one("#symbols").content))
            self.assertIn("测试  Cost ← TestCost", str(app.screen.query_one("#symbols").content))
            await pilot.press("escape", "f9")
            await until(lambda: app.run_view["state"] == "completed")
            self.assertEqual(posted[1:], ["runs/iso/pause", "runs/iso/resume"])

    async def test_publication_requires_review_and_separate_confirmation(self):
        view = {"id": "r", "mode": "isolated", "state": "completed", "isolation": {"id": "r"},
                "review": {"verdict": "changes_requested", "summary": "复核失败"}}
        posted = []
        preview = {"head": None, "file_count": 2, "workspace": "副本", "source": "主目录",
                   "files": [{"path": "main.py", "eligible": True, "reason": None},
                             {"path": "output.txt", "eligible": False, "reason": "unrecorded"}],
                   "diff": "+new", "skipped": [], "truncated": False}
        op = {"id": "p", "fingerprint": "f", "expires": int(time.time()) + 60,
              "body": {"name": "edit_files", "arguments": {"edits": [
                  {"path": "main.py", "old": "old", "new": "new", "expected_sha256": "sha"}]},
                  "binding": {"source_run": "r"}}}
        def handle(path, req):
            if path in ("tools", "skills", "runs/r/events", "runs/p/events"):
                return response([])
            if path == "runs/r":
                return response(view)
            if path == "runs/r/isolation":
                return response(preview)
            if path in ("runs/r/publish", "runs/p"):
                if req.method == "POST":
                    posted.append(path)
                return response({"id": "p", "session": "publication", "state": "waiting", "pending": op})
            self.fail(path)

        app = self.app(handle)
        async with app.run_test() as pilot:
            await until(lambda: app.run_view.get("id") == "r")
            await command(app, pilot, "申请回写")
            self.assertIs(app.screen, app.home)
            await command(app, pilot, "丢弃隔离副本")
            await pilot.press("y", "escape")
            self.assertFalse(posted)
            view["review"] = {"verdict": "pass", "summary": "测试通过"}
            await pilot.press("f5")
            await until(lambda: app.run_view["review"]["verdict"] == "pass")
            await command(app, pilot, "申请回写")
            detail = str(app.screen.query_one("#details").content)
            self.assertIn("可回写   main.py", detail)
            self.assertIn("未登记   output.txt", detail)
            await pilot.click("#confirm")
            await until(lambda: app.active_session == "publication")
            await pilot.press("f7")
            self.assertIn("回写至主工作区", str(app.screen.query_one("#details").content))
            self.assertEqual(posted, ["runs/r/publish"])
