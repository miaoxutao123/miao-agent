"""Use a real Rust receipt and lose the in-process acknowledgement before SQLite commits."""
import asyncio
from pathlib import Path
import unittest
from unittest.mock import patch

import test_coding as base
import test_isolated_flow as isolated
from miao import coding


class TestReceiptTests(unittest.TestCase):
    def test_skips_are_not_counted_as_passes(self):
        def outcome(line):
            return coding.test_outcome("pytest", {"status": "ok", "result": {
                "state": "succeeded", "exit_code": 0, "stdout_tail": "100 passed in an earlier run\n" + line}})

        mixed = outcome("20 passed, 2 skipped, 1 xfailed in 0.04s\n")
        self.assertEqual(mixed["status"], "ok")
        self.assertEqual(mixed["result"]["test_counts"], {"passed": 20, "skipped": 2, "xfailed": 1})
        self.assertIn("1 项预期失败", coding.summary_counts(mixed["result"]))
        self.assertEqual(outcome("2 skipped in 0.02s")["error"], "no_tests")
        self.assertEqual(outcome("3 passed in 0.03s")["status"], "ok")


class CheckpointTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = isolated.IsolatedTests.asyncSetUp
    post, get = base.CodingTests.post, base.CodingTests.get
    vote, events = base.CodingTests.vote, base.CodingTests.events

    async def start(self, second=False):
        say = isolated.say
        self.model.side_effect = [
            say("EDIT First\nEDIT Second" if second else "EDIT First"),
            base.edits(base.create("a.py", "x = 1\n")), say("First done"),
            *([base.edits(base.create("b.py", "y = 2\n")), say("Second done")] if second else []),
            say("Verified\nPASS")]
        run = await self.post(self.url, self.body)
        self.path = "runs/" + run["id"]
        self.work = Path(run["isolation"]["workspace"])
        return run

    async def current(self):
        snapshot = (await self.get(self.path + "/checkpoints"))["current"]
        self.assertEqual((await self.get("checkpoints"))["items"], [snapshot])
        return snapshot

    async def conflict(self, **body):
        result = await self.api.post(self.path + "/resume", json=body)
        self.assertEqual(result.status_code, 409, result.text)

    async def interrupt(self, run):
        with patch.object(self.store, "complete_op", side_effect=OSError("receipt lost")):
            interrupted = await self.vote(run, True)
        self.assertEqual(interrupted["state"], "unknown")
        checkpoint = await self.current()
        self.assertEqual(checkpoint["action"], "restore")
        return {"checkpoint_seq": checkpoint["seq"], "verify_receipt": True}

    async def test_pause_and_resume_once_with_matching_tree(self):
        run = await self.start(second=True)
        for enabled in (True, False, True):
            run = await self.post(self.path + "/pause", {"after_step": enabled})
            self.assertEqual(run["pause_after_step"], enabled)
        paused = await self.vote(await self.vote(run, True), True)
        self.assertEqual(paused["state"], "paused")
        self.assertFalse(paused["pause_after_step"])
        cp = await self.current()
        self.assertEqual((cp["completed"], cp["total"], cp["step_id"], cp["files"]), (1, 3, "2", 1))
        history = (await self.get(self.path + "/checkpoints"))["history"]
        self.assertEqual([(h["kind"], h["step_id"]) for h in history[:2]], [("paused", "2"), ("milestone", "1")])
        resume = {"checkpoint_seq": cp["seq"]}
        await self.conflict(checkpoint_seq=cp["seq"] - 1)
        for name in ("a.py", "test_sample.py", "extra.py"):
            path = self.work / name
            original = path.read_bytes() if path.exists() else None
            path.write_bytes(b"broken")
            await self.conflict(**resume)
            self.assertEqual(cp, await self.current())
            if original is None:
                path.unlink()
            else:
                path.write_bytes(original)
        replies = await asyncio.gather(*(self.api.post(self.path + "/resume", json=resume) for _ in range(2)))
        self.assertEqual(sorted(r.status_code for r in replies), [200, 409])
        next_run = await self.get(self.path)
        self.assertEqual(next_run["pending"]["body"]["arguments"]["edits"][0]["path"], "b.py")
        done = await self.vote(await self.vote(next_run, True), True)
        self.assertEqual(done["review"]["verdict"], "pass")
        history = (await self.get(self.path + "/checkpoints"))["history"]
        self.assertEqual([e["kind"] for e in history].count("test"), 2)
        self.assertEqual(history[0]["steps"], done["steps"])
        self.assertEqual(history[0]["kind"], "finished")
        self.assertFalse((await self.get("checkpoints"))["items"])

    async def test_committed_edit_and_test_can_be_adopted_once(self):
        run = await self.start()
        edit = await self.interrupt(run)
        await self.conflict(verify_receipt=True)
        await self.conflict(checkpoint_seq=edit["checkpoint_seq"])
        path = self.work / "a.py"
        path.write_bytes(b"changed")
        await self.conflict(**edit)
        path.write_bytes(b"x = 1\n")
        test = await self.post(self.path + "/resume", edit)
        self.assertEqual(test["pending"]["body"]["name"], "bg_start")
        await self.conflict(**edit)
        job = await self.interrupt(test)
        finished = await self.post(self.path + "/resume", job)
        self.assertEqual(finished["review"]["verdict"], "pass")
        await self.conflict(**job)
        for kind, n in (("dispatched", 2), ("approval", 2), ("restored", 2),
                        ("test_started", 1), ("test_result", 1), ("isolated_change", 1)):
            self.assertEqual(len(await self.events(run, kind)), n)
        self.assertEqual((await self.events(run, "test_result"))[0]["job_id"], test["pending"]["id"])

    async def test_targeted_restore_preserves_full_suite_approval(self):
        (self.root / "calc.py").write_bytes(b"value = 0\n")
        (self.root / "test_calc.py").write_bytes(
            b"import unittest\nfrom calc import value\nclass Case(unittest.TestCase):\n"
            b"    def test_calc(self): self.assertEqual(value, 1)\n")
        edit = {"path": "calc.py", "expected_sha256": "read", "old": "value = 0", "new": "value = 1"}
        self.model.side_effect = [isolated.say("EDIT Fix calc"), base.reply(("read_file", {"path": "calc.py"})),
                                  base.edits(edit), isolated.say("done"), isolated.say("Verified\nPASS")]
        run = await self.post(self.url, self.body)
        self.path = "runs/" + run["id"]
        target = await self.vote(run, True)
        self.assertEqual(target["pending"]["body"]["arguments"]["targets"], ["test_calc.py"])
        request = await self.interrupt(target)
        spaces = self.api._transport.app.state.engine.spaces
        saved = await spaces.status(run["id"], target["pending"]["id"])
        for mismatch in ({"job_id": "other"}, {"targets": ["test_sample.py"]}, {"state": "running"}):
            with patch.object(spaces, "status", return_value=saved | {"result": saved["result"] | mismatch}):
                await self.conflict(**request)
        full = await self.post(self.path + "/resume", request)
        self.assertNotIn("targets", full["pending"]["body"]["arguments"])
        self.assertNotEqual(full["pending"]["fingerprint"], target["pending"]["fingerprint"])
        self.assertEqual(len(await self.events(run, "test_started")), 1)
        result = await self.vote(full, True)
        self.assertEqual([r["scope"] for r in await self.events(result, "test_result")], ["targeted", "full"])

    async def test_failed_test_remains_a_failure_after_restore(self):
        (self.root / "test_sample.py").write_bytes(b"raise ValueError('expected fixture failure')\n")
        ready = await self.vote(await self.start(), True)
        await self.post(self.path + "/pause", {"after_step": True})
        job = await self.interrupt(ready)
        done = await self.post(self.path + "/resume", job)
        self.assertEqual(done["plan"][0]["error"], "tests_failed")
        self.assertEqual(done["review"]["verdict"], "changes_requested")
        self.assertFalse(done["pause_after_step"])

    async def test_missing_or_reverted_marker_leaves_unknown(self):
        run = await self.start()
        edit = await self.interrupt(run)
        change = self.work.parent / "changes" / run["pending"]["id"]
        (change / "rolled_back").write_bytes(b"another-operation")
        await self.conflict(**edit)
        (change / "rolled_back").unlink()
        (change / "applied").unlink()
        await self.conflict(**edit)
        self.assertEqual((await self.current())["state"], "unknown")
        self.assertFalse(await self.events(run, "isolated_change"))

    async def test_reopened_approval_rechecks_unchanged_files(self):
        run = await self.start()
        self.store.reopened.add(run["id"])
        (self.work / "test_sample.py").write_bytes(b"# altered\n")
        op = run["pending"]
        response = await self.api.post(self.path + "/approvals/" + op["id"],
                                       json={"allow": True, "fingerprint": op["fingerprint"]})
        self.assertEqual(response.status_code, 409)
        self.assertFalse((self.work / "a.py").exists())
        self.assertFalse(await self.events(run, "dispatched"))
        self.assertEqual((await self.current())["action"], "approval")
