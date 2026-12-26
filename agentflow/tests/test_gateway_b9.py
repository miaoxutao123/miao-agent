"""Beta 9 offline tests. No cloud requests, voice capture or native actions."""
import unittest
from unittest.mock import AsyncMock

from miao.clients import Gateway
from miao.desktop_plan import plan


class VariableDetection(unittest.TestCase):
    def test_google_key_is_detected_before_model_or_memory(self):
        from miao.variables import detect,scrub
        from miao.recall_b8 import safe
        synthetic="AQ."+"demo"*12
        self.assertEqual(detect(synthetic)[0].name,"MIAO_GEMINI_KEY")
        self.assertNotIn(synthetic,scrub("MIAO_GEMINI_KEY="+synthetic))
        self.assertFalse(safe(synthetic))
        self.assertFalse(detect("AQ.3"))

class LocalProposal(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client=AsyncMock()
        self.client.info.return_value={"qwen4":{"local_strata":True,"local_endpoint":True}}
        self.client.measure.return_value=dict(model="qwen4",input_tokens=60,max_output_tokens=100,window_tokens=8192)
        self.body=dict(action="plan",goal="填写编号后查看预览",controls=[
            dict(id=5,role="输入框",name="Part number",action="fill",state="empty"),
            dict(id=17,role="按钮",name="Preview",action="preview",state="ready")])

    async def test_actions_but_no_values(self):
        self.client.generate.return_value=({"content":"[5,17]"},"qwen4",{})
        result=await plan(self.client,self.body)
        self.assertEqual(result["steps"],[{"id":5,"action":"fill"},{"id":17,"action":"preview"}])
        for raw in ("[17]","[17,5]"):
            self.client.generate.return_value=({"content":raw},"qwen4",{})
            self.assertEqual((await plan(self.client,self.body))["steps"],[])

    async def test_literal_fill_without_remote_or_implicit_preview(self):
        r=await plan(self.client,self.body|{"goal":"填写 Part number"})
        self.assertEqual(r,{"model":None,"steps":[{"id":5,"action":"fill"}],"reason":"exact_field"})
        self.client.info.assert_not_awaited()
        self.client.generate.return_value=({"content":"[]"},"qwen4",{})
        refusal=await plan(self.client,self.body|{"goal":"不要填写 Part number。"})
        self.assertEqual(refusal["steps"],[])

    async def test_hidden_input(self):
        self.body["controls"][0]["value"]="user supplied data"
        with self.assertRaises(ValueError):await plan(self.client,self.body)
        self.client.info.assert_not_awaited()

    async def test_cloud_requires_explicit_model(self):
        g=Gateway("http://127.0.0.1:1","fixture","private")
        self.addAsyncCleanup(g.http.aclose)
        with self.assertRaises(ValueError):
            await g.embed("test","model:embed-google",["hello"])
        with self.assertRaises(ValueError):
            await g.embed("test","role:google",["hello"],allow_cloud=True)
