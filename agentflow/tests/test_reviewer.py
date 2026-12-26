"""Real daemon, private Rust jobs, approval and version boundaries. Only generations are scripted."""
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, patch

from miao import reviewer
from miao.isolation import git
import test_coding as base
from test_isolated_flow import say


class ReviewTests(unittest.IsolatedAsyncioTestCase):
    post, get = base.CodingTests.post, base.CodingTests.get
    vote, events = base.CodingTests.vote, base.CodingTests.events

    async def asyncSetUp(self):
        # Keep the approval state tests deterministic without installed language servers.
        self.enterContext(patch("miao.lsp._commands", return_value={}))
        await base.CodingTests.asyncSetUp(self)
        git(self.root, "init", "-q", "--template=")
        (self.root / "calc.py").write_bytes(b"def inc(n): return n\n")
        (self.root / "test_calc.py").write_bytes(
            b"import unittest\nfrom calc import inc\nclass Case(unittest.TestCase):\n"
            b"    def test_increment(self): self.assertTrue(inc(1) > 1)\n")
        (self.root / "test_other.py").write_bytes(
            b"import unittest\nclass Other(unittest.TestCase):\n    def test_other(self): pass\n")
        self.url = "sessions/repair/messages"
        self.body = {"mode": "isolated", "message_id": "a", "text": "Increment n"}
        self.read = base.reply(("read_file", {"path": "calc.py"}))
        self.edit = base.edits({"path": "calc.py", "expected_sha256": "read", "old": "return n", "new": "return n+2"})
        self.fix = base.edits({"path": "calc.py", "expected_sha256": "read", "old": "n+2", "new": "n+1"})
        self.critique = say("FINDING calc.py:1 Adds two instead of one\nCHANGES_REQUESTED")

    async def propose(self, *review):
        self.model.side_effect = [say("EDIT Implement"), self.read, self.edit, say("done"), *review]
        return await self.post(self.url, self.body)

    async def until_full(self, run):
        targeted = await self.vote(run, True)
        self.assertEqual(targeted["pending"]["body"]["binding"]["targets"], ["test_calc.py"])
        full = await self.vote(targeted, True)
        self.assertNotIn("targets", full["pending"]["body"]["binding"])
        return full

    def dual(self):
        self.body.update(review_model="fixture", audit_model="second", max_reworks=0)
        self.api._transport.app.state.engine.gateway.catalog = AsyncMock(return_value={"fixture": {}, "second": {}})

    async def test_independent_reviews_disagree(self):
        self.dual()
        run = await self.propose(say("Primary secret\nPASS"), (self.critique[0], "second", None))
        done = await self.vote(await self.until_full(run), True)
        primary, audit = self.model.await_args_list[-2:]
        self.assertEqual([primary.args[1], audit.args[1]], ["model:fixture", "model:second"])
        self.assertEqual(primary.args[2][1], audit.args[2][1])
        self.assertNotIn("Primary secret", str(audit.args[2]))
        self.assertEqual(audit.kwargs["tools"], [])
        result = done["review"]
        self.assertEqual(result["verdict"], "changes_requested")
        self.assertTrue(result["disagreement"])
        self.assertEqual(len({v["packet_hash"] for v in result["votes"]}), 1)
        self.assertEqual(len({v["request_id"] for v in result["votes"]}), 2)
        self.assertEqual((await self.api.post("runs/" + done["id"] + "/publish")).status_code, 409)
        self.assertEqual((await self.post(self.url, self.body))["id"], done["id"])
        self.assertEqual((await self.api.post(self.url, json=self.body | {"audit_model": "other"})).status_code, 409)
        self.assertEqual((await self.api.post(self.url, json=self.body | {"audit_model": "fixture"})).status_code, 400)
        self.assertEqual(self.model.await_count, 6)

    async def test_audit_cannot_waive_first_rejection(self):
        self.dual()
        run = await self.propose(self.critique, (say("OK\nPASS")[0], "second", None))
        done = await self.vote(await self.until_full(run), True)
        self.assertEqual(done["review"]["verdict"], "changes_requested")
        self.assertEqual(done["review"]["findings"][0]["path"], "calc.py")

    async def test_dual_retry_has_one_packet_and_one_round(self):
        self.dual()
        run = await self.propose(say("First pass\nPASS"), (say("Unclear")[0], "second", None),
                                 (say("PASS")[0], "second", None))
        done = await self.vote(await self.until_full(run), True)
        self.assertEqual(done["review"]["verdict"], "pass")
        self.assertFalse(done["review"]["disagreement"])
        self.assertEqual(len(done["reviews"]), 1)
        self.assertEqual(len(await self.events(done, "review_context")), 1)
        self.assertEqual(len(await self.events(done, "test_result")), 2)
        self.assertEqual(len({call.args[2][1]["content"] for call in self.model.await_args_list[-3:]}), 1)

    async def test_changed_evidence_blocks_audit(self):
        self.dual()
        run = await self.propose()
        full = await self.until_full(run)

        async def generate(*args, **kwargs):
            if args[1] == "model:fixture":
                with self.store.db:
                    self.store.event(run["id"], "test_result", {"scope": "full", "state": "failed"})
                return say("PASS")
            self.assertNotEqual(args[1], "model:second")
            return say("done")

        self.model.side_effect = generate
        done = await self.vote(full, True)
        self.assertEqual(done["state"], "blocked")
        self.assertIsNone(done["review"])
        self.assertEqual(await self.events(done, "limit"), ["review evidence changed between votes"])

    async def test_unknown_reviewer_before_work(self):
        self.dual()
        missing = {k: v for k, v in self.body.items() if k != "review_model"}
        self.assertEqual((await self.api.post(self.url, json=missing)).status_code, 400)
        run = await self.post(self.url, self.body | {"audit_model": "unknown"})
        self.assertEqual(run["state"], "blocked")
        self.model.assert_not_awaited()

    async def test_finding_new_read_approval_full_and_handoff(self):
        run = await self.propose(self.critique, self.read, self.fix, say("fixed"), say("OK\nPASS"), say("next"))
        repair = await self.vote(await self.until_full(run), True)
        self.assertEqual(repair["review"]["findings"][0]["line"], 1)
        self.assertEqual(repair["plan"][-2]["id"], "repair-1")
        self.assertEqual(self.model.await_args_list[4].kwargs["tools"], [])
        self.assertNotEqual(run["pending"]["fingerprint"], repair["pending"]["fingerprint"])
        self.assertIn("Adds two", self.model.await_args_list[5].args[2][1]["content"])
        done = await self.vote(await self.until_full(repair), True)
        self.assertEqual([r["verdict"] for r in done["reviews"]], ["changes_requested", "pass"])
        self.assertEqual([r["scope"] for r in await self.events(done, "test_result")], ["targeted", "full"] * 2)
        msg = {"text": "check", "depends_on": done["id"], "message_id": "b"}
        url = "sessions/follow/messages"
        self.assertEqual((await self.api.post(url, json=msg)).status_code, 409)
        pub = await self.post("runs/" + done["id"] + "/publish")
        await self.vote(pub, True)
        follow = await self.post(url, msg)
        self.assertEqual(follow["depends_on"], done["id"])
        self.assertNotIn("尚未回写", follow["handoff"]["summary"])
        self.assertIn("已回写", follow["handoff"]["summary"])
        self.assertIn("fixed", self.model.await_args.args[2][1]["content"])
        self.assertEqual((await self.post(url, msg))["id"], follow["id"])
        self.assertEqual((await self.api.post(url, json=msg | {"depends_on": None})).status_code, 409)
        undo = await self.post("changes/" + pub["pending"]["id"] + "/rollback")
        await self.vote(undo, True)
        self.assertEqual((await self.api.post(url, json=msg | {"message_id": "c"})).status_code, 409)

    async def test_declined_regression_blocks_publication(self):
        run = await self.propose(say("Tests passed\nPASS"))
        done = await self.vote(await self.until_full(run), False)
        self.assertEqual(done["plan"][0]["error"], "full_test_required")
        self.assertEqual(done["review"]["verdict"], "changes_requested")
        self.assertEqual((await self.api.post("runs/" + done["id"] + "/publish")).status_code, 409)

    async def test_limit_and_idempotency(self):
        self.body["max_reworks"] = 0
        run = await self.propose(self.critique)
        done = await self.vote(await self.until_full(run), True)
        self.assertEqual(done["state"], "completed")
        self.assertEqual(done["review"]["verdict"], "changes_requested")
        self.assertEqual((await self.api.post(self.url, json=self.body | {"max_reworks": 1})).status_code, 409)
        for invalid in (True, "1", 3, -1):
            self.assertEqual((await self.api.post(self.url, json=self.body | {"max_reworks": invalid})).status_code, 400)

    async def test_missing_verdict_repeats_only_review_once(self):
        run = await self.propose(say("No final label"), say("Checked\nPASS"))
        done = await self.vote(await self.until_full(run), True)
        self.assertEqual(done["review"]["verdict"], "pass")
        self.assertEqual(len(await self.events(done, "review_format_error")), 1)
        self.assertEqual(len(await self.events(done, "isolated_change")), 1)
        self.assertEqual(len(await self.events(done, "test_result")), 2)
        self.assertEqual(len(done["reviews"]), 1)

    async def test_missing_verdict_never_implies_approval(self):
        run = await self.propose(say("Looks good"), say("Still no label"))
        done = await self.vote(await self.until_full(run), True)
        self.assertEqual(done["review"]["verdict"], "changes_requested")
        self.assertEqual(len(await self.events(done, "review_format_error")), 1)

    async def test_repeated_criticism_stops_at_budget(self):
        run = await self.propose(self.critique, self.read, self.fix, say("fixed"), self.critique)
        repair = await self.vote(await self.until_full(run), True)
        done = await self.vote(await self.until_full(repair), True)
        self.assertEqual((done["state"], done["review"]["round"]), ("completed", 2))
        self.assertEqual(done["review"]["verdict"], "changes_requested")
        self.assertIsNone(done["pending"])

    async def test_recovery_uses_private_receipt_without_replaying(self):
        run = await self.propose()
        api = "runs/" + run["id"] + "/recovery"
        self.assertEqual((await self.api.get(api)).status_code, 409)
        waiting = await self.vote(run, True)
        with self.store.db:
            self.store.unknown(run["id"], run["pending"]["id"], "lost")
        result = await self.get(api)
        self.assertEqual((result["state"], result["applied"]), ("after", True))
        self.assertEqual((self.root / "calc.py").read_text(), "def inc(n): return n\n")
        work = Path(waiting["isolation"]["workspace"])
        (work / "calc.py").write_bytes(b"x = 9\n")
        self.assertEqual((await self.get(api))["state"], "diverged")
        self.assertEqual(self.store.run(run["id"])["state"], "unknown")
        self.assertEqual(len(await self.events(run, "dispatched")), 2)

    async def test_bad_location_is_tool_error(self):
        self.model.side_effect = [say("ANALYZE inspect"), base.reply(
            ("lsp_inspect", {"path": "calc.py", "line": 99, "column": 1})), say("No location"), say("PASS")]
        done = await self.post(self.url, self.body)
        self.assertEqual(done["state"], "completed")
        self.assertEqual((await self.events(done, "tool_result"))[0]["status"], "failed")


class EvidenceTests(unittest.TestCase):
    def test_caller_branches_distinguish_condition_from_return(self):
        source = "def allowed(x):\n    if invalid(x):\n        x.error = True\n    return approved(x)"
        row, = reviewer.caller_conditions([{"path": "api.py", "snippet": source},
                                          {"path": "cut.py", "snippet": "def incomplete():"}])
        self.assertEqual((row["if"], row["true_branch"]), ("invalid(x)", "x.error = True"))
        self.assertEqual(row["false_branch"], "skip conditional body")
        self.assertEqual(row["on_fallthrough"], "return approved(x)")

    def test_conflicting_finding_wins_over_pass(self):
        evidence = {"new_errors": [], "line_counts": {"a.py": 4}, "checked": [], "unverified": []}
        for prefix in ("finding ", "FINDING\t", "- **Finding** "):
            result = reviewer.verdict(prefix + "a.py:2 incorrect\nPASS", evidence, [], 1)
            self.assertEqual(result["verdict"], "changes_requested")
            self.assertEqual(result["findings"][0]["line"], 2)

    def test_new_diagnostics_are_a_multiset_not_a_line_number_check(self):
        error = {"source": "pyright", "path": "a.py", "line": 1, "severity": "error",
                 "message": "bad type", "code": "invalid"}
        current = [error | {"line": 3}, error | {"line": 4}, error | {"path": "unavailable.py"}]
        self.assertEqual(reviewer.new_errors([error], current, {"a.py"}), [current[1]])

    def test_unverified_finding_locations_never_create_repairs(self):
        evidence = {"new_errors": [], "line_counts": {"src/a.py": 4}, "checked": [], "unverified": []}
        outcome = reviewer.verdict("FINDING other.py:1 invented\nFINDING src/a.py:10 invented\nCHANGES_REQUESTED",
                                   evidence, [], 1)
        self.assertEqual(outcome["findings"], [])
        self.assertEqual(outcome["verdict"], "changes_requested")

    def test_model_cannot_waive_new_error(self):
        evidence = {"new_errors": [{"path": "src/a.py", "line": 1, "message": "wrong return type"}],
                    "line_counts": {"src/a.py": 4}, "checked": ["src/a.py"], "unverified": []}
        self.assertEqual(reviewer.verdict("OK\nPASS", evidence, [], 1)["verdict"], "changes_requested")
