"""Validate owner receipt and tool-free proposal endpoints entirely in process."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock

import httpx

from miao.server import build_app


class DeliveryEndpoints(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = home / "repo"
        target = self.root / "build/port"
        target.mkdir(parents=True)
        self.source = self.root / "scanner.go"
        self.source.write_bytes(b"package scanner\n")
        self.output = target / "scanner.py"
        self.output.write_bytes(b"def scan(s): return s\n")
        app = build_app(self.root, home / "db", home / "runner", "http://127.0.0.1", "strata", "g"*32, "a"*32)
        await self.enterAsyncContext(app.router.lifespan_context(app))
        engine = app.state.engine
        await engine.gateway.http.aclose()
        engine.gateway.http = httpx.AsyncClient(base_url="http://gateway", transport=httpx.MockTransport(self.gateway))
        self.proposals = []
        self.preflight = []
        self.context_status = 200
        self.window_tokens = 32768
        self.catalog = {"qwen4": {"tools": True}}
        self.model = "qwen4"
        self.reply_model = None
        self.calls = []
        self.runner = engine.runner.execute = AsyncMock(side_effect=AssertionError("unexpected tool execution"))
        self.api = await self.enterAsyncContext(httpx.AsyncClient(base_url="http://test/v1/",
            headers={"Authorization": "Bearer " + "a"*32}, transport=httpx.ASGITransport(app=app)))
        self.snapshot = (await self.api.get("project/study")).json()["snapshot"]
        self.task = {"id": "scanner", "path": "scanner.py", "status": "passed", "model": "qwen4", "depends_on": [],
                     "attempts": 2, "checks": 7, "diagnostic": "", "sha256": sha256(self.output.read_bytes()).hexdigest()}
        self.delivery = {"state": "merged", "revision": 1, "target": "build/port", "commit": "a"*40, "total": 1,
                         "passed": 1, "attempts": 2, "repairs": 1, "checks": 7, "differences": 0, "tasks": [self.task],
                         "history": [{"lane": "read", "model": "qwen4", "ok": ok, "cost_micros": 0}
                                     for ok in (False, True)]}

    def gateway(self, request):
        if request.url.path == "/v1/models":
            return httpx.Response(200, json=self.catalog)
        if request.url.path == "/v1/context":
            self.preflight.append(json.loads(request.content))
            return httpx.Response(self.context_status, json={"model": self.model, "input_tokens": 12,
                "window_tokens": self.window_tokens, "max_output_tokens": 2048, "count_method": "strata"})
        self.assertEqual(request.url.path, "/v1/inference")
        payload = json.loads(request.content)
        self.assertEqual(payload, self.preflight[-1])
        self.proposals.append(payload)
        events = [("started", {"model": self.reply_model or self.model}),
                  ("completed", {"role": "assistant", "content": "artifact", "tool_calls": self.calls})]
        lines = []
        for seq, (kind, data) in enumerate(events, 1):
            envelope = {"seq": seq, "request_id": payload["request_id"], "data": data}
            lines.append(f"event: {kind}\ndata: {json.dumps(envelope)}\n\n")
        return httpx.Response(200, text="".join(lines))

    async def submit(self, **changes):
        return await self.api.post("project/delivery",
                                   json={"snapshot": self.snapshot, "delivery": self.delivery | changes})

    async def test_stale_revision_wrong_snapshot_and_owner_are_rejected(self):
        invalid = {"Authorization": "Bearer wrong"}
        for path in ("delivery", "propose"):
            self.assertEqual((await self.api.post(f"project/{path}", headers=invalid, json={})).status_code, 401)
        self.assertEqual((await self.api.get("project/learning", headers=invalid)).status_code, 401)
        self.assertEqual((await self.submit(revision=2)).status_code, 409)
        self.assertEqual((await self.submit()).status_code, 200)
        self.assertEqual((await self.submit()).status_code, 409)
        learned = (await self.api.get("project/learning")).json()
        self.assertEqual(learned["history"], self.delivery["history"])
        self.assertEqual(learned["facts"][0]["sha256"], self.task["sha256"])
        self.source.write_bytes(b"package changed\n")
        self.assertEqual((await self.submit(revision=2)).status_code, 409)
        self.assertEqual((await self.api.get("project/learning")).json()["facts"], [])
        self.assertFalse(self.proposals)

    async def test_inconsistent_totals_and_unverified_merges_do_not_mutate_state(self):
        for changes in ({"total": 2}, {"passed": True}, {"attempts": 3}, {"repairs": 0}, {"checks": 99},
                        {"differences": 1}, {"commit": "not a commit"}, {"target": "../outside"},
                        {"tasks": [self.task | {"depends_on": ["unknown"]}]},
                        {"tasks": [self.task | {"sha256": "fake"}]},
                        {"tasks": [self.task | {"checks": 0}], "checks": 0},
                        {"tasks": [self.task | {"status": "failed"}], "passed": 0},
                        {"history": [self.delivery["history"][0] | {"ok": 1}]}):
            with self.subTest(changes=changes):
                self.assertEqual((await self.submit(**changes)).status_code, 400)
        self.assertIsNone((await self.api.get("project/study")).json()["delivery"])
        self.assertEqual((await self.api.get("project/learning")).json(), {"facts": [], "history": []})
        self.assertEqual((await self.submit()).status_code, 200)

    async def test_merged_file_mismatch_rolls_back_both_delivery_and_learning(self):
        self.assertEqual((await self.submit(tasks=[self.task | {"sha256": "0"*64}])).status_code, 409)
        self.assertIsNone((await self.api.get("project/study")).json()["delivery"])
        self.assertEqual((await self.api.get("project/learning")).json(), {"facts": [], "history": []})
        self.assertEqual((await self.submit()).status_code, 200)
        self.output.unlink()
        self.assertEqual((await self.submit(revision=2)).status_code, 409)
        self.assertEqual((await self.api.get("project/study")).json()["delivery"]["revision"], 1)
        self.assertEqual((await self.api.get("project/learning")).json(), {"facts": [], "history": self.delivery["history"]})

    async def test_history_bounds_allow_one_planning_observation_and_require_failed_repairs(self):
        bad, good = self.delivery["history"]
        self.assertEqual((await self.submit(history=[bad] * 4)).status_code, 400)
        self.assertEqual((await self.submit(history=[good] * 3)).status_code, 400)
        self.assertEqual((await self.submit(history=[good])).status_code, 409)
        self.assertIsNone((await self.api.get("project/study")).json()["delivery"])
        history = [good | {"lane": "design", "model": "gpt-6.2-sol"}, bad, good]
        self.assertEqual((await self.submit(history=history)).status_code, 200)
        self.assertEqual((await self.api.get("project/learning")).json()["history"], history)

    async def test_proposal_tools_disabled_on_wire_and_unexpected_calls_rejected(self):
        await self.api.post("memory", json={"key": "scanner", "text": "PRIVATE_NOTE"})
        body = {"task": {"lane": "review"}, "prompt": "scanner"}
        normal = await self.api.post("project/propose", json=body)
        self.assertEqual(normal.status_code, 200, normal.text)
        self.assertEqual(normal.json()["text"], "artifact")
        self.calls = [{"id": "tool", "name": "read_file", "arguments": {"path": "scanner.go"}}]
        self.assertEqual((await self.api.post("project/propose", json=body)).status_code, 409)
        self.calls = []
        self.reply_model = "unexpected"
        self.assertEqual((await self.api.post("project/propose", json=body)).status_code, 409)
        self.assertEqual(len(self.proposals), 3)
        self.assertEqual(self.preflight, self.proposals)
        self.assertEqual(len({p["request_id"] for p in self.proposals}), 3)
        for payload in self.proposals:
            self.assertEqual(payload["tools"], [])
            self.assertEqual(payload["role_or_model"], "model:qwen4")
            self.assertEqual([m["role"] for m in payload["messages"]], ["system", "user"])
            self.assertEqual(payload["messages"][-1]["content"], "scanner")
            self.assertNotIn("PRIVATE_NOTE", json.dumps(payload))
        self.runner.assert_not_awaited()

    async def test_context_rejection_cannot_be_followed_by_inference(self):
        self.context_status = 422
        body = {"task": {"lane": "read"}, "prompt": "scanner"}
        response = await self.api.post("project/propose", json=body)
        self.assertEqual(response.status_code, 502)
        self.context_status = 200
        self.model = "wrong"
        self.assertEqual((await self.api.post("project/propose", json=body)).status_code, 409)
        self.model, self.window_tokens = "qwen4", 2059
        self.assertEqual((await self.api.post("project/propose", json=body)).status_code, 409)
        self.assertEqual(len(self.preflight), 3)
        self.assertFalse(self.proposals)
        self.runner.assert_not_awaited()

    async def test_verified_delivery_affects_next_synthetic_selection(self):
        sol, terra = "gpt-6.2-sol", "gpt-6.1-terra"
        self.catalog = {m: {"via_proxy": True, "price": {"input_micros_per_million": 1000000,
                      "output_micros_per_million": 1000000}} for m in (sol, terra)}
        self.model = sol
        body = {"task": {"lane": "design", "complexity": 0.85}, "synthetic": True,
                "prompt": "synthetic fixture", "remaining": 10000}
        first = await self.api.post("project/propose", json=body)
        self.assertEqual(first.json()["model"], sol)
        history = [{"lane": "design", "model": m, "ok": m == terra, "cost_micros": 2000} for m in (sol, terra)]
        response = await self.submit(tasks=[self.task | {"model": terra}], history=history)
        self.assertEqual(response.status_code, 200)
        self.model = terra
        next_pick = await self.api.post("project/propose", json=body)
        self.assertEqual(next_pick.json()["model"], terra)
        self.assertEqual([r["role_or_model"] for r in self.proposals], ["model:"+sol, "model:"+terra])
        self.assertEqual(self.proposals, self.preflight)

    async def test_proposal_cannot_bypass_scope_price_or_proxy(self):
        self.catalog = {"gpt-6.2-sol": {"via_proxy": True, "price": {
            "input_micros_per_million": 1000000, "output_micros_per_million": 1000000}}}
        body = {"task": {"lane": "design"}, "prompt": "summary", "remaining": 100000}
        for changes, status in (({}, 409), ({"synthetic": "true"}, 400), ({"synthetic": True, "remaining": 1}, 409)):
            self.assertEqual((await self.api.post("project/propose", json=body | changes)).status_code, status)
        self.catalog["gpt-6.2-sol"]["via_proxy"] = False
        self.assertEqual((await self.api.post("project/propose", json=body | {"synthetic": True})).status_code, 409)
        self.assertFalse(self.proposals)
        self.runner.assert_not_awaited()
