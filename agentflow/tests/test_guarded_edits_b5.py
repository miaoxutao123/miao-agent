"""Real read receipts + candidate selection + approval in ordinary code mode."""
from unittest import IsolatedAsyncioTestCase
import test_coding as coding


class GuardedEdits(IsolatedAsyncioTestCase):
    asyncSetUp = coding.CodingTests.asyncSetUp
    post, get, vote = coding.CodingTests.post, coding.CodingTests.get, coding.CodingTests.vote
    events = coding.CodingTests.events

    async def proposal(self, alternative="x + 1"):
        (self.root/"a.py").write_text("def inc(x):\n    return x - 1\n",encoding="utf8")
        (self.root/"b.py").write_text("def twice(x):\n    return x * 2\n",encoding="utf8")
        read=coding.reply(*[("read_file", {"path":p}) for p in ("a.py","b.py")])
        edit=coding.edits(dict(path="a.py",old="x - 1",new=alternative,expected_sha256="read"),
                          dict(path="b.py",old="x * 2",new="x + 2",expected_sha256="read"))
        self.model.side_effect=[read,edit,coding.reply()]
        return await self.post("sessions/s/messages",dict(message_id="m",mode="code",
                    text="保证这两个行为\nassert inc(x) == x + 1\nassert twice(y) == 2*y"))

    async def test_proposes_only_checked_subset(self):
        run=await self.proposal()
        self.assertEqual(run["state"],"waiting",run.get("failure"))
        change,=run["pending"]["body"]["arguments"]["edits"]
        self.assertEqual(change["path"],"a.py")
        event,=await self.events(run,"candidate_guard")
        self.assertEqual(event["rollbacks"],["b.py"])
        self.assertEqual(event["passed"],2)
        self.assertIn("x - 1",(self.root/"a.py").read_text())
        check=await self.vote(run,True)
        self.assertEqual(check["pending"]["body"]["name"],"bg_start")
        self.assertIn("x + 1",(self.root/"a.py").read_text())
        self.assertIn("x * 2",(self.root/"b.py").read_text())

    async def test_stale_omitted_source_blocks_approved_subset(self):
        run=await self.proposal()
        (self.root/"b.py").write_text("def twice(x): return 0\n")
        stale=await self.vote(run,True)
        self.assertEqual(stale["state"],"blocked")
        self.assertIn("x - 1",(self.root/"a.py").read_text())

    async def test_regression_without_any_win_demands_a_fresh_proposal(self):
        run=await self.proposal("x + 3")
        row,=await self.events(run,"candidate_guard")
        self.assertEqual(row["action"],"request_revision")
        self.assertFalse(await self.events(run,"approval"))
        self.assertNotIn("edit_files",[e["name"] for e in await self.events(run,"dispatched")])
