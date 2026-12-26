"""No UI events, provider calls or real tokens in these tests."""
from base64 import b64encode
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from miao.clients import GatewayFailure
from miao.desktop_plan import plan
from miao.media import png_rgb
from miao.media_service import MediaService


CONTROL=dict(id=4,name="Labels",role="复选框",state="off",action="check")
SPEC=dict(local_strata=True,local_endpoint=True,input_modalities=["text","image"])
DATA=dict(action="plan",goal="show labels",controls=[CONTROL])


class Desktop(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.g=AsyncMock()
        self.g.info.return_value={"qwen4":SPEC}
        self.g.measure.return_value=dict(model="qwen4",input_tokens=25,max_output_tokens=100,window_tokens=8192)
        self.g.generate.return_value=({"content":"[4]"},"qwen4",{})

    async def test_propose_only_with_local_preflight(self):
        result=await plan(self.g,DATA)
        self.assertEqual(result["steps"],[dict(id=4,action="check")])
        quote=self.g.measure.await_args
        dispatch=self.g.generate.await_args
        self.assertEqual(quote.args[:3],dispatch.args[:3])
        self.assertEqual(quote.kwargs,dict(local_only=True))
        self.assertEqual(dispatch.kwargs,dict(tools=[],local_only=True))
        self.assertEqual(json.loads(quote.args[2][1]["content"])["controls"],[CONTROL])

    async def test_untrusted_host_fields(self):
        for bad in [DATA|{"ticket":"secret"},DATA|{"controls":[CONTROL|{"rect":[0,1]}]},
                    DATA|{"controls":[CONTROL|{"action":"type"}]},DATA|{"controls":[CONTROL,CONTROL]},
                    DATA|{"goal":"{{secret:TEST}}"},DATA|{"controls":[CONTROL|{"state":"on"}]}]:
            with self.assertRaises(ValueError):await plan(self.g,bad)
        self.g.info.assert_not_awaited()
        self.g.info.return_value={"qwen4":SPEC|{"via_proxy":True}}
        with self.assertRaises(GatewayFailure):await plan(self.g,DATA)
        self.g.generate.assert_not_awaited()

    async def test_reject_invented_or_ambiguous_steps(self):
        result=await plan(self.g,DATA|{"controls":[CONTROL,CONTROL|{"id":5}]})
        self.assertEqual(result["reason"],"ambiguous")
        self.assertEqual(result["steps"],[])
        for raw in ["[5]","[4,4]","[true]","null",'[{"id":4,"action":"check"}]']:
            self.g.generate.return_value=({"content":raw},"qwen4",{})
            with self.assertRaises(GatewayFailure):await plan(self.g,DATA)


class Creation(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.base=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.g=AsyncMock()
        self.g.info.return_value={"qwen4":SPEC}
        self.g.image_models.return_value=["gpt-image-2.6"]
        self.enterContext(patch("miao.media_service.blender_path",return_value=None))
        self.enterContext(patch("miao.media_service.gpu_status",return_value={"available":False}))
        self.media=MediaService(self.base,gateway=self.g)
        self.addAsyncCleanup(self.media.close)
        self.submit=dict(action="submit",adapter="pie-image.v1",allow_cloud=True,model="gpt-image-2.6",
                         request_id="f"*32,prompt="test")
        self.g.generate_image.side_effect=GatewayFailure("http_uncertain")

    async def test_rolling_cap_dedup_and_restart(self):
        for invalid in [-1,True,10001]:
            with self.assertRaises(ValueError):await self.media.handle(dict(action="image_limit",limit=invalid))
        await self.media.handle(dict(action="image_limit",limit=1))
        ack=await self.media.handle(self.submit)
        self.assertEqual(ack["image_budget"]["used"],1)
        await self.media.worker
        await self.media.close()
        self.media=MediaService(self.base,gateway=self.g)
        self.addAsyncCleanup(self.media.close)
        self.assertEqual((await self.media.handle(self.submit))["submitted_id"],self.submit["request_id"])
        other=self.submit|{"request_id":"d"*32}
        with self.assertRaisesRegex(ValueError,"limit"):await self.media.handle(other)
        self.g.generate_image.assert_awaited_once()
        with self.media.store.db as db:
            db.execute("UPDATE jobs SET created=unixepoch()-86401")
        self.assertEqual((await self.media.handle({}))["image_budget"]["used"],0)
        await self.media.handle(dict(action="image_limit",limit=0))
        with self.assertRaisesRegex(ValueError,"limit"):await self.media.handle(other)

    async def test_compare_and_refine_never_generate(self):
        ids=[]
        for v in [50,200]:
            raw=png_rgb(1,1,bytes((0,10,v,10)))
            state=await self.media.handle(dict(action="import",data_base64=b64encode(raw).decode()))
            ids.append(state["assets"][0]["id"])
        compare=dict(action="compare_images",goal="Green",ids=ids)
        self.g.generate.return_value=({"content":'{"choice":"B","note":"more green"}'},"qwen4",{})
        self.assertEqual((await self.media.handle(compare))["choice"],"B")
        self.g.generate.return_value=({"content":'{"prompt":"A green leaf","note":"specify it"}'},"qwen4",{})
        result=await self.media.handle(dict(action="refine_image",goal="Green",ids=ids[:1]))
        self.assertEqual(result["prompt"],"A green leaf")
        self.assertTrue(self.g.generate.await_args.kwargs["local_only"])
        for invalid in [compare|{"allow_cloud":True},compare|{"ids":[ids[0]]*2},
                        compare|{"goal":"{{secret:TEST}}"}]:
            with self.assertRaises(ValueError):await self.media.handle(invalid)
        self.g.generate_image.assert_not_awaited()
        self.assertEqual((await self.media.handle({}))["jobs"],[])
