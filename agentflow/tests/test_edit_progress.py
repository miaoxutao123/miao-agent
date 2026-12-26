"""Real approval, private edits and test receipts with a scripted model loop."""
import json
import unittest

from miao import milestones
import test_coding as base
import test_reviewer as review
from test_isolated_flow import say


class ProgressTests(unittest.IsolatedAsyncioTestCase):
    post, get = base.CodingTests.post, base.CodingTests.get
    vote, events = base.CodingTests.vote, base.CodingTests.events
    until_full, dual = review.ReviewTests.until_full, review.ReviewTests.dual

    async def asyncSetUp(self):
        await review.ReviewTests.asyncSetUp(self)
        self.engine = self.api._transport.app.state.engine
        self.change = base.edits({"path": "calc.py", "expected_sha256": "read",
                                  "old": "return n", "new": "return n+1"})

    async def test_repeated_reads_yield_to_proposal_and_review(self):
        self.engine.max_steps = 5

        async def repeat(_, selector, messages, **options):
            if options.get("priority") == "review":
                return say("Verified\nPASS")
            if not options["tools"]:
                return say("EDIT Increment the argument")
            if any(t["name"] == "read_file" for t in options["tools"]):
                return self.read
            return self.change

        self.model.side_effect = repeat
        run = await self.post(self.url, self.body)
        self.assertEqual(run["state"], "waiting")
        proposal = self.model.await_args
        self.assertEqual([t["name"] for t in proposal.kwargs["tools"]], ["edit_files"])
        self.assertIn("停止检索", proposal.args[2][0]["content"])
        self.assertIn('"calc.py":["1-1"]', proposal.args[2][1]["content"])
        self.assertEqual(len(run["pending"]["body"]["arguments"]["edits"][0]["expected_sha256"]), 64)
        done = await self.vote(await self.until_full(run), True)
        self.assertEqual(done["review"]["verdict"], "pass")
        self.assertEqual([t["scope"] for t in await self.events(done, "test_result")], ["targeted", "full"])
        self.assertEqual(len(await self.events(done, "approval")), 3)
        self.assertLessEqual(done["steps"], self.engine.max_steps + 2)
        self.assertEqual(self.model.await_args.kwargs["priority"], "review")

    async def test_saved_summary_turn_can_retry_review_format(self):
        self.engine.max_steps = 3
        self.model.side_effect = [say("EDIT Increment"), self.read, self.change,
                                  say("No issues detected."), say("Verified\nPASS")]
        pending = await self.post(self.url, self.body)
        done = await self.vote(await self.until_full(pending), True)
        self.assertEqual(done["review"]["verdict"], "pass")
        self.assertEqual(done["steps"], self.engine.max_steps + 2)
        self.assertEqual(len(await self.events(done, "review_format_error")), 1)
        self.assertEqual(len(await self.events(done, "isolated_change")), 1)
        self.assertEqual(len(await self.events(done, "test_result")), 2)

    async def test_insufficient_evidence_still_allows_abstention(self):
        self.engine.max_steps = 2
        self.model.side_effect = [say("EDIT Increment"), self.read, say("No safe edit."), say("PASS")]
        done = await self.post(self.url, self.body)
        self.assertEqual(done["plan"][0]["error"], "missing_edit")
        self.assertEqual(done["review"]["verdict"], "changes_requested")
        self.assertFalse(await self.events(done, "approval"))
        self.assertFalse(await self.events(done, "isolated_change"))

    async def test_last_turn_after_read_still_gets_both_votes(self):
        self.dual()
        self.engine.max_steps = 2
        self.model.side_effect = [say("EDIT Increment"), self.read, self.change,
                                  say("Tested\nPASS"), (say("PASS")[0], "second", None)]
        run = await self.post(self.url, self.body)
        waiting = await self.until_full(run)
        self.assertEqual(self.model.await_count, 3)
        self.assertIsNone(waiting["review"])
        done = await self.vote(waiting, True)
        self.assertEqual(done["review"]["verdict"], "pass")
        self.assertEqual(len(done["review"]["votes"]), 2)
        self.assertEqual(done["steps"], 5)
        self.assertIn("完整检查通过", done["plan"][0]["summary"])

    async def test_declined_full_check_cannot_inherit_targeted_pass(self):
        self.engine.max_steps = 2
        self.model.side_effect = [say("EDIT Increment"), self.read, self.change, say("PASS")]
        full = await self.until_full(await self.post(self.url, self.body))
        done = await self.vote(full, False)
        self.assertEqual(done["review"]["verdict"], "changes_requested")
        self.assertEqual(done["plan"][0]["state"], "failed")
        self.assertNotIn("完整检查通过", done["plan"][0]["summary"])
        self.assertEqual(len(await self.events(done, "test_result")), 1)

    async def test_budget_and_read_coverage_reset_at_milestone(self):
        self.engine.max_steps = 2
        self.model.side_effect = [say("ANALYZE Inspect\nEDIT Increment"), self.read, say("inspected"),
                                  self.read, self.change, say("Verified\nPASS")]
        run = await self.post(self.url, self.body)
        calls = self.model.await_args_list
        self.assertEqual(calls[2].kwargs["tools"], [])
        self.assertIn("read_file", [t["name"] for t in calls[3].kwargs["tools"]])
        self.assertNotIn("本项已读行号", calls[3].args[2][1]["content"])
        done = await self.vote(await self.until_full(run), True)
        self.assertEqual(done["review"]["verdict"], "pass")
        self.assertTrue(all(step["state"] == "completed" for step in done["plan"]))

    def test_visible_ranges_exclude_failures_compaction_and_previous_versions(self):
        def read(offset, **extra):
            reply = {"status": "ok", "result": {"next_offset": offset + 4}, **extra}
            call = {"id": "x", "name": "read_file", "arguments": {"path": "a", "offset": offset}}
            return [{"role": "assistant", "tool_calls": [call]},
                    {"role": "tool", "tool_call_id": "x", "content": json.dumps(reply)}]

        user = {"role": "user", "content": "check again"}
        history = [*read(4), user, *read(8), *read(8), *read(20, truncated=True), *read(30, status="failed")]
        self.assertEqual(milestones.read_ranges(history), {"a": ["9-12"]})
        history.extend([self.change[0], {"role": "tool", "tool_call_id": "call0", "content": '{"status":"ok"}'}])
        self.assertEqual(milestones.read_ranges(history), {})
