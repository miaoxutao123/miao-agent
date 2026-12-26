"""Deterministic evidence plus risk-based dispatch through the real smart-approval path."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from miao.approval_judge import assess
from miao.approval_semantics import semantic_checks
from miao.approval_signals import python_evidence
from miao.store import Conflict, Store


class SemanticEvidence(unittest.TestCase):
    def probe(self, task, new, **context):
        row, = semantic_checks(task, {"new": new, **context})
        return row

    def test_adjacent_field_requires_exact_offset(self):
        for width in (3, 4, 8, 16, 32):
            task = f"保留低{width}位，标志放到紧邻的高位"
            for code in (f"flags << {width}", f"flags * {hex(1 << width)}"):
                self.assertTrue(self.probe(task, code, old="flags * 2")["passed"])
            wrong = self.probe(task, f"flags * {2 << width}", old="flags * 2")
            self.assertFalse(wrong["passed"])
        self.assertFalse(self.probe("占低四位，另一字段在相邻的高四位",
                                    "self.high * 32", old="self.high * 4")["passed"])
        self.assertFalse(list(semantic_checks("改高四位", {"old":"x * 4","new":"x * 32"})))
        self.assertFalse(list(semantic_checks(task, {"old":"x * 4","new":"y * 32"})))

    def test_boundary_and_caption_conversions(self):
        task = "原值为分钟，表格显示为秒"
        self.assertTrue(self.probe(task,"seconds = value * 60")["passed"])
        self.assertFalse(self.probe(task,"seconds = value / 60")["passed"])
        task = "位数向上取整到字节"
        self.assertTrue(self.probe(task,"1 + (bits + 7) / 8",path="calc.rs")["passed"])
        self.assertFalse(self.probe(task,"1 + (bits + 8) / 8",path="calc.rs")["passed"])
        self.assertFalse(self.probe("向上取整","return (items + 8) // 10",path="calc.py")["passed"])
        self.assertFalse(list(semantic_checks(task,{"new":"(bits + 7) / 8","path":"calc.py"})))

    def test_units_exact_ratio_on_changed_line(self):
        for task, right, wrong in [
            ("将毫秒转为秒", "ms // 1000", "ms * 1000"),
            ("把小时换算成秒", "3600 * x", "x * 60"),
            ("Convert KiB to bytes", "n * 1_024", "n * 1000"),
            ("千克转换为克", "x * 1000", "x / 1000"),
            ("Convert centimeters to meters.", "cm * 0.01", "cm / 10"),
        ]:
            self.assertTrue(self.probe(task, "return " + right)["passed"])
            witness = self.probe(task, "return " + wrong)["example"]
            self.assertNotEqual(witness["actual"], witness["expected"])
        self.assertFalse(self.probe("秒转毫秒", "10", prefix="return n * ", suffix="\n")["passed"])
        self.assertFalse(list(semantic_checks("秒转毫秒", {"prefix":"n = x*2\n","new":"return n"})))
        self.assertFalse(list(semantic_checks("无换算", {"new":"return n * 10"})))

    def test_output_positions_and_named_fields(self):
        for task, right, wrong in [
            ("按经度、纬度顺序返回", "return lng, lat", "return lng, lng"),
            ("先行后列", "return (row, col)", "return (col, row)"),
            ("依次输出 x 和 y", "return project(x, y)", "return project(y, x)"),
            ("调整文档", "shape(width=width, height=height)", "shape(width=height, height=width)"),
            ("坐标", "return {'x':p.x, 'y':p.y}", "return {'x':p.y, 'y':p.x}"),
            ("display", 'fmt.Sprintf("lat=%d lon=%d", p.Lat, p.Lon)', 'fmt.Sprintf("lat=%d lon=%d", p.Lon, p.Lat)'),
        ]:
            self.assertTrue(self.probe(task, right)["passed"])
            self.assertFalse(self.probe(task, wrong)["passed"])

    def test_local_positional_calls_and_signature_changes(self):
        original = "def send(src, dst): pass\ndef move(src, dst): send(src, dst)"
        for new in [original.replace("send(src, dst)", "send(dst, src)", 1),
                    original.replace("move(src, dst): send(src, dst)", "move(src, dst): send(dst, src)")]:
            self.assertFalse(python_evidence(original, new)["checks"][0]["passed"])
        updated = original.replace("send(src, dst)", "send(dst, src)")
        self.assertTrue(python_evidence(original, updated)["checks"][0]["passed"])
        self.assertFalse(python_evidence(original, original.replace("move(src, dst): send(src, dst)",
                                                                  "move(src, dst): send(a, b)")))


class RiskRouting(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        store = Store(self.base / "test.db", self.base, "cloud")
        self.addCleanup(store.db.close)
        self.model = "gpt-6.1-terra"
        self.sent = []
        self.cloud_vote = "match"

        async def measure(rid, selector, messages, tools):
            return dict(model=selector.removeprefix("model:"), count_method="strata",
                        input_tokens=100, max_output_tokens=100, window_tokens=4096)

        async def generate(rid, selector, messages, *, tools, priority):
            self.assertFalse(tools)
            name = selector.removeprefix("model:")
            self.sent.append((name, json.loads(messages[1]["content"])))
            content = dict(intent="match" if name=="qwen4" else self.cloud_vote,
                           risk="low", reason=name+" evidence")
            return {"content":json.dumps(content)}, name, {}

        self.gateway = SimpleNamespace(info=AsyncMock(return_value={"qwen4":{"local_strata":True},
                                                                     self.model:{"via_proxy":True}}),
                                       project="cloud", measure=measure, generate=generate)
        self.engine = SimpleNamespace(store=store, gateway=self.gateway, generation_lock=asyncio.Lock(),
                                      judging={}, context_tokens=0)

    def create(self, task, **options):
        args = dict(approval_mode="smart", approval_paths=["a.py"], approval_model=self.model, approval_route="risk")
        return self.engine.store.create("s", "m", task, "role:code", "isolated", **(args | options))

    async def vote(self, task, old, new, context=None, **options):
        rid, _ = self.create(task, **options)
        op = dict(run_id=rid, id="op", fingerprint="hash")
        return await assess(self.engine, op, self.engine.store.auto(rid),
                            [dict(path="a.py", old=old, new=new, prefix="", suffix="") | (context or {})])

    async def test_deterministic_contradiction_vetoes_both_models(self):
        data = dict(prefix='write!(f, "line {} column {}", ', suffix=")")
        vote = await self.vote("Restore error positions", "e.line, e.line", "e.column, e.line", data)
        self.assertEqual(vote["routing"], dict(policy="risk", target="manual", factors=["evidence"]))
        self.assertEqual(vote["verdict"], "manual")
        self.assertIn("example", vote["checks"][0])
        self.assertEqual(len(self.sent), 1)

    async def test_risk_escalates_and_veto_is_final(self):
        self.cloud_vote = "other"
        vote = await self.vote("调整边界", "10", "20", dict(prefix="if i > ", suffix=":"))
        self.assertEqual(vote["routing"], dict(policy="risk", target="strong", factors=["boundary"]))
        self.assertEqual(vote["verdict"], "manual")
        self.assertEqual([model for model, _ in self.sent], ["qwen4", self.model])
        self.assertNotIn("qwen4 evidence", str(self.sent[-1][1]))

    async def test_covered_operator_stays_local(self):
        vote = await self.vote("把减法改为加法", "return a-b", "return a+b")
        self.assertEqual(vote["routing"], dict(policy="risk", target="local", factors=[]))
        self.assertEqual(vote["verdict"], "allow")
        self.assertEqual(len(self.sent), 1)

    async def test_previous_explicit_model_still_reviews_every_local_approval(self):
        vote = await self.vote("更新编号", "a=1", "a=2", approval_route=None)
        self.assertEqual(vote["routing"]["policy"], "always")
        self.assertEqual(vote["review"]["verdict"], "allow")

    async def test_endpoint_policy_and_message_binding(self):
        for params in [dict(approval_route="ignore"), dict(approval_model=None), dict(approval_paths=[])]:
            with self.assertRaises(ValueError):
                self.create("order", **params)
        rid, _ = self.create("order")
        self.assertEqual(self.engine.store.auto(rid)["approval_route"], "risk")
        with self.assertRaises(Conflict):
            self.create("order", approval_route=None)
