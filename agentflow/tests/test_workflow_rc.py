"""No shell, real provider or user workspace required."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock,patch

from miao.rc_actions import Workspace,arithmetic,verify
from miao.rc_driver import parse,request
from miao.rc_files import safe_file,stage
from miao.rc_flow import Workflows,update_check
from miao.clients import GatewayFailure


class Cases(IsolatedAsyncioTestCase):
    def setUp(self):
        self.path=Path(self.enterContext(TemporaryDirectory()))
        self.gateway=AsyncMock()
        self.gateway.project="strata"
        self.engine=SimpleNamespace(gateway=self.gateway)
        self.service=Workflows(self.path,self.engine)
        self.addAsyncCleanup(self.service.close)

    def test_inputs_and_formulas(self):
        for name in ["../oops.txt","C:/x.json",".env","con.txt","dir\\a.csv","a.exe","x.html:2"]:
            with self.assertRaises(ValueError):safe_file(self.path,name)
        stage(self.path,{"notes.txt":"ok"})
        with self.assertRaises(FileExistsError):stage(self.path,{"notes.txt":"replace"})
        with self.assertRaises(ValueError):arithmetic("int(5)")
        self.assertEqual(arithmetic("4*9-3"),33)
        self.assertTrue(verify({"contains":"Q"},{"text":"P"}))
        self.assertFalse(verify({"contains":["Q"]},{"text":"P Q"}))

    async def test_scope_and_sensitive_decoded_values(self):
        with self.assertRaises(ValueError):
            await self.service.handle(dict(action="start",goal="test",apps=[],mode="team",allow_cloud=True))
        with self.assertRaises(GatewayFailure):
            await request(self.gateway,"gpt-6.2-sol","system",{"array":[{"label":"AQ."+"test"*16}]},{"calls":[]})
        self.gateway.measure.assert_not_awaited()
        with self.assertRaises(ValueError):parse('{"action":"publish","text":"'+r'\u0041Q.'+"test"*16+'"}')

    async def test_verify_latest_with_failed_assertion(self):
        for d in ("inputs","output"):(self.path/d).mkdir()
        ws=Workspace(self.path,[])
        j=dict(steps=[],verified=[],checks={},dependencies={})
        write=dict(action="write_text",name="sample.txt",text="not ready")
        update_check(j,ws,write)
        self.assertEqual(update_check(j,ws,write)["error_code"],"read_before_rewrite")
        read=dict(action="read",name="sample.txt")
        self.assertEqual(update_check(j,ws,read|{"expect":{"contains":["revised"]}})["status"],"failed")
        self.assertEqual(update_check(j,ws,read)["status"],"failed")
        update_check(j,ws,write|{"text":"revised"})
        self.assertEqual(update_check(j,ws,read)["status"],"verified")

    async def test_run_can_stop_resume_and_reject_modified_download(self):
        gate=asyncio.Event()
        async def initially(*a):
            await gate.wait()
            return "qwen4",dict(action="write_text",name="abandoned.md",text="ignored")
        with patch("miao.rc_flow.decide",side_effect=initially):
            start=await self.service.handle(dict(action="start",goal="one file",apps=[]))
            key=start["id"]
            await asyncio.sleep(0)
            task=self.service.running[key][1]
            await self.service.handle(dict(action="stop",id=key))
            gate.set()
            await task
        state=self.service.load(key)
        self.assertEqual(state["status"],"stopped")
        self.assertFalse(state["files"])
        steps=[dict(action="write_text",name="test.md",text="hola"),dict(action="finish"),
               dict(action="read",name="test.md",expect={"contains":["hola"]}),dict(action="finish")]
        with patch("miao.rc_flow.decide",side_effect=[("qwen4",s) for s in steps]):
            await self.service.handle(dict(action="resume",id=key))
            await self.service.running[key][1]
        state=self.service.load(key)
        self.assertEqual(state["status"],"completed")
        self.assertEqual(state["steps"][1]["error_code"],"needs_readback")
        p=self.path/key/"output"/"test.md"
        p.write_text("edited",encoding="utf8")
        with self.assertRaises(ValueError):await self.service.handle(dict(action="download",id=key,name=p.name))
