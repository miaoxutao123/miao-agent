"""Long-running context projections use bounded, attributable sources without replaying old operations."""
import json
from pathlib import Path
import tempfile
import unittest

from miao.clients import encode
from miao.compact import byte_size
from miao.store import Store, uid


class ContextStress(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.open()

    def open(self):
        self.store = Store(self.root / "history.db", self.root, "history")
        self.addCleanup(self.store.db.close)

    def turn(self, prompt, answer="done", session="main", *, state="completed", payload=None):
        rid, _ = self.store.create(session, uid(), prompt, "role:main")
        with self.store.db:
            if payload is not None:
                calls = [{"name": "read_file", "arguments": {"path": name}, "id": name}
                         for name in ("first", "second")]
                self.store.event(rid, "message", {"role": "assistant", "content": "", "tool_calls": calls})
                for call in calls:
                    body = {"status": "ok", "result": {"text": payload, "sha256": "a" * 64}}
                    self.store.event(rid, "message", {"role": "tool", "content": encode(body),
                                                      "tool_call_id": call["id"]})
            if state == "completed":
                self.store.event(rid, "message", {"role": "assistant", "content": answer})
            self.store.state(rid, state)
        return self.store.run(rid)

    def test_decision_and_targeted_fact_survive_rollover_and_reopen(self):
        refs, cuts = {}, []
        for index in range(96):
            goal = {0: "移植项目 起点 361", 5: "约束：导出格式必须使用 UTF-8 🎬",
                    48: "中段组件 NODE_FLAGS 的编号为 832。", 95: "本轮交付编号 154"}.get(index, "检查单元")
            run = self.turn(goal, "review" * 500)
            refs[index] = (run["id"], self.store.events(run["id"])[0]["seq"])
            if index % 4 == 3:
                self.store.context(run, 4096)
                cuts.append(self.store.last(run["id"], "checkpoint")["through_seq"])
        self.assertEqual(cuts, sorted(set(cuts)))
        self.store.db.close()
        self.open()
        probe = self.turn("复述 `NODE_FLAGS` 对应编号和导出格式。", state="ready")
        messages, info = self.store.project_candidate(probe, 4096)
        text = encode(messages)
        for marker in ("起点 361", "UTF-8 🎬", "编号为 832", "交付编号 154"):
            self.assertIn(marker, text)
        self.assertLessEqual(byte_size(messages), 4096)
        self.assertNotIn("编号为 832", info["summary"])
        self.assertEqual(info["recalled_sources"], [{"run_id": refs[48][0], "seq": refs[48][1]}])
        self.assertIn({"run_id": refs[5][0], "seq": refs[5][1]}, info["sources"])
        self.assertEqual(self.store.context(probe, 4096), messages)

    def test_only_completed_user_text_in_the_current_session_is_recalled(self):
        self.turn("first")
        good = self.turn("字段 CACHE_SLOT 的编号为 A1。")
        self.turn("字段 CACHE_SLOT 的编号为 B2。", session="other")
        self.turn("字段 CACHE_SLOT 的编号为 C3。", state="blocked")
        self.turn("字段 CACHE_SLOT 的编号为 D4。", state="cancelled")
        self.turn("CACHE_SLOT_INDEX 为 E5。", "CACHE_SLOT = F6", payload="CACHE_SLOT = G7")
        self.turn("CACHE_SLOT 的编号？")
        self.turn("next", "填充" * 1500)
        self.turn("again", "填充" * 1500)
        current = self.turn("CACHE_SLOT 的编号？", state="ready")
        messages, info = self.store.project_candidate(current, 2048)
        self.assertEqual([r["run_id"] for r in info["recalled_sources"]], [good["id"]])
        # The ordinary transcript may still contain the assistant reply. The user excerpt must not.
        data = messages[0]["content"].split("历史用户原话摘录")[-1]
        self.assertIn("编号为 A1", data)
        for bystander in ("B2", "C3", "D4", "E5", "F6", "G7"):
            self.assertNotIn(bystander, data)
        self.assertFalse(self.store.last(current["id"], "checkpoint"))

    def test_large_preview_batches_do_not_keep_rescanning_archived_outputs(self):
        first = self.turn("root", payload="archive" * 50000)
        recent = self.turn("latest", payload="ok")
        active = self.turn("continue", state="ready", payload="last" * 9000)
        messages = self.store.context(active, 16384)
        cut = self.store.last(active["id"], "checkpoint")
        self.assertEqual(cut["through_seq"], self.store.events(first["id"])[-2]["seq"])
        self.assertIn("latest", encode(messages))
        self.assertNotIn("archive", encode(messages))
        self.assertEqual([m["tool_call_id"] for m in messages if m["role"] == "tool"],
                         ["first", "second", "first", "second"])
        self.assertTrue(all(json.loads(m["content"])["truncated"] for m in messages[-2:]))
        again, info = self.store.project_candidate(active, 16384)
        self.assertEqual(again, messages)
        self.assertFalse(info["compacted"])
        self.assertLess(info["before_bytes"], cut["before_bytes"] // 4)
        self.assertEqual(self.store.run(recent["id"]), recent)
        self.assertGreater(len(self.store.events(first["id"])[2]["body"]["content"]), 300000)

    def test_tight_budget_retains_latest_goal_even_after_two_long_tool_replies(self):
        self.turn("start", payload="A" * 4000)
        self.turn("约束：keep UTF-8")
        self.turn("最新交付编号 154", payload="B" * 4200)
        active = self.turn("continue", state="ready")
        history, info = self.store.project_candidate(active, 1024)
        self.assertIn("最新交付编号 154", encode(history))
        self.assertIn("keep UTF-8", info["summary"])
        self.assertLessEqual(info["after_bytes"], 1024)

    def test_unrelated_requests_and_manual_compaction_do_not_reinject_excerpts(self):
        self.turn("start")
        self.turn("“存储层”编号 OP-739。")
        for i in range(4):
            self.turn(f"read {i}", "x" * 2048)
        old = self.store.compact("main", 2048)
        self.assertEqual(old["recalled_sources"], [])
        current = self.turn("“存储层”编号是什么？", state="ready")
        self.assertIn("OP-739", encode(self.store.context(current, 2048)))
        with self.store.db:
            self.store.state(current["id"], "cancelled")
        other = self.turn("无关问题", state="ready")
        self.assertNotIn("OP-739", encode(self.store.context(other, 2048)))
