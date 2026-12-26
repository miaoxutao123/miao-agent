"""Recovery through the daemon, a scripted gateway and the real Rust runner."""
import hashlib
import unittest

from miao import edit_recovery
from miao.store import Store, fingerprint

import test_coding as base
import test_isolated_flow as isolated


def read(path="file.py", **window):
    return base.reply(("read_file", {"path": path, **window}))


def edit(old, new, path="file.py"):
    return {"path": path, "old": old, "new": new, "expected_sha256": "read"}


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = base.CodingTests.asyncSetUp
    send, post, get = base.CodingTests.send, base.CodingTests.post, base.CodingTests.get
    vote, outcomes, events = base.CodingTests.vote, base.CodingTests.outcomes, base.CodingTests.events

    async def test_covered_windows_nudge_then_break_the_read_loop(self):
        (self.root / "file.py").write_bytes(b"a\nb\nc\n")
        run = await self.send(read(limit=2), read(offset=2), read(offset=1, limit=2), read(limit=1),
                              base.edits(edit("a", "d")))
        events = await self.events(run, "coding_recovery")
        self.assertEqual([e["kind"] for e in events], ["read_repeated", "read_repeated", "edit_refocused"])
        self.assertEqual([e["count"] for e in events], [1, 2, 2])
        self.assertIn("完整覆盖", self.model.await_args_list[3].args[2][0]["content"])
        offered = {tool["name"] for tool in self.model.await_args.kwargs["tools"]}
        self.assertNotIn("read_file", offered)
        self.assertIn("edit_files", offered)
        self.assertEqual(run["state"], "waiting")
        self.assertEqual(len(await self.outcomes(run)), 4)

    async def test_new_range_and_changed_version_reset_the_streak(self):
        path = self.root / "file.py"
        path.write_bytes(b"a\nb\n")
        messages = iter([read(limit=1), read(limit=1), read(offset=1), read(offset=1),
                         read(), base.edits(edit("    x", "    q"))])

        async def generate(*args, **kwargs):
            if self.model.await_count == 5:
                path.write_bytes(b"x\ny\n")
            return next(messages)

        self.model.side_effect = generate
        run = await self.post("sessions/example/messages", {"message_id": "m1", "text": "edit", "mode": "code"})
        events = await self.events(run, "coding_recovery")
        self.assertEqual([e["kind"] for e in events], [
            "read_repeated", "read_repeated", "version_changed", "old_repaired"])
        self.assertEqual(len(edit_recovery.windows(self.store, run["id"])["file.py"]), 1)
        item = run["pending"]["body"]["arguments"]["edits"][0]
        self.assertEqual(item["expected_sha256"], hashlib.sha256(b"x\ny\n").hexdigest())
        self.assertEqual(item["old"], "x")

    async def test_repaired_proposal_is_fingerprinted_before_review_and_cannot_follow_a_file_change(self):
        path = self.root / "file.py"
        path.write_bytes(b"if True:\r\n\tmsg = 4\r\n")
        run = await self.send(read(), base.edits(edit("    msg = 4", "    msg = 5")))
        op = run["pending"]
        change = op["body"]["arguments"]["edits"][0]
        self.assertEqual((change["old"], change["new"]), ("\tmsg = 4", "\tmsg = 5"))
        self.assertEqual(op["fingerprint"], fingerprint(self.store.scope, run["id"], op["id"], op["body"]))
        self.assertFalse(await self.events(run, "approval"))
        path.write_bytes(b"if True:\n\tmsg = 8\n")
        done = await self.vote(run, True)
        self.assertEqual((await self.outcomes(done))[-1]["error"], "conflict")
        self.assertEqual(path.read_bytes(), b"if True:\n\tmsg = 8\n")

    async def test_reopen_uses_receipts_and_preserves_pending_bytes(self):
        path = self.root / "file.py"
        path.write_bytes(b"msg = 4\n")
        run = await self.send(read(), read(), base.edits(edit("    msg = 4", "    msg = 5")))
        path.write_bytes(b"msg = 33\n")
        reopened = Store(self.root.parent / "flow.db", self.root, "test")
        try:
            self.assertEqual(reopened.view(run["id"])["pending"], run["pending"])
            files = edit_recovery.windows(reopened, run["id"])
            self.assertEqual(files["file.py"][-1]["count"], 1)
            proposal = edit("    msg = 33", "    msg = 44") | {"expected_sha256": files["file.py"][-1]["sha256"]}
            self.assertEqual(edit_recovery.assess(self.root, [proposal], files), [])
            self.assertEqual(proposal["old"], "    msg = 33")
            with reopened.db:
                reopened.event(run["id"], "plan", [{"state": "active", "kind": "edit"}])
            self.assertEqual(edit_recovery.windows(reopened, run["id"]), {})
        finally:
            reopened.db.close()

    async def test_model_ignoring_read_pause_cannot_dispatch_more_reads(self):
        (self.root / "file.py").write_bytes(b"a\n")
        run = await self.send(read(), read(), read(), read())
        self.assertEqual(run["state"], "blocked")
        self.assertEqual(len(await self.events(run, "dispatched")), 3)
        self.assertFalse(await self.events(run, "approval"))

    async def test_eol_preserves_disk_bytes_after_approval(self):
        path = self.root / "file.py"
        path.write_bytes(b"a\r\nb\r\nc")
        run = await self.send(read(), base.edits(edit("a\nb", "a\nd")))
        item = run["pending"]["body"]["arguments"]["edits"][0]
        self.assertEqual(item["old"], "a\r\nb")
        self.assertEqual(path.read_bytes(), b"a\r\nb\r\nc")
        tests = await self.vote(run, True)
        self.assertEqual(tests["pending"]["body"]["name"], "bg_start")
        self.assertEqual(path.read_bytes(), b"a\r\nd\r\nc")

    async def test_ambiguity_reprompts_once_without_approval_or_a_write(self):
        path = self.root / "file.py"
        path.write_bytes(b"a\nb\na\n")
        run = await self.send(read(), base.edits(edit("a", "c")), base.edits(edit("a\nb", "c\nb")))
        failure = (await self.outcomes(run))[-1]
        self.assertEqual(failure["error"], "ambiguous_edit")
        self.assertIn("多处", failure["hint"])
        self.assertEqual(failure["read_context"][0], {"line": 1, "text": "a\nb"})
        self.assertEqual(run["state"], "waiting")
        self.assertEqual(run["pending"]["body"]["arguments"]["edits"][0]["old"], "a\nb")
        self.assertFalse(await self.events(run, "approval"))
        self.assertEqual(len(await self.events(run, "dispatched")), 1)
        self.assertEqual(path.read_bytes(), b"a\nb\na\n")

    async def test_unseen_line_or_ambiguous_indent_rejects_whole_batch(self):
        path = self.root / "file.py"
        path.write_bytes(b"a\nx\n")
        (self.root / "other.py").write_bytes(b"y\n")
        first = edit("  y", "  z", "other.py")
        run = await self.send(read(limit=1), read("other.py"), base.edits(first, edit("  x", "  w")))
        self.assertEqual(first["old"], "  y")
        self.assertEqual((await self.outcomes(run))[-1]["read_context"], [])
        self.assertEqual((await self.outcomes(run))[-1]["error"], "ambiguous_edit")
        self.assertFalse(await self.events(run, "approval"))
        self.assertEqual(path.read_bytes(), b"a\nx\n")
        self.assertEqual((self.root / "other.py").read_bytes(), b"y\n")
        for text, old, new in [("x\n\tx\n", "  x", "  y"), ("x", "  x", "    y"),
                               ("x = 1", "x=1", "x=2"), ("x\r\ny\n", "x\ny", "x\nz")]:
            self.assertIsNone(edit_recovery._align(text, old, new))


class IsolatedRecoveryTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = isolated.IsolatedTests.asyncSetUp
    post, get, events = base.CodingTests.post, base.CodingTests.get, base.CodingTests.events

    async def test_invalid_match_never_consumes_delegation(self):
        (self.root / "file.py").write_bytes(b"x = 1\n")
        self.model.side_effect = [isolated.say("EDIT Update file"), read(), base.edits(edit("x=1", "x=2")),
                                  base.edits(edit("x = 1", "x = 2"))]
        run = await self.post(self.url, self.body | {"approval_mode": "auto"})
        self.assertEqual(run["pending"]["body"]["name"], "bg_start")
        self.assertEqual(run["auto"]["used"], 1)
        self.assertEqual([e["kind"] for e in await self.events(run, "coding_recovery")], ["match_required"])
        self.assertEqual((self.root / "file.py").read_bytes(), b"x = 1\n")
