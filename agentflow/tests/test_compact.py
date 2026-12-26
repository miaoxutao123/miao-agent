import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock

from miao.clients import encode
from miao.engine import Engine, SYSTEM
from miao.store import Store


def answer(text="", *calls):
    return {"role": "assistant", "content": text, "tool_calls": list(calls)}, "fixture", None


def read(call_id):
    return {"id": call_id, "name": "read_file", "arguments": {"path": "字幕.txt"}}


class CompactTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.gateway, self.runner = AsyncMock(), AsyncMock()
        self.runner.execute.return_value = {"status": "ok", "result": {"sha256": "b" * 64}}
        self.open_store()

    def open_store(self):
        self.store = Store(self.root / "flow.db", self.root, "test")
        self.addCleanup(self.store.db.close)
        self.engine = Engine(self.store, self.gateway, self.runner, context_bytes=2048)

    def checkpoints(self, run):
        return [e["body"] for e in self.store.events(run["id"]) if e["kind"] == "checkpoint"]

    def last_history(self):
        messages = self.gateway.generate.await_args.args[2]
        self.assertEqual(messages[0], SYSTEM)
        return messages[1:]

    async def test_manual_keeps_originals_and_reopens_from_checkpoint(self):
        self.gateway.generate.side_effect = [
            answer("", read("a")), answer("Finished. " * 200), answer("other"), answer("已恢复")]
        done = await self.engine.submit("s", "1", "目标为黑场过渡 🎬 tag=MIAO-26")
        original = self.store.events(done["id"])
        other = await self.engine.submit("else", "1", "unrelated secret")
        with self.assertRaises(KeyError):
            self.engine.compact("missing")
        info = self.engine.compact("s")
        self.assertTrue(info["compacted"])
        self.assertEqual(info["through_seq"], original[-2]["seq"])
        self.assertIn("MIAO-26", info["summary"])
        self.assertIn("b" * 64, info["summary"])
        self.assertEqual(info["sources"][1]["sha256"], "b" * 64)
        self.assertEqual(info["sources"][1]["run_id"], done["id"])
        self.assertNotIn("secret", info["summary"])
        self.assertLess(info["after_bytes"], info["before_bytes"])
        self.assertEqual(self.store.events(done["id"])[:-1], original)
        self.assertFalse(self.engine.compact("s")["compacted"])
        self.assertEqual(self.checkpoints(done), [info])
        self.assertEqual(len(self.store.context(other)), 2)
        self.store.db.close()
        self.open_store()
        self.assertEqual(self.store.view(done["id"]), done)
        await self.engine.submit("s", "2", "Continue")
        history = self.last_history()
        self.assertEqual([m["role"] for m in history], ["assistant", "user"])
        self.assertIn(info["summary"], history[0]["content"])
        self.assertEqual(len(encode(history[:1]).encode()), info["after_bytes"])

    async def test_auto_keeps_recent_tool_group_and_initial_goal(self):
        self.gateway.generate.side_effect = [
            answer("历史" * 180), answer("", read("one"), read("two")), answer("Done"),
            answer("🖼" * 800), answer("retained")]
        first = await self.engine.submit("s", "1", "Always keep 字幕")
        await self.engine.submit("s", "2", "Check both")
        third = await self.engine.submit("s", "3", "本次任务" * 60)
        checkpoint, = self.checkpoints(third)
        self.assertEqual(checkpoint["trigger"], "auto")
        self.assertEqual(checkpoint["through_seq"], self.store.events(first["id"])[-2]["seq"])
        history = self.last_history()
        self.assertLessEqual(len(encode(history).encode()), 2048)
        self.assertEqual([r["role"] for r in history],
                         ["assistant", "user", "assistant", "tool", "tool", "assistant", "user"])
        self.assertEqual([r["tool_call_id"] for r in history[3:5]], ["one", "two"])
        fourth = await self.engine.submit("s", "4", "continue")
        latest, = self.checkpoints(fourth)
        self.assertGreater(latest["through_seq"], checkpoint["through_seq"])
        self.assertIn("Always keep 字幕", latest["summary"])
        self.assertEqual(latest["sources"][0], checkpoint["sources"][0])
        self.assertNotIn("\ufffd", latest["summary"])

    async def test_waiting_operation_survives_manual_compaction_and_restart(self):
        write = {"id": "w", "name": "write_file", "arguments": {"path": "new", "content": "好"}}
        self.gateway.generate.side_effect = [
            answer("OK"), answer("", read("r"), write, read("later")), answer("denied")]
        await self.engine.submit("s", "1", "不可写")
        waiting = await self.engine.submit("s", "2", "Check")
        op = waiting["pending"]
        checkpoint = self.engine.compact("s")
        self.assertLess(checkpoint["through_seq"], self.store.events(waiting["id"])[0]["seq"])
        self.assertEqual(checkpoint["pending_operation_ids"][0], op["id"])
        self.assertEqual(len(checkpoint["pending_operation_ids"]), 2)
        self.store.db.close()
        self.open_store()
        self.assertEqual(self.store.view(waiting["id"]), waiting)
        done = await self.engine.approve(waiting["id"], op["id"], op["fingerprint"], False)
        self.assertEqual(done["state"], "completed")
        self.assertEqual(self.runner.execute.await_count, 2)
        history = self.last_history()
        self.assertEqual(history[-4]["tool_calls"], [read("r"), write, read("later")])
        self.assertEqual([m["tool_call_id"] for m in history[-3:]], ["r", "w", "later"])
        self.assertEqual(json.loads(history[-2]["content"])["status"], "denied")

    async def test_unknown_receipt_is_never_folded_or_replayed(self):
        self.gateway.generate.side_effect = [answer("OK"), answer("", read("lost"))]
        self.runner.execute.side_effect = TimeoutError()
        await self.engine.submit("s", "1", "first goal")
        unknown = await self.engine.submit("s", "2", "pending step")
        self.assertEqual(unknown["state"], "unknown")
        info = self.engine.compact("s")
        self.assertEqual(info["pending_operation_ids"], [unknown["pending"]["id"]])
        self.assertNotIn("pending step", info["summary"])
        self.store.db.close()
        self.open_store()
        self.assertEqual(await self.engine.advance(unknown["id"]), unknown)
        self.runner.execute.assert_awaited_once()

    async def test_large_tool_output_has_traceable_preview(self):
        text = "开始\n" + '"\\' * 80 + "片段 🎬\n" * 55_000 + '"\\' * 80 + "The end"
        self.runner.execute.return_value = {"status": "ok", "result": {"text": text, "sha256": "a" * 64}}
        self.gateway.generate.side_effect = [answer("", read("r")), answer("OK")]
        run = await self.engine.submit("s", "1", "show excerpt")
        self.assertEqual(run["state"], "completed")
        history = self.last_history()
        self.assertLessEqual(len(encode(history).encode()), 2048)
        self.assertEqual(history[-1]["tool_call_id"], "r")
        preview = json.loads(history[-1]["content"])
        self.assertTrue(preview["truncated"])
        self.assertIn("开始", preview["preview"])
        self.assertIn("The end", preview["preview"])
        self.assertEqual(preview["result"]["sha256"], "a" * 64)
        original = self.store.events(preview["source_run"], preview["source_seq"] - 1)[0]
        self.assertEqual(json.loads(original["body"]["content"]), self.runner.execute.return_value)

    async def test_active_user_message_over_soft_budget_is_kept(self):
        prompt = "首尾保留全文 " * 500
        self.gateway.generate.return_value = answer("OK")
        result = await self.engine.submit("s", "1", prompt)
        self.assertEqual(self.last_history(), [{"role": "user", "content": prompt}])
        self.assertEqual(self.checkpoints(result), [])

    async def test_reopen_with_smaller_budget_reduces_old_summary(self):
        self.engine = Engine(self.store, self.gateway, self.runner)
        self.gateway.generate.side_effect = [answer("结果" * 500), answer("OK")]
        await self.engine.submit("s", "1", "保留目标 " * 300)
        self.assertGreater(self.engine.compact("s")["after_bytes"], 1024)
        self.store.db.close()
        self.open_store()
        self.engine = Engine(self.store, self.gateway, self.runner, context_bytes=1024)
        await self.engine.submit("s", "2", "continue")
        history = self.last_history()
        self.assertLessEqual(len(encode(history).encode()), 1024)
        self.assertIn("保留目标", history[0]["content"])
