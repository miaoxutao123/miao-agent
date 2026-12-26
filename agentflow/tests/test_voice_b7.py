"""No local microphone, file picker, cloud backend, speaker or real credentials."""
import asyncio
from base64 import b64encode
from io import BytesIO
import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
import wave

import httpx

from miao.voice_b7 import VoiceSession
from miao.clients import GatewayFailure


def wave_sample(seconds=1):
    out=BytesIO()
    with wave.open(out,"wb") as audio:
        audio.setparams((1,2,16000,0,"NONE",""))
        audio.writeframes(bytes(32000*seconds))
    return b64encode(out.getvalue()).decode()


class SpeechTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.voice=VoiceSession()
        self.started=asyncio.Event()
        self.calls=[]
        async def serve(req):
            self.assertEqual(req.headers["X-Miao-Local-Only"],"1")
            obj=json.loads(req.content)
            self.assertEqual(obj["project_id"],"demo")
            self.calls.append(req.url.path)
            if obj.get("text")=="long":
                self.started.set()
                await asyncio.Future()
            if obj.get("text")=="unsupported":
                return httpx.Response(502)
            return httpx.Response(200,json={"request_id":obj["request_id"],"wav":wave_sample(),
                    "segments":[{"text":"合成内容","confidence":.4,"duration_ms":1000}]})
        client=httpx.AsyncClient(base_url="http://127.0.0.1:1",transport=httpx.MockTransport(serve))
        self.addAsyncCleanup(client.aclose)
        self.gateway=SimpleNamespace(http=client,project="demo")

    async def call(self,**data):
        return await self.voice.request(data,self.gateway,None)

    async def test_only_selected_data(self):
        audio=await self.call(action="speak",text="你好")
        self.assertEqual(audio["duration_ms"],1000)
        result=await self.call(action="transcribe",wav=audio["wav"])
        self.assertEqual(result["text"],"合成内容")
        self.assertEqual(self.calls,["/v1/audio/speech","/v1/audio/transcriptions"])

    async def test_explicit_models_and_speed(self):
        await self.call(action="transcribe",wav=wave_sample(),model="sensevoice-small")
        await self.call(action="speak",text="你好",rate=2)
        for request in [dict(action="speak",text="你好",rate=r) for r in (-4,4,True)] + [
            dict(action="transcribe",wav=wave_sample(),model="cloud"),
            dict(action="transcribe",wav=wave_sample(),rate=2),
            dict(action="speak",text="你好",model="sensevoice-small")]:
            with self.assertRaises(ValueError):
                await self.call(**request)
        self.assertEqual(len(self.calls),2)

    async def test_interrupt_one_operation(self):
        token="a"*32
        task=asyncio.create_task(self.call(action="speak",text="long",token=token))
        await asyncio.wait_for(self.started.wait(),3)
        self.assertFalse((await self.call(action="interrupt",token="b"*32))["interrupted"])
        with self.assertRaises(ValueError):
            await self.call(action="speak",text="duplicate",token=token)
        self.assertTrue((await self.call(action="interrupt",token=token))["interrupted"])
        self.assertEqual(await asyncio.wait_for(task,3),{"interrupted":True})
        self.assertFalse(self.voice.active)
        self.assertFalse((await self.call(action="interrupt",token=token))["interrupted"])

    async def test_limits_before_request(self):
        for invalid in [dict(action="speak",text="{{secret:TEST}}"),dict(action="speak",text="x"*321),
                        dict(action="speak",text="ok",allow_cloud=True),dict(action="interrupt"),
                        dict(action="transcribe",wav=wave_sample(31)),dict(action="transcribe",wav="bad"),
                        dict(action="transcribe",wav="YWJj"),dict(action="transcribe",wav="",asset_id="demo")]:
            with self.assertRaises(ValueError):
                await self.call(**invalid)
        self.assertEqual(self.calls,[])

    async def test_failure_no_replay(self):
        with self.assertRaises(GatewayFailure):
            await self.call(action="speak",text="unsupported")
        self.assertEqual(len(self.calls),1)
