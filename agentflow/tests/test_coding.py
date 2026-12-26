"""Coding mode over the daemon API with scripted messages and the real Rust Runner."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock

import httpx

from miao.server import build_app


BINARY = Path(__file__).resolve().parents[2] / "bin" / ("miao-tools.exe" if os.name == "nt" else "miao-tools")


def reply(*calls):
    tools = [{"id": f"call{i}", "name": name, "arguments": args} for i, (name, args) in enumerate(calls)]
    return {"role": "assistant", "content": "" if tools else "finished", "tool_calls": tools}, "fixture", None


def create(path, text):
    return {"path": path, "expected_sha256": "new", "old": "", "new": text}


def edits(*items):
    return reply(("edit_files", {"edits": list(items)}))


class CodingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = tmp / "work"
        self.root.mkdir()
        app = build_app(self.root, tmp / "flow.db", BINARY, "http://127.0.0.1", "test",
                        "G" * 32, "A" * 32, context_tokens=0)
        await self.enterAsyncContext(app.router.lifespan_context(app))
        self.runner = app.state.engine.runner
        self.store = app.state.engine.store
        self.model = app.state.engine.gateway.generate = AsyncMock(return_value=reply())
        self.api = await self.enterAsyncContext(httpx.AsyncClient(
            base_url="http://test/v1/", transport=httpx.ASGITransport(app=app),
            headers={"Authorization": "Bearer " + "A" * 32}))

    async def post(self, url, body=None):
        response = await self.api.post(url, json=body)
        response.raise_for_status()
        return response.json()

    async def get(self, url):
        response = await self.api.get(url)
        response.raise_for_status()
        return response.json()

    async def send(self, *messages, mid="m1"):
        self.model.side_effect = [*messages, reply()]
        return await self.post("sessions/sample/messages", {"message_id": mid, "text": "edit", "mode": "code"})

    async def vote(self, run, allow, *, background=False):
        self.assertEqual(run["state"], "waiting")
        op = run["pending"]
        url = f"runs/{run['id']}/approvals/{op['id']}" + ("?async=1" if background else "")
        return await self.post(url, {"allow": allow, "fingerprint": op["fingerprint"]})

    async def events(self, run, kind):
        events = await self.get(f"runs/{run['id']}/events")
        return [e["body"] for e in events if e["kind"] == kind]

    async def outcomes(self, run):
        return [json.loads(m["content"]) for m in await self.events(run, "message") if m["role"] == "tool"]

    async def test_bound_read_version_prevents_partial_write_when_review_is_stale(self):
        path = self.root / "left.py"
        path.write_bytes(b"x = 1\r\n")
        replace = {"path": "left.py", "expected_sha256": "read", "old": "x = 1", "new": "x = 2"}
        review = await self.send(reply(("read_file", {"path": "left.py"})),
                                 edits(create("right.py", "x = 3"), replace))
        actual = review["pending"]["body"]["arguments"]["edits"][1]["expected_sha256"]
        self.assertEqual(actual, hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(review["selector"], "role:code")
        path.write_bytes(b"x = 100\r\n")
        done = await self.vote(review, True)
        self.assertEqual(done["state"], "completed")
        self.assertEqual((await self.outcomes(done))[-1]["error"], "conflict")
        self.assertEqual(path.read_bytes(), b"x = 100\r\n")
        self.assertFalse((self.root / "right.py").exists())
        self.assertEqual(await self.get("changes"), [])
        self.assertEqual(await self.events(done, "test_started"), [])

    async def test_previous_run_read_does_not_authorize_a_new_edit(self):
        path = self.root / "sample.py"
        path.write_bytes(b"x = 1")
        await self.send(reply(("read_file", {"path": "sample.py"})))
        result = await self.send(edits({"path": "sample.py", "expected_sha256": "read",
                                        "old": "1", "new": "2"}), mid="m2")
        self.assertEqual((await self.outcomes(result))[0]["error"], "read_file_required")
        self.assertEqual(await self.events(result, "dispatched"), [])
        self.assertEqual(path.read_bytes(), b"x = 1")

    async def test_declining_test_does_not_execute_created_code_and_undo_survives_runner_restart(self):
        review = await self.send(edits(create("test_sentinel.py", "from pathlib import Path\nPath('ran').touch()\n")))
        self.assertFalse((self.root / "test_sentinel.py").exists())
        tests = await self.vote(review, True)
        self.assertTrue((self.root / "test_sentinel.py").is_file())
        self.assertEqual(tests["pending"]["body"]["arguments"], {"profile": "python_unittest"})
        self.assertEqual(tests["pending"]["body"]["binding"]["command"], sys.executable)
        done = await self.vote(tests, False)
        self.assertEqual((await self.outcomes(done))[-1]["status"], "denied")
        self.assertFalse((self.root / "ran").exists())
        self.assertEqual(await self.events(done, "test_started"), [])
        self.assertEqual(await self.get("jobs"), [])
        change, = await self.get("changes")
        self.assertEqual(change["change_id"], review["pending"]["id"])
        self.assertFalse(change["rolled_back"])
        self.model.reset_mock()
        await self.runner.close()
        url = f"changes/{change['change_id']}/rollback"
        approval = await self.post(url)
        self.assertEqual(approval["pending"]["body"]["binding"], {"files": change["files"]})
        undone = await self.vote(approval, True)
        self.assertEqual(undone["state"], "completed")
        self.assertEqual(await self.events(undone, "rollback"), [change["change_id"]])
        self.assertFalse((self.root / "test_sentinel.py").exists())
        self.assertTrue((await self.get("changes"))[0]["rolled_back"])
        self.assertEqual((await self.api.post(url)).status_code, 409)
        self.model.assert_not_awaited()

    async def test_mixed_read_and_edit_finishes_one_group_before_automatic_test(self):
        review = await self.send(reply(("edit_files", {"edits": [create("calc.py", "x=1")]}),
                                       ("glob", {"pattern": "*.py"})))
        done = await self.vote(await self.vote(review, True), False)
        messages = await self.events(done, "message")
        self.assertEqual([m["role"] for m in messages],
                         ["user", "assistant", "tool", "tool", "assistant", "tool", "assistant"])
        self.assertEqual([c["id"] for c in messages[1]["tool_calls"]],
                         [m["tool_call_id"] for m in messages[2:4]])
        self.assertTrue(self.store.compact("sample")["compacted"])

    async def test_undo_conflict_preserves_the_whole_batch(self):
        review = await self.send(edits(create("a", "original"), create("b", "second")))
        await self.vote(await self.vote(review, True), False)
        undo = await self.post(f"changes/{review['pending']['id']}/rollback")
        (self.root / "b").write_bytes(b"user edit")
        result = await self.vote(undo, True)
        self.assertEqual((await self.outcomes(result))[-1]["error"], "conflict")
        self.assertEqual((self.root / "a").read_bytes(), b"original")
        self.assertEqual((self.root / "b").read_bytes(), b"user edit")
        self.assertFalse((await self.get("changes"))[0]["rolled_back"])
        self.assertEqual(await self.events(result, "rollback"), [])

    async def test_code_mode_rejects_unadvertised_tools_before_dispatch(self):
        invalid = [
            ("write_file", {"path": "x", "content": "bad"}),
            ("bg_start", {"profile": "python_unittest"}),
            ("exec_shell", {"profile": "python_version"}),
            ("rollback_changes", {"change_id": "old"}),
            ("rollback_changes", {"change_id": []}),
            ("rollback_changes", {"change_id": {}}),
            ("ssh_exec", {"target": "ssh:example", "profile": "test"}),
            ("mcp__other__test", {}),
        ]
        done = await self.send(reply(*invalid))
        catalog = await self.get("tools?mode=code")
        self.assertEqual(self.model.await_args.kwargs["tools"], catalog)
        self.assertEqual({spec["name"] for spec in catalog},
                         {"read_file", "grep", "glob", "git_status", "git_diff", "edit_files",
                          "symbol_lookup", "project_context", "lsp_inspect"})
        outcomes = await self.outcomes(done)
        self.assertEqual([o["status"] for o in outcomes], ["failed"] * len(invalid))
        self.assertEqual(await self.events(done, "dispatched"), [])
        self.assertFalse((self.root / "x").exists())
        self.assertEqual(await self.get("jobs"), [])

    async def test_automatic_tests_require_second_approval_and_report_exit_to_model(self):
        source = ("import unittest\nfrom calc import value\nclass Test(unittest.TestCase):\n"
                  "    def test_value(self): self.assertEqual(value, 42)\n")
        review = await self.send(edits(create("calc.py", "value = 42\n"), create("test_calc.py", source)))
        tests = await self.vote(review, True)
        self.assertNotEqual(review["pending"]["id"], tests["pending"]["id"])
        self.assertEqual(self.model.await_count, 1)
        done = await self.vote(tests, True)
        self.assertEqual(done["state"], "completed")
        report, = await self.events(done, "test_result")
        self.assertEqual(report["job_id"], tests["pending"]["id"])
        self.assertEqual(report["exit_code"], 0)
        self.assertIn("Ran 1 test", report["stderr_tail"])
        messages = self.model.await_args.args[2]
        self.assertEqual(json.loads(messages[-1]["content"])["result"]["state"], "succeeded")
        self.assertFalse((self.root / "__pycache__").exists())

    async def test_restored_undispatched_test_approval_is_not_a_job(self):
        review = await self.post("tests")
        op = review["pending"]
        with self.store.db:
            self.store.unknown(review["id"], op["id"], "restored_snapshot")
        self.assertEqual(await self.get("jobs"), [])
        self.assertIsNone(self.store.job(op["id"]))
        self.assertEqual((await self.api.get("jobs/" + op["id"])).status_code, 404)
        self.assertEqual(await self.events(review, "dispatched"), [])
        self.model.assert_not_awaited()

    async def test_manual_zero_test_suite_does_not_claim_success_or_use_model(self):
        done = await self.vote(await self.post("tests"), True)
        self.assertEqual(done["steps"], 0)
        report, = await self.events(done, "test_result")
        self.assertIn(report["exit_code"], (0, 5))  # Older unittest versions return zero.
        self.assertIn("Ran 0 tests", report["stderr_tail"])
        self.assertEqual(report["error"], "no_tests")
        self.assertEqual((await self.outcomes(done))[0]["status"], "failed")
        self.assertNotIn("通过", done["answer"])
        job, = await self.get("jobs")
        self.assertEqual((job["job_id"], job["receipt"]), (report["job_id"], "failed"))
        log = await self.get(f"jobs/{job['job_id']}/logs?stream=stderr")
        self.assertIn("Ran 0 tests", log["text"])
        self.model.assert_not_awaited()

    async def test_failing_test_reaches_model_before_a_separately_approved_fix(self):
        source = ("import unittest\nfrom calc import value\nclass Test(unittest.TestCase):\n"
                  "    def test_value(self): self.assertEqual(value, 42)\n")
        (self.root / "test_calc.py").write_text(source, encoding="utf-8")
        review = await self.send(
            edits(create("calc.py", "value = 1\n")),
            reply(("read_file", {"path": "calc.py"})),
            edits({"path": "calc.py", "old": "1", "new": "42", "expected_sha256": "read"}))
        fix = await self.vote(await self.vote(review, True), True)
        self.assertEqual(fix["state"], "waiting")
        self.assertNotEqual(fix["pending"]["id"], review["pending"]["id"])
        self.assertEqual((self.root / "calc.py").read_bytes(), b"value = 1\n")
        failed = json.loads(self.model.await_args_list[1].args[2][-1]["content"])
        self.assertEqual(failed["error"], "tests_failed")
        self.assertIn("AssertionError", failed["result"]["stderr_tail"])
        job, = await self.get("jobs")
        self.assertEqual(job["receipt"], "failed")
        detail = await self.get("jobs/" + job["job_id"])
        self.assertEqual(detail["state"], "failed")
        self.assertEqual(detail["exit_code"], failed["result"]["exit_code"])
        log = await self.get(f"jobs/{job['job_id']}/logs?stream=stderr")
        self.assertIn("AssertionError", log["text"])
        done = await self.vote(await self.vote(fix, True), True)
        self.assertEqual(done["state"], "completed")
        self.assertEqual((self.root / "calc.py").read_bytes(), b"value = 42\n")
        reports = await self.events(done, "test_result")
        self.assertEqual([r["state"] for r in reports], ["failed", "succeeded"])
        self.assertEqual(len(await self.get("changes")), 2)

    async def test_cancelling_inflight_tests_stops_actual_runner_job(self):
        script = ("import time, unittest\nfrom pathlib import Path\nclass Test(unittest.TestCase):\n"
                  "    def test_wait(self):\n        Path('started').touch()\n        time.sleep(30)\n")
        (self.root / "test_wait.py").write_text(script, encoding="utf-8")
        review = await self.post("tests")
        path = "runs/" + review["id"]
        async with asyncio.timeout(12):
            await self.vote(review, True, background=True)
            while not (self.root / "started").exists():
                await asyncio.sleep(.05)
            job, = await self.get("jobs")
            self.assertEqual((await self.get("jobs/" + job["job_id"]))["state"], "running")
            await self.post(path + "/cancel")
            await self.api.get(path + "/stream")
        self.assertEqual((await self.get(path))["state"], "cancelled")
        report, = await self.events(review, "test_result")
        self.assertEqual(report["state"], "cancelled")
        self.assertEqual((await self.get("jobs/" + job["job_id"]))["state"], "cancelled")
        self.model.assert_not_awaited()
