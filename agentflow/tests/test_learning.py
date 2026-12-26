"""Delivery memory is output-bound evidence only. Test with real SQLite and local files."""
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from miao.learning import Learning
from miao.store import Store, Conflict
from miao.study import Study


SOURCE, OTHER = "a"*64, "b"*64
ROW = {"lane": "read", "model": "qwen4", "ok": True, "cost_micros": 0}


class LearningTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.home / "workspace"
        self.target = self.root / "build/port"
        self.target.mkdir(parents=True)
        self.open_db()

    def open_db(self):
        self.store = Store(self.home / "state.db", self.root, "strata")
        self.addCleanup(self.store.db.close)
        self.learn = Learning(self.store, self.root)

    def task(self, name, *deps):
        path = name + ".py"
        data = ("# do not persist source\n" + name + " = 1\n").encode()
        (self.target / path).write_bytes(data)
        return {"id": name, "path": path, "status": "passed", "sha256": sha256(data).hexdigest(),
                "model": "qwen4", "depends_on": list(deps), "checks": 1, "attempts": 1,
                "diagnostic": "do not persist diagnostic"}

    def delivery(self, *tasks, revision=1):
        return {"state": "merged", "target": "build/port", "revision": revision, "commit": "f"*40,
                "tasks": list(tasks), "history": [ROW]}

    def test_cross_restart_cumulative_receipts_and_source_invalidation(self):
        first = self.delivery(self.task("lexer"))
        first["state"] = "running"
        self.learn.record(SOURCE, first)
        self.learn.record(SOURCE, first)
        self.assertEqual(self.learn.view(SOURCE)["history"], [ROW])
        second = self.delivery(self.task("lexer"), self.task("parse", "lexer"), revision=2)
        second["history"] = [ROW, ROW | {"ok": False}]
        self.learn.record(SOURCE, second)
        self.learn.record(SOURCE, first)
        self.store.db.close()
        self.open_db()
        current = self.learn.view(SOURCE)
        self.assertEqual(current["history"], second["history"])
        self.assertEqual([f["id"] for f in current["facts"]], ["lexer", "parse"])
        self.assertEqual(current["facts"][0]["sha256"], first["tasks"][0]["sha256"])
        self.assertEqual(current["facts"][0]["snapshot"], SOURCE)
        self.assertEqual(current["facts"][0]["commit"], second["commit"])
        self.assertEqual(self.learn.view(OTHER), {"facts": [], "history": second["history"]})
        with self.assertRaises(Conflict):
            Learning(self.store, self.home / "other")

    def test_only_changed_output_and_transitive_dependents_expire(self):
        delivery = self.delivery(self.task("parser", "lexer"), self.task("pages", "parser"),
                                 self.task("lexer"), self.task("other"))
        self.learn.record(SOURCE, delivery)
        self.assertEqual(len(self.learn.view(SOURCE)["facts"]), 4)
        lexer = self.target / "lexer.py"
        old = lexer.read_bytes()
        lexer.write_bytes(old.replace(b"1", b"2"))
        self.assertEqual([f["id"] for f in self.learn.view(SOURCE)["facts"]], ["other"])
        lexer.write_bytes(old)
        (self.target / "parser.py").unlink()
        self.assertEqual({f["id"] for f in self.learn.view(SOURCE)["facts"]}, {"lexer", "other"})

    async def test_manual_facts_win_and_automatic_receipts_never_enter_prompt(self):
        await self.store.memory.save({"key": "lexer", "text": "Keep human decision"})
        delivery = self.delivery(self.task("lexer"), self.task("parser"))
        self.learn.record(SOURCE, delivery)
        facts = self.learn.view(SOURCE)["facts"]
        self.assertEqual([f["id"] for f in facts], ["parser"])
        self.assertEqual((await self.store.memory.recall("lexer"))[0]["text"], "Keep human decision")
        self.assertFalse(await self.store.memory.recall("parser"))
        await self.store.memory.save({"key": facts[0]["key"], "text": "This name is reserved"})
        self.assertFalse(self.learn.view(SOURCE)["facts"])
        self.assertEqual((await self.store.memory.list())["total"], 2)

    def test_only_structured_verified_output_and_history_survive(self):
        good = self.task("parser")
        delivery = self.delivery(good, self.task("a", "b"), self.task("b", "a"), self.task("missing", "unknown"),
                                 self.task("failed") | {"status": "failed"},
                                 self.task("unverified") | {"checks": 0},
                                 self.task("wronghash") | {"sha256": "0"*64},
                                 self.task("blind") | {"model": "do not persist"})
        delivery["commit"] = "do not persist"
        delivery["state"] = "running"
        delivery["history"] = [
            ROW | {"diagnostic": "do not persist"}, ROW | {"cost_micros": -1},
            ROW | {"ok": 1}, ROW | {"lane": "do not persist"}, ROW | {"model": "unknown"}]
        self.learn.record(SOURCE, delivery)
        view = self.learn.view(SOURCE)
        self.assertEqual([f["id"] for f in view["facts"]], ["parser"])
        self.assertEqual(view["history"], [ROW])
        self.assertNotIn("do not persist", json.dumps(view))
        self.assertNotIn("do not persist", str(tuple(self.store.db.execute("SELECT * FROM project_learning").fetchone())))

    def test_hidden_private_external_and_linked_targets_are_ineligible(self):
        seed = self.task("real")
        for target in ("../out", "drive:out", "nested\\outside", ".git/store", "/external"):
            with self.assertRaises(ValueError):
                self.learn.record(SOURCE, self.delivery(seed) | {"target": target})
        private = self.task("secret_key")
        outside = self.home / "outside.py"
        outside.write_bytes((self.target / "real.py").read_bytes())
        tasks = [private, seed | {"path": "../../outside.py"}, seed | {"path": ".hidden/real.py"},
                 seed | {"path": "real.txt"}]
        self.learn.record(SOURCE, self.delivery(*tasks) | {"state": "running"})
        self.assertFalse(self.learn.view(SOURCE)["facts"])
        # A reported second hard link is enough. Windows sandboxes often prohibit creating one.
        linked = self.target / "linked.py"
        linked.write_bytes(outside.read_bytes())
        stat = Path.lstat
        def hardlinked(path):
            info = stat(path)
            if path != linked:
                return info
            attrs = list(info)
            attrs[3] = 2
            return os.stat_result(attrs)
        with patch.object(Path, "lstat", hardlinked):
            with self.assertRaises(Conflict):
                self.learn.record(SOURCE, self.delivery(seed | {"path": "linked.py", "id": "linked"}, revision=2))
        self.assertFalse(self.learn.view(SOURCE)["facts"])

    def test_observations_roll_back_with_delivery(self):
        delivery = self.delivery(self.task("parser"))
        with self.assertRaises(Conflict):
            with self.store.db:
                self.store.db.execute("BEGIN")
                self.learn.record(SOURCE, delivery)
                raise Conflict("failed delivery persistence")
        self.assertEqual(self.learn.view(SOURCE), {"facts": [], "history": []})

    async def test_study_records_validated_delivery_and_rechecks_on_read(self):
        source = self.root / "lexer.go"
        source.write_bytes(b"package lexer\n")
        study = Study(self.store, self.root)
        snapshot = (await study.request("study", {}))["snapshot"]
        delivery = self.delivery(self.task("lexer"), self.task("parser", "lexer"))
        delivery.update(total=2, passed=2, checks=2, attempts=2, repairs=0, differences=0)
        body = {"snapshot": snapshot, "delivery": delivery}
        await study.request("delivery", body)
        with self.assertRaises(Conflict):
            await study.request("delivery", body)
        current = await study.request("learning", {})
        self.assertEqual(current["history"], [ROW])
        self.assertEqual([f["id"] for f in current["facts"]], ["lexer", "parser"])
        self.store.db.close()
        self.open_db()
        study = Study(self.store, self.root)
        self.assertEqual(await study.request("learning", {}), current)
        (self.target / "parser.py").write_bytes(b"changed")
        self.assertEqual([f["id"] for f in (await study.request("learning", {}))["facts"]], ["lexer"])
        source.write_bytes(b"package changed\n")
        self.assertEqual(await study.request("learning", {}), {"facts": [], "history": [ROW]})
