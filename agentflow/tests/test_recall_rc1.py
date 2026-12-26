"""Local workflow and memory transfers use fake fixtures only, never external applications."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from miao import plugin_sdk
from miao.recall_b8 import Recall
from miao.store import Conflict,Store


class Transfer(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.local=SimpleNamespace(gateway=SimpleNamespace(project="strata"))
        self.tmp=Path(self.enterContext(TemporaryDirectory()))
        self.a=self.project("a")
        self.b=self.project("b")

    def project(self,ident):
        store=Store(self.tmp/(ident+".db"),self.tmp,"strata")
        self.addCleanup(store.db.close)
        return Recall(store,None)

    async def call(self,project,action,**data):
        return await project.handle(dict(action=action,**data),self.local)

    async def add(self,project,key,text):
        receipt=await self.call(project,"propose",key=key,text=text)
        return await self.accept(project,receipt["pending"][0])

    async def accept(self,project,row):
        return await self.call(project,"accept",id=row["id"],previous_sha256=row["previous_sha256"],
                               previous_revision=row["previous_revision"])

    async def sample(self):
        await self.add(self.a,"装配约定","图纸采用蓝色图层。")
        await self.add(self.a,"保密说明","不应离开源项目。")
        r=await self.add(self.a,"报告版本","导出时注明当前版本。")
        picks=[dict(key=m["key"],revision=m["revision"]) for m in r["items"] if m["key"]!="保密说明"]
        return await self.call(self.a,"export_selected",picks=picks)

    async def test_select_stage_resolve_and_revoke(self):
        source=await self.sample()
        self.assertNotIn("保密说明",str(source))
        self.assertNotIn(str(self.tmp),str(source))
        pack=source["bundle"]
        row=await self.call(self.b,"preview_import",bundle=pack)
        self.assertEqual(len(row["items"]),2)
        self.assertFalse(self.b.status()["pending"])
        selected=plugin_sdk.select_transfer(pack,sha256=source["sha256"],keys=["报告版本"])
        result=await self.b.handle(selected,self.local)
        self.assertFalse(result["items"])
        self.assertEqual(len(result["pending"]),1)
        self.assertEqual(result["pending"][0]["origin"],"transfer")
        saved=await self.accept(self.b,result["pending"][0])
        self.assertEqual(saved["imports"][0]["active"],1)
        self.assertEqual(saved["items"][0]["transfer_sha256"],source["sha256"])
        b=self.project("b")
        self.assertEqual(b.status()["imports"][0]["active"],1)
        cleared=await self.call(b,"revoke_import",sha256=source["sha256"])
        self.assertFalse(cleared["items"] or cleared["imports"] or cleared["pending"])
        self.assertEqual(len(self.a.status()["items"]),3)

    async def test_predecessor_and_edited_source(self):
        source=await self.sample()
        await self.add(self.b,"报告版本","原版本说明。")
        result=await self.call(self.b,"import_selected",**source,keys=["报告版本","装配约定"])
        for item in result["pending"]:
            await self.accept(self.b,item)
        await self.add(self.b,"装配约定","新的独立说明。")
        cleared=await self.call(self.b,"revoke_import",sha256=source["sha256"])
        self.assertEqual({m["key"]:m["text"] for m in cleared["items"]},
                         {"报告版本":"原版本说明。","装配约定":"新的独立说明。"})
        self.assertFalse(cleared["imports"])
        for key in ("报告版本","装配约定"):
            history=await self.call(self.b,"history",key=key)
            self.assertNotIn("transfer",[m["origin"] for m in history["versions"]])

    async def test_conflicts_and_malformed_bundles(self):
        source=await self.sample()
        bad=source["bundle"]|{"sha256":"a"*64}
        with self.assertRaises(ValueError):
            await self.call(self.b,"preview_import",bundle=bad)
        with self.assertRaises(ValueError):
            await self.call(self.a,"preview_import",bundle=source["bundle"])
        with self.assertRaises(ValueError):
            await self.call(self.b,"import_selected",keys=["Missing"],**source)
        with self.assertRaises(ValueError):
            await self.call(self.b,"import_selected",keys=["报告版本"],**(source|{"sha256":"b"*64}))
        with self.assertRaises(ValueError):
            plugin_sdk.select_transfer(bad,sha256=source["sha256"],keys=["报告版本"])
        self.assertFalse(self.b.status()["items"] or self.b.status()["pending"])
        await self.call(self.b,"import_selected",keys=["报告版本"],**source)
        self.assertFalse((await self.call(self.b,"revoke_import",sha256=source["sha256"]))["pending"])
        with self.assertRaises(Conflict):
            await self.call(self.b,"revoke_import",sha256=source["sha256"])

    async def test_scoped_alias(self):
        state=await self.add(self.a,"部署环境","每天检查设备运行状态。")
        args=dict(key="部署环境",revision=state["items"][0]["revision"])
        await self.call(self.a,"aliases",aliases=["报到点","Alpha"],**args)
        for query in ("报到点是什么？","What about ALPHA?"):
            refs=await self.call(self.a,"preview",query=query)
            self.assertEqual(refs["sources"][0]["key"],"部署环境")
            self.assertNotIn("aliases",refs["sources"][0])
        self.assertFalse((await self.call(self.a,"preview",query="alphabet?"))["sources"])
        with self.assertRaises(ValueError):
            await self.call(self.a,"aliases",aliases=["{{secret:X}}"],**args)
        await self.add(self.a,"部署环境","每周检查。")
        self.assertFalse((await self.call(self.a,"preview",query="报到点是什么？"))["sources"])
        with self.assertRaises(Conflict):await self.call(self.a,"aliases",aliases=["报到点"],**args)

    async def test_restored_revision_preserves_origin(self):
        source=await self.sample()
        imported=await self.call(self.b,"import_selected",**source,keys=["报告版本"])
        row=(await self.accept(self.b,imported["pending"][0]))["items"][0]
        local=(await self.add(self.b,"报告版本","独立说明"))["items"][0]
        active=await self.call(self.b,"restore",key="报告版本",revision=row["revision"],
                               current_revision=local["revision"])
        self.assertEqual(active["items"][0]["transfer_sha256"],source["sha256"])
        clean=await self.call(self.b,"revoke_import",sha256=source["sha256"])
        self.assertEqual(clean["items"][0]["text"],"独立说明")
        self.assertFalse(clean["imports"])

    async def test_rejected_artifact_needs_a_new_write(self):
        await self.call(self.a,"configure",enabled=True,suggest=True,knowledge=False)
        write=dict(tool="publish",artifact="index.html",status="ok")
        check=dict(tool="browse",artifact="index.html",status="verified")
        failed=check|{"status":"failed","error_code":"missing_result"}
        receipt=dict(id="round1",status="completed",steps=[write,failed,check])
        self.assertEqual(self.a.learn_workflow(receipt),[])
        receipt["steps"]=[write,failed,write,check]
        self.assertEqual(len(self.a.learn_workflow(receipt)),1)
        self.assertEqual(self.a.status()["pending"][0]["evidence"]["code"],"missing_result")

    async def test_verified_receipt_only(self):
        event=dict(id="a"*32,status="completed",steps=[
            dict(tool="blender_write",artifact="private.blend",status="failed",error_code="invalid_geometry"),
            dict(tool="blender_write",artifact="private.blend",status="ok"),
            dict(tool="blender_inspect",artifact="private.blend",status="verified")])
        self.assertFalse(self.a.learn_workflow(event))
        await self.call(self.a,"configure",enabled=True,suggest=True,knowledge=False)
        self.assertFalse(self.a.learn_workflow(event|{"status":"unknown"}))
        self.assertFalse(self.a.learn_workflow(event|{"steps":event["steps"][:2]}))
        self.assertFalse(self.a.learn_workflow(event|{"steps":event["steps"][:2]+[event["steps"][2]|{"artifact":"other"}]}))
        self.assertEqual(len(self.a.learn_workflow(event)),1)
        self.assertFalse(self.a.learn_workflow(event))
        status=self.a.status()
        self.assertFalse(status["items"])
        item=status["pending"][0]
        self.assertEqual(item["origin"],"workflow_recovery")
        self.assertNotIn("private",str(item))
        self.assertEqual(item["evidence"]["verify"],"blender_inspect")
        current=(await self.accept(self.a,item))["items"][0]
        self.assertEqual(current["evidence"],item["evidence"])
        self.assertFalse(self.a.learn_workflow(event))
        await self.call(self.a,"clear",confirm=True)
        self.assertEqual(self.a.db.execute("SELECT count(*) FROM recall_provenance").fetchone()[0],0)
