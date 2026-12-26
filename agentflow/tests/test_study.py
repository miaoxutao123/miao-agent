"""Workspace-level receipts, memory scoping, type-aware comparisons and route decisions."""
from pathlib import Path
import tempfile
import unittest

import httpx

from miao import semantic
from miao.server import build_app
from miao.study import assign
from miao.store import Store, Conflict


class Evidence(unittest.TestCase):
    def test_semantic_failures_and_reduction(self):
        s = semantic.Suite("test", {"snapshot":"0"*64})
        self.assertFalse(s.check("ast","number","x", {"a":[1]}, {"a":[True]}))
        self.assertTrue(s.check("ast","keys","y", {"b":1,"a":2}, {"a":2,"b":1}))
        self.assertEqual(s.report()["examples"][0]["path"], "$.a[0]")
        self.assertEqual(s.report()["failed"],1)
        with self.assertRaises(ValueError):
            s.check("ast","number","z",1,1)
        reduced, count = semantic.minimize("abcdFAILef",lambda s:"FAIL" in s)
        self.assertEqual(reduced,"FAIL")
        self.assertLessEqual(count,80)
        self.assertNotEqual(semantic.digest([1,2]),semantic.digest([2,1]))

    def test_paid_routes_need_proxy_and_authorized_scope(self):
        catalog = {"qwen4":{}, "gpt-6.1-terra":{"via_proxy":True,"price":{
            "input_micros_per_million":1000000,"output_micros_per_million":1000000}},
            "k3.2-flash":{"subscription":True}, "gpt-6.2-sol":{"via_proxy":False}}
        task={"cyclic":True}
        self.assertEqual(assign(task,catalog)["model"],"qwen4")
        self.assertEqual(assign(task,catalog,synthetic=True)["model"],"gpt-6.1-terra")
        self.assertEqual(assign(task,catalog,synthetic=True,remaining=1)["model"],"qwen4")
        self.assertEqual(assign({"lane":"examples"},catalog,synthetic=True,remaining=0)["model"],"k3.2-flash")
        catalog["gpt-6.1-terra"]["retry_at"]=100
        self.assertEqual(assign({"status":"failed"},catalog,synthetic=True)["model"],"qwen4")
        with self.assertRaises(Conflict):
            assign(task,["gpt-6.2-sol"])


class StudyAPI(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.base/"repo"
        (self.root/"src").mkdir(parents=True)
        self.src = self.root/"src/mod.py"
        self.src.write_bytes(b"def f():\n    return 13\n" * 20)
        self.state = self.base/"data.db"

    async def client(self):
        app=build_app(self.root,self.state,self.base/"tools","http://127.0.0.1","strata","g"*32,"a"*32)
        await self.enterAsyncContext(app.router.lifespan_context(app))
        return await self.enterAsyncContext(httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
            base_url="http://test/v1/",headers={"Authorization":"Bearer "+"a"*32}))

    async def test_workspace_and_recursive_restart(self):
        api=await self.client()
        self.assertEqual((await api.get("workspace")).json()["workspace"],str(self.root))
        original=(await api.post("project/recursive",json={})).json()
        item=original["ready"][0]
        ack={"revision":original["revision"],"feedback":[{"id":item,"status":"failed","result":"too big"}]}
        r=(await api.post("project/recursive",json=ack)).json()
        self.assertEqual(r["summary"]["feedback_splits"],1)
        self.assertEqual((await api.post("project/recursive",json=ack)).status_code,409)
        view=(await api.get("project/study")).json()
        self.assertEqual(view["summary"]["leaves"],2)
        self.assertEqual(view["tasks"][0]["path"],"src/mod.py")
        self.assertEqual(view["tasks"][0]["model"],"qwen4")
        suite=semantic.Suite("parser", {"snapshot":view["snapshot"]})
        suite.check("tree","a","x",[],[],property_check=True)
        receipt=suite.report()
        self.assertEqual((await api.post("project/semantic",json=receipt | {"passed":0})).status_code,400)
        self.assertEqual((await api.post("project/semantic",json=receipt)).status_code,200)
        self.assertEqual((await api.get("project/study")).json()["semantic"]["passed"],1)
        self.src.write_text("def g(): pass",encoding="utf8")
        self.assertIsNone((await api.get("project/study")).json()["semantic"])
        self.assertEqual((await api.post("project/semantic",json=receipt)).status_code,409)

    async def test_feedback_requires_existing_plan_and_current_revision(self):
        api = await self.client()
        original = (await api.post("project/recursive", json={})).json()
        feedback = [{"id":original["ready"][0], "status":"ok"}]
        self.assertEqual((await api.post("project/recursive", json={"feedback":feedback})).status_code,409)
        reset = {"feedback":feedback, "reset":True, "revision":original["revision"]}
        self.assertEqual((await api.post("project/recursive", json=reset)).status_code,409)
        self.src.write_bytes(b"pass")
        snapshot = (await api.get("project/study")).json()["snapshot"]
        suite = semantic.Suite("example", {"snapshot":snapshot})
        suite.check("ast","a","x",[0],[1])
        receipt = (await api.post("project/semantic", json=suite.report())).json()
        self.assertEqual(receipt["smallest"], "a")
        self.src.write_bytes(b"def f():\n    return 13\n" * 20)
        suite = semantic.Suite("another", {"snapshot":original["snapshot"]})
        suite.check("ast","b","x",1,1)
        receipt = (await api.post("project/semantic", json=suite.report())).json()
        report_only = {"feedback":feedback, "revision":receipt["revision"]}
        self.assertEqual((await api.post("project/recursive", json=report_only)).status_code,409)
        self.assertEqual((await api.get("project/study")).json()["summary"]["completed"],0)

    async def test_auto_advance_persists_and_picks_only_ready_work(self):
        api=await self.client()
        ack=(await api.post("project/advance",json={"capacity":256})).json()
        self.assertEqual(ack["summary"]["feedback_splits"],1)
        self.assertEqual(ack["waves"],[1])
        next_run=(await api.post("project/advance",json={"capacity":256,"rounds":6})).json()
        self.assertEqual(next_run["summary"]["completed"],next_run["summary"]["leaves"])
        self.assertEqual((await api.get("project/study")).json()["tasks"][0]["status"],"completed")
        self.assertEqual((await api.post("project/advance",json={})).json()["waves"],[])
        self.assertEqual((await api.get("sessions")).json(),[])

    async def test_scoped_recall_and_migration(self):
        db=Store(self.state,self.root,"strata")
        with db.db:
            db.db.execute("ALTER TABLE project_memory DROP COLUMN level")
            db.db.execute("ALTER TABLE project_memory DROP COLUMN module")
            db.db.execute("INSERT INTO project_memory(key,text,sha256) VALUES('before','policy','old')")
        db.db.close()
        api=await self.client()
        for note in [
            {"key":"core","level":"module","module":"src","text":"convention"},
            {"key":"other","level":"module","module":"src2","text":"elsewhere"},
            {"key":"parser","path":"src/mod.py"},
            {"key":"decision","level":"decision","module":"src","text":"keep interfaces"}]:
            self.assertEqual((await api.post("memory",json=note)).status_code,200)
        self.assertEqual((await api.get("project/study")).json()["memory"],
                         {"project":1,"file":1,"module":2,"decision":1})
        def keys(items):
            return [x["key"] for x in items]
        response=await api.get("memory",params={"q":"policy","focus":"src/mod.py"})
        self.assertEqual(keys(response.json()["items"]),["parser","decision","core","before"])
        self.src.write_bytes(b"pass")
        response=await api.get("memory",params={"q":"policy","focus":"src/mod.py"})
        self.assertNotIn("parser",keys(response.json()["items"]))
        self.assertEqual((await api.post("memory",json={"key":"x","level":"module","module":"..","text":"x"})).status_code,400)
