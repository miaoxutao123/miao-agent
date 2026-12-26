"""Synthetic cloud speech adapter tests. No credentials, network or audio devices."""
import asyncio
from base64 import b64decode, b64encode
from io import BytesIO
import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
import wave

import httpx

from miao.voice_b7 import VoiceSession, GEM_TTS, GEM_ASR
from miao.clients import GatewayFailure


def clip():
    buf=BytesIO()
    with wave.open(buf,"wb") as w:
        w.setparams((1,2,16000,1600,"NONE",""))
        w.writeframes(bytes(3200))
    return buf.getvalue()


class CloudSpeech(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls=[]
        self.started=asyncio.Event()
        self.mode="ok"
        self.session=VoiceSession()
        self.wav=clip()
        async def upstream(req):
            data=json.loads(req.content)
            self.calls.append((req.url.path,req.headers,data))
            if self.mode=="slow":
                self.started.set()
                await asyncio.Future()
            if self.mode=="reject":
                return httpx.Response(502,json={"upstream_status":429,"debug":"must not be visible"})
            output=dict(request_id=data["request_id"],model=data.get("model","windows-speech"))
            if self.mode=="misroute":output["model"]="different"
            if "text" in data:output["wav"]=b64encode(self.wav).decode()
            else:output["segments"]=[{"text":"测试","duration_ms":100,"confidence":None}]
            return httpx.Response(200,json=output)
        client=httpx.AsyncClient(base_url="http://127.0.0.1:1", transport=httpx.MockTransport(upstream))
        self.addAsyncCleanup(client.aclose)
        self.gateway=SimpleNamespace(http=client,project="synthetic")

    async def call(self,**args):
        return await self.session.request(args,self.gateway,None)

    async def test_matching_cloud_model_and_explicit_permission(self):
        for invalid in [
            dict(action="speak",text="ok",model=GEM_TTS),
            dict(action="speak",text="ok",model=GEM_TTS,allow_cloud=1),
            dict(action="speak",text="ok",model=GEM_TTS,allow_cloud=True,rate=1),
            dict(action="speak",text="ok",model=GEM_TTS,allow_cloud=True,voice="unsupported"),
            dict(action="speak",text="ok",model=GEM_ASR,allow_cloud=True),
            dict(action="speak",text="ok",allow_cloud=True),
            dict(action="speak",text="{{secret:demo}}",model=GEM_TTS,allow_cloud=True),
            dict(action="transcribe",wav=b64encode(self.wav).decode(),model=GEM_ASR),
            dict(action="transcribe",wav=b64encode(self.wav).decode(),model="sensevoice-small",allow_cloud=True),
            dict(action="transcribe",wav=b64encode(self.wav).decode(),model=GEM_TTS,allow_cloud=True),
        ]:
            with self.assertRaises(ValueError):
                await self.call(**invalid)
        self.assertEqual(self.calls,[])

    async def test_one_shot_and_pcm_only(self):
        tts=await self.call(action="speak",text="测试",model=GEM_TTS,voice="Puck",allow_cloud=True)
        self.assertEqual(tts["model"],GEM_TTS)
        self.assertEqual(tts["duration_ms"],100)
        self.assertEqual(self.calls[-1][2]["voice"],"Puck")
        result=await self.call(action="transcribe",model=GEM_ASR,allow_cloud=True,
                               wav=b64encode(self.wav+b"filename_or_tag").decode())
        self.assertEqual(result["text"],"测试")
        self.assertEqual(b64decode(self.calls[-1][2]["wav"]),self.wav)
        for _,headers,body in self.calls:
            self.assertEqual(headers["X-Miao-Allow-Cloud"],"1")
            self.assertNotIn("X-Miao-Local-Only",headers)
            self.assertNotIn("allow_cloud",body)
        await self.call(action="speak",text="第二段")
        self.assertEqual(self.calls[-1][1]["X-Miao-Local-Only"],"1")
        self.assertNotIn("X-Miao-Allow-Cloud",self.calls[-1][1])

    async def test_no_fallback_after_bad_reply(self):
        for self.mode in ["misroute","reject"]:
            with self.assertRaises(GatewayFailure) as exc:
                await self.call(action="speak",text="示例",model=GEM_TTS,allow_cloud=True)
            self.assertNotIn("debug",str(exc.exception))
        self.assertEqual(len(self.calls),2)
        self.assertEqual(exc.exception.info["reason"],"gemini_speech_http_429")

    async def test_interrupt_cloud(self):
        token="f"*32
        self.mode="slow"
        task=asyncio.create_task(self.call(action="speak",text="示例",model=GEM_TTS,
                                           allow_cloud=True,token=token))
        await asyncio.wait_for(self.started.wait(),3)
        self.assertEqual(await self.call(action="interrupt",token=token),{"interrupted":True})
        self.assertEqual(await task,{"interrupted":True})
        self.assertEqual(len(self.calls),1)
