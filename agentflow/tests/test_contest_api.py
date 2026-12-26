import unittest
from pathlib import Path

import test_coding as coding
import test_isolated_flow as isolated
from test_isolated_flow import say


class Contest(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = isolated.IsolatedTests.asyncSetUp
    post, get, vote = coding.CodingTests.post, coding.CodingTests.get, coding.CodingTests.vote

    async def entry(self, tag, value, *, goal=None, approve=True):
        self.model.side_effect = [say("EDIT example"), coding.edits(coding.create("calc.py", value)),
                                  say("finished"), say("Verified\nPASS")]
        initial = await self.post("sessions/" + tag + "/messages",
                                  self.body | {"text": goal or self.body["text"]})
        result = await self.vote(await self.vote(initial, True), approve)
        self.assertEqual(result["state"], "completed", result.get("failure"))
        return result["id"]

    async def test_actual_edits_are_ranked_and_verified_again(self):
        large = await self.entry("large", "value = 1\nextra = 0\n")
        small = await self.entry("small", "value = 2\n")
        same = await self.entry("same", "value = 2\n")
        denied = await self.entry("denied", "value = 3\n", approve=False)
        runs = [large, small, same, denied]
        self.assertTrue(all(r["comparable"] for r in (await self.get("quality/history"))["runs"]))
        result = await self.post("quality/contest", {"runs": runs})
        self.assertEqual((result["selected"], result["duplicates"], result["distinct"]), (small, 1, 3), result)
        rows = {item["id"]: item for item in result["ranked"]}
        self.assertEqual(rows[same]["duplicate_of"], small)
        self.assertFalse(rows[denied]["eligible"])
        self.assertEqual(result["decision"]["reason"], "verified")
        self.assertEqual(rows[same]["semantic_of"], small)
        self.assertGreater(result["totals"]["calls"], 0)
        self.assertEqual(rows[large]["changed_lines"], 2)
        self.assertEqual(sum(r["usage"]["model_calls"] for r in rows.values()), result["totals"]["calls"])
        for item in rows.values():
            self.assertIn("cost_micros", item["usage"])
            self.assertIn("token_coverage", item["usage"])
        self.assertFalse((self.root / "calc.py").exists())
        work = Path((await self.get("runs/" + small))["isolation"]["workspace"])
        (work / "calc.py").write_text("tampered")
        self.assertEqual((await self.api.post("quality/contest", json={"runs": runs})).status_code, 409)

    async def test_same_syntax_is_not_a_grant_and_budget_limits_new_attempts(self):
        a = await self.entry("one", "value = 1\n", approve=False)
        b = await self.entry("two", "value = (1)\n", approve=False)
        data = {"runs": [a, b], "budget": {"max_calls": 1}}
        result = await self.post("quality/contest", data)
        self.assertEqual(result["distinct"], 2)
        self.assertEqual(result["ranked"][1]["semantic_of"], result["ranked"][0]["id"])
        self.assertIsNone(result["selected"])
        self.assertEqual(result["decision"]["reason"], "call_budget")
        data["budget"] = {"max_tokens": -1}
        self.assertEqual((await self.api.post("quality/contest", json=data)).status_code, 400)

    async def test_mismatched_goal_baseline_and_duplicate_ids(self):
        a = await self.entry("first", "a = 1\n")
        b = await self.entry("second", "b = 2\n", goal="other")
        (self.root / "other.py").write_text("extra")
        c = await self.entry("third", "c = 3\n")
        for pair, code in (([a, a], 400), ([a, b], 409), ([a, c], 409)):
            resp = await self.api.post("quality/contest", json={"runs": pair})
            self.assertEqual(resp.status_code, code, resp.text)
