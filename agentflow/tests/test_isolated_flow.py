"""Script only the model. Exercise the real Git, daemon, Rust and approval boundaries."""
import asyncio
from pathlib import Path
import unittest

import test_coding as base
from miao.isolation import git


def say(text):
    return {"role": "assistant", "content": text}, "fixture", None


class MissingGitTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = base.CodingTests.asyncSetUp

    async def test_missing_git_never_falls_back_to_source(self):
        self.model.side_effect = [say("Implement example"), base.edits(base.create("calc.py", "value = 2\n"))]
        result = await base.CodingTests.post(self, "sessions/example/messages", {
            "mode": "isolated", "message_id": "first", "text": "Implement example"})
        self.assertEqual(result["state"], "blocked")
        self.assertIn("Git", result["failure"]["reason"])
        self.assertFalse((self.root / "calc.py").exists())
        self.model.assert_not_called()


class IsolatedTests(unittest.IsolatedAsyncioTestCase):
    post, get = base.CodingTests.post, base.CodingTests.get
    vote, events = base.CodingTests.vote, base.CodingTests.events

    async def asyncSetUp(self):
        await base.CodingTests.asyncSetUp(self)
        git(self.root, "init", "-q", "--template=")
        (self.root / "test_sample.py").write_bytes(
            b"import unittest\nclass Case(unittest.TestCase):\n    def test_ok(self): self.assertTrue(True)\n")
        self.body = {"mode": "isolated", "message_id": "first", "text": "Implement example"}
        self.url = "sessions/example/messages"

    async def run_edit(self, *rest):
        self.model.side_effect = [say("Implement example"), base.edits(base.create("calc.py", "value = 2\n")),
                                  *rest, say("finished"), say("Verified\nPASS")]
        return await self.post(self.url, self.body)

    async def test_profile_identity_and_read_only_plan(self):
        self.model.side_effect = [base.edits(base.create("bad", "x"))]
        run = await self.post(self.url, self.body)
        self.assertEqual(run["state"], "blocked")
        self.assertFalse(await self.events(run, "dispatched"))
        self.assertEqual(self.model.await_args.kwargs["tools"], [])
        duplicate = await self.post(self.url, self.body)
        self.assertEqual(run["id"], duplicate["id"])
        retry = await self.api.post(self.url, json=self.body | {"test_profile": "pytest"})
        self.assertEqual(retry.status_code, 409)
        unknown = await self.api.post("tests", json={"profile": "arbitrary"})
        self.assertEqual(unknown.status_code, 409)

    async def test_declined_test_cannot_be_overruled_by_model(self):
        run = await self.run_edit()
        test = await self.vote(run, True)
        done = await self.vote(test, False)
        self.assertEqual(done["review"]["verdict"], "changes_requested")
        self.assertEqual(done["plan"][0]["state"], "failed")
        self.assertFalse(await self.events(done, "test_started"))
        self.assertEqual((await self.api.post("runs/" + run["id"] + "/publish")).status_code, 409)
        self.assertEqual(await self.get("changes"), [])

    async def test_second_step_cannot_reuse_first_test_after_rejection(self):
        self.model.side_effect = [say("EDIT First\nEDIT Second"), base.edits(base.create("a.py", "x = 1\n")),
                                  say("First done"), base.edits(base.create("b.py", "y = 2\n")),
                                  say("Second done"), say("Verified\nPASS")]
        run = await self.post(self.url, self.body)
        second = await self.vote(await self.vote(run, True), True)
        history = self.model.await_args.args[2]
        self.assertEqual([m["role"] for m in history], ["system", "user"])
        self.assertIn("Second", history[1]["content"])
        result = await self.vote(second, False)
        self.assertIn("job_id", result["plan"][0])
        self.assertNotIn("job_id", result["plan"][1])
        self.assertEqual(result["plan"][1]["error"], "edit_rejected")
        self.assertEqual(result["review"]["verdict"], "changes_requested")
        self.assertEqual((await self.api.post("runs/" + run["id"] + "/publish")).status_code, 409)

    async def test_missing_worktree_cancels_pending_grant(self):
        run = await self.run_edit()
        work = Path(run["isolation"]["workspace"])
        work.rename(work.with_name("missing"))
        done = await self.vote(run, True)
        self.assertEqual(done["state"], "blocked")
        self.assertIsNone(done["pending"])
        self.assertFalse((self.root / "calc.py").exists())

    async def test_next_step_must_read_again(self):
        edit = {"path": "test_sample.py", "old": "True", "new": "False", "expected_sha256": "read"}
        self.model.side_effect = [say("ANALYZE Inspect\nEDIT Fix sample"), base.reply(("read_file", {"path": edit["path"]})),
                                  say("First done"), base.edits(edit), say("Second done"), say("PASS")]
        run = await self.post(self.url, self.body)
        self.assertEqual(run["review"]["verdict"], "changes_requested")
        self.assertEqual([e["name"] for e in await self.events(run, "dispatched")], ["read_file"])
        self.assertNotIn("edit_files", [t["name"] for t in self.model.await_args_list[1].kwargs["tools"]])
        self.assertEqual((await self.events(run, "edit_rejected"))[0]["reason"], "read_file_required")

    async def test_missing_step_edit_and_contradictory_review(self):
        self.model.side_effect = [say("EDIT Fix invoice"), say("Done"), say("Verified\nPASS")]
        run = await self.post(self.url, self.body)
        self.assertEqual(run["plan"][0]["error"], "missing_edit")
        self.assertEqual(run["review"]["verdict"], "changes_requested")
        self.model.side_effect = [say("ANALYZE Inspect"), say("Looked"), say("PASS\nCHANGES_REQUESTED")]
        done = await self.post(self.url, self.body | {"message_id": "again"})
        self.assertEqual(done["review"]["verdict"], "changes_requested")

    async def test_private_version_rechecked_after_publication_requested(self):
        run = await self.run_edit()
        done = await self.vote(await self.vote(run, True), True)
        path = "runs/" + run["id"]
        self.assertEqual(done["review"]["verdict"], "pass")
        self.assertEqual(self.model.await_args.kwargs["tools"], [])
        self.assertIn("+value = 2", self.model.await_args.args[2][1]["content"])
        publication = await self.post(path + "/publish")
        work = Path(run["isolation"]["workspace"])
        (work / "calc.py").write_bytes(b"modified after review")
        failed = await self.vote(publication, True)
        self.assertIn("publication_conflict", failed["answer"])
        self.assertFalse((self.root / "calc.py").exists())
        self.assertEqual((await self.api.post(path + "/publish")).status_code, 409)
        self.assertEqual((await self.get(path + "/isolation"))["files"][0]["reason"], "version_changed")
        await self.post(path + "/discard")
        self.assertFalse(work.exists())
        self.assertEqual((await self.api.get("project/index?run_id=" + run["id"])).status_code, 409)

    async def test_pause_mid_generation_resumes_next_step_without_replaying(self):
        started, release = asyncio.Event(), asyncio.Event()
        messages = iter([say("Inspect implementation\nInspect tests"), say("First done"),
                         say("Second done"), say("Both inspected\nPASS")])

        async def generate(*args, **kwargs):
            item = next(messages)
            if item[0]["content"] == "First done":
                started.set()
                await release.wait()
            return item

        self.model.side_effect = generate
        run = await self.post(self.url + "?async=1", self.body)
        path = "runs/" + run["id"]
        async with asyncio.timeout(12):
            await started.wait()
            self.assertTrue((await self.post(path + "/pause"))["pause_requested"])
            release.set()
            await self.get_stream(path)
        paused = await self.get(path)
        self.assertEqual(paused["state"], "paused")
        self.assertEqual([s["state"] for s in paused["plan"]], ["completed", "active", "pending"])
        projected, _ = self.store.project_candidate(self.store.run(run["id"]), 512)
        self.assertIn("Inspect tests", projected[-1]["content"])
        self.assertEqual((await self.api.post(self.url, json=self.body | {"message_id": "next"})).status_code, 409)
        done = await self.post(path + "/resume")
        self.assertEqual(done["state"], "completed")
        self.assertEqual(self.model.await_count, 4)
        self.assertEqual([c.kwargs["tools"] == [] for c in self.model.await_args_list], [True, False, False, True])
        self.assertTrue(all(item["state"] == "completed" for item in done["plan"]))
        self.assertEqual(len(await self.events(done, "isolation")), 1)

    async def get_stream(self, path):
        (await self.api.get(path + "/stream")).raise_for_status()

    async def test_concurrent_isolations_do_not_share_indexes_or_write_grants(self):
        async def generate(_, selector, messages, **opts):
            if not opts["tools"]:
                return say("Make change")
            goal = messages[1]["content"].splitlines()[0]
            return base.edits(base.create("calc.py", f"def {goal}(): pass\n"))

        self.model.side_effect = generate
        a, b = await asyncio.gather(*(self.post(f"sessions/{name}/messages", self.body | {"text": name})
                                      for name in ("one", "two")))
        self.assertEqual([a["state"], b["state"]], ["waiting", "waiting"], (a, b))
        self.assertNotEqual(a["isolation"]["workspace"], b["isolation"]["workspace"])
        await asyncio.gather(self.vote(a, True), self.vote(b, True))
        for run, name in ((a, "one"), (b, "two")):
            hits = await self.get("project/symbols?path=calc.py&run_id=" + run["id"])
            self.assertEqual([d["name"] for d in hits["definitions"]], [name])
            await self.post("runs/" + run["id"] + "/cancel")
        self.assertFalse((self.root / "calc.py").exists())
        self.assertEqual((await self.get("project/symbols?path=calc.py"))["definitions"], [])
