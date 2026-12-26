"""Offline Textual tests. No sound devices, Windows voices or cloud services."""
from base64 import b64encode
from hashlib import sha256
from io import BytesIO
import json
import unittest
import wave

import httpx

from miao.tui import MiaoApp
from miao.tui_views import Details, Picker
from miao.tui_voice import SpeechText, voice
from test_tui import command, response, until


class VoiceTerminal(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        data = BytesIO()
        with wave.open(data, "wb") as wav:
            wav.setparams((1,2,16000,1600,"NONE",""))
            wav.writeframes(bytes(3200))
        raw = data.getvalue()
        self.wav = b64encode(raw).decode()
        self.ident = "media_"+sha256(raw).hexdigest()
        sample = dict(id=self.ident,mime="audio/wav",size=len(raw),label="本机样本",
                      preview=dict(duration_ms=100,bits=16,channels=1,sample_rate=16000))
        self.assets = [sample, sample | {"size":5000000}, sample | {"mime":"video/mp4"}]
        self.actions = []
        self.enabled = True
        self.sense = False
        self.sensitive = self.uncertain = False
        self.app = MiaoApp("fixture", session="test", transport=httpx.MockTransport(self.handle))

    def handle(self, req):
        path=req.url.path[4:]
        if path=="workspace":
            return response({"workspace":"D:/Synthetic"})
        if path in ("tools","skills","sessions"):
            return response([])
        if path=="model-capabilities":
            ops={op:{"available":self.enabled} for op in ("tts","asr")}
            if self.sense:
                ops["asr"]["models"]={"windows-dictation":["audio"],"sensevoice-small":["audio"]}
            return response({"operations":ops})
        if path=="variables/inspect":
            return response({"matches":[{}] if self.sensitive else []})
        if path=="media" and req.method=="GET":
            return response(dict(assets=self.assets))
        body=json.loads(req.content)
        self.actions.append((path,body))
        if path=="voice" and body["action"]=="transcribe":
            segment=dict(text="示例 [red] 不执行",duration_ms=84,confidence=.91)
            if self.sense:
                segment["confidence"]=None
            return response(dict(text=segment["text"],segments=[segment],duration_ms=100,elapsed_ms=74))
        if path=="voice" and body["action"]=="speak":
            return response(dict(wav=self.wav,duration_ms=100))
        if path=="media" and body["action"]=="import":
            if self.uncertain:
                return response({"error":"receipt unavailable"},503)
            return response(dict(assets=self.assets))
        self.fail(path)

    async def select(self,pilot,label):
        await until(lambda:self.app.workspace)
        await command(self.app,pilot,"本机语音")
        await until(lambda:isinstance(self.app.screen,Picker) and self.app.screen.heading.startswith("本机语音"))
        self.app.screen.query_one("#search").value=label
        await pilot.pause()
        await pilot.press("enter")

    async def wait_for(self,title):
        await until(lambda:isinstance(self.app.screen,Details) and self.app.screen.heading==title)

    async def test_transcribe_selected_asset_once_and_show_only(self):
        app=self.app
        async with app.run_test(size=(88,26)) as pilot:
            await self.select(pilot,"转写")
            await until(lambda:isinstance(app.screen,Picker) and "选择本机 WAV" in app.screen.heading)
            self.assertEqual(len(app.screen.rows),1)
            await pilot.press("enter")
            await self.wait_for("核对转写素材")
            self.assertEqual(self.actions,[])
            await pilot.pause()
            await pilot.click("#confirm")
            await self.wait_for("本机转写结果")
            self.assertIn("91%",str(app.screen.content))
            self.assertIn("示例 [red] 不执行",str(app.screen.content))
            self.assertEqual(app.prompt.text,"")
            self.assertEqual(self.actions,[("voice",dict(action="transcribe",language="zh-CN",asset_id=self.ident))])

    async def enter_text(self,pilot):
        await self.select(pilot,"合成并保存 WAV  ·  美式英语")
        await until(lambda:isinstance(self.app.screen,SpeechText))
        self.app.screen.query_one("#speech-text").value="test"
        await pilot.press("enter")

    async def test_confirm_speech_saves_one_wave(self):
        app=self.app
        async with app.run_test(size=(86,25)) as pilot:
            await self.enter_text(pilot)
            await self.wait_for("核对语音内容")
            self.assertEqual(self.actions,[])
            await pilot.pause()
            await pilot.click("#confirm")
            await self.wait_for("已保存 WAV 素材")
            self.assertIn(self.ident,str(app.screen.content))
            self.assertEqual(self.actions,[("voice",dict(action="speak",text="test",language="en-US")),
                                         ("media",dict(action="import",data_base64=self.wav))])

    async def test_sensevoice_select_no_confidence(self):
        self.sense=True
        async with self.app.run_test(size=(92,28)) as pilot:
            await self.select(pilot,"SenseVoice")
            await until(lambda:isinstance(self.app.screen,Picker) and "选择本机 WAV" in self.app.screen.heading)
            await pilot.press("enter")
            await self.wait_for("核对转写素材")
            await pilot.pause()
            await pilot.click("#confirm")
            await self.wait_for("本机转写结果")
            self.assertEqual(self.actions[0][1]["model"],"sensevoice-small")
            self.assertNotIn("置信度",str(self.app.screen.content))
            self.assertIn("74 ms",str(self.app.screen.content))

    async def test_explicit_speed(self):
        async with self.app.run_test(size=(92,28)) as pilot:
            await self.select(pilot,"合成并保存 WAV")
            await until(lambda:isinstance(self.app.screen,SpeechText))
            self.app.screen.query_one("#speech-rate").value=-2
            self.app.screen.query_one("#speech-text").value="你好"
            await pilot.press("enter")
            await self.wait_for("核对语音内容")
            await pilot.pause()
            await pilot.click("#confirm")
            await self.wait_for("已保存 WAV 素材")
            self.assertEqual(self.actions[0][1]["rate"],-2)

    async def test_no_resend_after_uncertain_receipt(self):
        self.uncertain=True
        app=self.app
        async with app.run_test(size=(86,25)) as pilot:
            await self.enter_text(pilot)
            await self.wait_for("核对语音内容")
            await pilot.pause()
            await pilot.click("#confirm")
            await pilot.pause()
            self.assertEqual([m[1]["action"] for m in self.actions],["speak","import"])

    async def test_cancel_sensitive_and_disabled_never_dispatch(self):
        app=self.app
        async with app.run_test(size=(86,25)) as pilot:
            await self.enter_text(pilot)
            await self.wait_for("核对语音内容")
            await pilot.press("escape")
            self.sensitive=True
            await self.enter_text(pilot)
            await pilot.pause()
            self.enabled=False
            app.run_worker(voice(app))
            await self.wait_for("本机语音未启用")
            self.assertEqual(self.actions,[])
