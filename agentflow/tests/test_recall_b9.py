"""Project-local memory decisions, no external tools or live inference."""
from hashlib import sha256
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

import test_recall_b8 as b8
from miao import plugin_sdk
from miao.engine import Engine
from miao.recall_b8 import Recall,DDL,select_sources,terms


class ExperienceAPI(unittest.IsolatedAsyncioTestCase):
    setUp=b8.RecallAPI.setUp
    service=b8.RecallAPI.service
    recall=b8.RecallAPI.recall
    enable=b8.RecallAPI.enable
    post=b8.RecallAPI.post
    remember=b8.RecallAPI.remember

    async def test_vote_revision_withdrawal_and_correction(self):
        async with self.service():
            await self.enable()
            old=await self.remember()
            query="部署颜色是什么？"
            self.assertEqual((await self.recall("preview",query=query))["sources"][0]["uses"],0)
            first=await self.post("alpha",query)
            self.assertEqual(first["recall"]["sources"][0]["revision"],old["revision"])
            link=dict(run_id=first["id"],label="R1")
            for _ in range(2):
                current=(await self.recall("feedback",vote="helpful",**link))["items"][0]
                self.assertEqual((current["uses"],current["helpful"],current["wrong"]),(1,1,0))
                self.assertGreater(current["confidence"],old["confidence"])
            self.assertIsNotNone(current["last_used"])
            await self.recall("feedback",vote="wrong",correction="{{secret:TEST}}",expect=400,**link)
            self.assertEqual((await self.recall())["items"][0]["wrong"],0)
            flagged=await self.recall("feedback",vote="wrong",**link)
            self.assertEqual((flagged["items"][0]["wrong"],flagged["items"][0]["helpful"]),(1,0))
            self.assertFalse((await self.recall("preview",query=query))["sources"])
            await self.recall("feedback",vote="neutral",**link)
            self.assertTrue((await self.recall("preview",query=query))["sources"])
            draft=(await self.recall("feedback",vote="wrong",correction="部署颜色是玫红色",**link))["pending"][0]
            self.assertEqual(draft["origin"],"correction")
            self.assertEqual(draft["previous_revision"],old["revision"])
            saved=await self.recall("accept",id=draft["id"],previous_sha256=old["sha256"],
                                    previous_revision=old["revision"])
            self.assertEqual(saved["items"][0]["wrong"],0)
            await self.recall("feedback",vote="helpful",expect=409,**link)
            await self.recall("resolve",expect=409,**link)
            run=await self.post("beta",query)
            self.assertEqual(run["recall"]["sources"][0]["run_id"],first["id"])
            self.assertIn("玫红色",self.gateway.generate.await_args.args[2][-1]["content"])

    async def test_restoration_does_not_revalidate_old_citations_or_approval(self):
        async with self.service():
            await self.enable()
            old=await self.remember()
            reply=await self.post("alpha","部署颜色是什么？")
            draft=(await self.recall("propose",key=old["key"],text="黄色"))["pending"][0]
            fresh=await self.remember(old["key"],"粉色")
            await self.recall("restore",key=old["key"],revision=old["revision"],
                              current_revision=old["revision"],expect=409)
            restored=await self.recall("restore",key=old["key"],revision=old["revision"],
                                       current_revision=fresh["revision"])
            head=restored["items"][0]
            self.assertGreater(head["revision"],fresh["revision"])
            self.assertEqual(head["sha256"],old["sha256"])
            self.assertEqual(head["restored_from"],old["revision"])
            self.assertEqual(head["versions"],3)
            await self.recall("accept",id=draft["id"],previous_sha256=old["sha256"],
                              previous_revision=old["revision"],expect=409)
            await self.recall("pin",key=old["key"],revision=old["revision"],pinned=True,expect=409)
            await self.recall("forget",key=old["key"],revision=old["revision"],sha256=old["sha256"],expect=409)
        async with self.service():
            versions=(await self.recall("history",key=old["key"]))["versions"]
            self.assertEqual([v["current"] for v in versions],[True,False,False])
            self.assertEqual([v["text"] for v in versions],[old["text"],"粉色",old["text"]])
            await self.recall("resolve",run_id=reply["id"],label="R1",expect=409)
            self.assertEqual((await self.recall())["items"][0]["revision"],head["revision"])

    async def test_explicit_merge_pin_and_removal(self):
        async with self.service():
            await self.enable()
            old=await self.remember("海岸监测报告","上午巡检")
            new=(await self.recall("propose",key="海岸监测报告格式",text="需要记录日期"))["pending"][0]
            overlap=new["overlap"]
            self.assertEqual(overlap["revision"],old["revision"])
            state=await self.recall("merge",id=new["id"],key=overlap["key"],
                                    revision=overlap["revision"],text="上午巡检并记录日期。")
            self.assertEqual((state["pending_total"],state["total"]),(0,1))
            current=state["items"][0]
            self.assertEqual(current["origin"],"merge")
            v=dict(key=current["key"],revision=current["revision"])
            await self.recall("pin",**v,pinned=1,expect=400)
            state=await self.recall("pin",**v,pinned=True)
            self.assertTrue(state["items"][0]["pinned"])
            self.assertFalse((await self.recall("preview",query="深蓝望远镜"))["sources"])
            result=await self.post("alpha","海岸监测报告要求是什么？")
            await self.recall("feedback",run_id=result["id"],label="R1",vote="helpful")
            await self.recall("forget",**v,sha256=current["sha256"])
            await self.recall("history",key=current["key"],expect=409)
            for table in ("recall_votes","recall_versions","recall_facts"):
                self.assertEqual(self.store.db.execute("SELECT count(*) FROM "+table).fetchone()[0],0)
            after=await self.remember(current["key"],current["text"])
            self.assertGreater(after["revision"],current["revision"])
            self.assertEqual(after["versions"],1)
            await self.recall("clear",confirm=True)
            self.assertFalse(self.store.db.execute("SELECT * FROM recall_versions").fetchall())

    async def test_lessons_require_run_provenance_and_explicit_adoption(self):
        async with self.service() as api:
            await self.enable()
            source=await self.post("evaluate","先评估导出格式")
            lesson=dict(key="导出校验",text="导出文件需要核对页数",outcome="success")
            await self.recall("lesson",run_id="f"*32,expect=400,**lesson)
            r=await self.recall("lesson",run_id=source["id"],**lesson)
            self.assertEqual(r["total"],0)
            self.assertEqual(r["pending"][0]["origin"],"success")
            item=r["pending"][0]
            await self.recall("accept",id=item["id"],previous_sha256=None,previous_revision=None)
            recalled=await self.post("other","导出校验有什么经验？")
            self.assertEqual(recalled["recall"]["sources"][0]["run_id"],source["id"])
            proposal=plugin_sdk.lesson("导出格式","桁架模型保留两位小数。",outcome="correction")
            for bad in [dict(run_id=source["id"]),dict(approve=True),dict(text="changed")]:
                with self.assertRaises(ValueError):
                    plugin_sdk.suggest_lesson(proposal|bad,sha256=proposal["sha256"],run_id=source["id"])
            host=plugin_sdk.suggest_lesson(proposal,sha256=proposal["sha256"],run_id=source["id"])
            self.assertEqual((await api.post("recall",json=host|{"key":"changed"})).status_code,400)
            committed=(await api.post("recall",json=host)).json()
            self.assertEqual(committed["pending"][0]["origin"],"plugin_correction")
            self.assertEqual(committed["total"],1)
            self.gateway.generate.return_value=({"role":"assistant","content":"ok"},"remote",None)
            other=await self.post("remote","demo",role_or_model="model:other")
            await self.recall("lesson",run_id=other["id"],expect=400,**lesson)

    async def test_test_receipts_do_not_copy_output_or_create_facts(self):
        async with self.service():
            result=await self.post("demo","测试项目")
            rid=result["id"]
            r=Recall(self.store,None)
            def emit(scope,state):
                with self.store.db:
                    self.store.event(rid,"test_result",{"scope":scope,"state":state,"stdout":"RAW_SECRET"})
                    r.learn_test(rid,"python_unittest")
            emit("full","succeeded")
            self.assertEqual((await self.recall())["pending_total"],0)
            await self.enable()
            emit("targeted","succeeded")
            emit("full","failed")
            self.assertEqual((await self.recall())["pending_total"],0)
            emit("full","succeeded")
            emit("full","succeeded")
            state=await self.recall()
            self.assertEqual((state["pending_total"],state["total"]),(1,0))
            self.assertEqual(state["pending"][0]["origin"],"recovery")
            self.assertNotIn("RAW_SECRET",str(state))

    async def test_remote_cannot_change_decisions(self):
        async with self.service("cloud"):
            await self.recall("lesson",run_id="r",outcome="success",key="key",text="x",expect=409)
            await self.recall("pin",key="k",revision=1,pinned=True,expect=409)
            await self.recall("feedback",run_id="r",label="R1",vote="wrong",expect=409)


class LearningTests(unittest.TestCase):
    def test_import_and_restart_beta8_fact(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"m.db"
            db=sqlite3.connect(path)
            db.row_factory=sqlite3.Row
            db.executescript(DDL)
            with db:
                db.execute("INSERT INTO recall_facts(name,key,text,sha256,origin) VALUES(?,?,?,?,?)",
                           ("name","Name","Secret-free content",sha256(b"Secret-free content").hexdigest(),"owner"))
            obj=type("Project",(),{"db":db})
            a=Recall(obj,None).status()["items"][0]
            b=Recall(obj,None).status()["items"][0]
            self.assertEqual(a,b)
            self.assertEqual(a["versions"],1)
            db.close()

    def test_relevance_beats_age_frequency_and_explicit_preference(self):
        base=dict(key="调度",text="上午九点",updated_at=10,last_used=None,uses=0,pinned=False,confidence=.66,revision=1)
        hot=base|dict(text="上午十点",uses=40,last_used=2**31,confidence=.95)
        topic=base|dict(key="水质监测调度",text="水质监测调度专用",revision=2)
        lookup=lambda rows,query:select_sources(terms(query),rows)
        self.assertEqual(lookup([base,hot],"调度")[0]["text"],hot["text"])
        self.assertEqual(lookup([base,hot|{"wrong":1}],"调度")[0]["text"],base["text"])
        self.assertEqual(lookup([hot|{"pinned":True},topic],"水质监测调度")[0]["key"],topic["key"])
        self.assertFalse(lookup([hot|{"pinned":True}],"材料结构"))
