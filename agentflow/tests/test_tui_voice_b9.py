"""Terminal voice consent fixtures. Simulated daemon, synthetic WAV only."""
import unittest

from textual.widgets import Select
from miao.tui_views import Picker
from miao.tui_voice import SpeechText
from miao.voice_b7 import GEM_ASR,GEM_TTS
from test_tui import until, response
import test_tui_voice_b7 as legacy


class ConsentTerminal(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.suite=legacy.VoiceTerminal("test_confirm_speech_saves_one_wave")
        original=self.suite.handle
        def fixture(req):
            if req.url.path.endswith("/model-capabilities"):
                return response({"operations":{
                    "asr":{"available":True,"models":{GEM_ASR:["audio"],"windows-dictation":["audio"]}},
                    "tts":{"available":True,"models":{GEM_TTS:["text"],"windows-speech":["text"]}}
                }})
            return original(req)
        self.suite.handle=fixture
        self.suite.setUp()

    async def test_cloud_speech_confirmation(self):
        f=self.suite
        async with f.app.run_test(size=(102,30)) as pilot:
            await f.select(pilot,"云端  ·  合成并保存 WAV  ·  普通话")
            await until(lambda:isinstance(f.app.screen,SpeechText))
            f.app.screen.query_one("#speech-voice",Select).value="Aoede"
            f.app.screen.query_one("#speech-text").value="今天是好天气"
            await pilot.press("enter")
            await f.wait_for("核对语音内容")
            self.assertIn("Google",str(f.app.screen.content))
            self.assertEqual(f.actions,[])
            await pilot.pause()
            await pilot.click("#confirm")
            await f.wait_for("已保存 WAV 素材")
            self.assertEqual(f.actions[0][1],dict(action="speak",text="今天是好天气",
                    language="zh-CN",model=GEM_TTS,voice="Aoede",allow_cloud=True))
            self.assertEqual(len(f.actions),2)

    async def test_cloud_transcription_cancel_and_reselect(self):
        f=self.suite
        async with f.app.run_test(size=(102,30)) as pilot:
            for confirm in [False,True]:
                await f.select(pilot,"云端  ·  转写现有 WAV  ·  普通话")
                await until(lambda:isinstance(f.app.screen,Picker) and "WAV" in f.app.screen.heading)
                await pilot.press("enter")
                await f.wait_for("核对转写素材")
                self.assertIn("Google",str(f.app.screen.content))
                self.assertEqual(f.actions,[])
                await pilot.pause()
                if not confirm:await pilot.press("escape")
                else:await pilot.click("#confirm")
            await f.wait_for("Gemini 转写结果")
            self.assertEqual(f.actions,[("voice",dict(action="transcribe",language="zh-CN",
                asset_id=f.ident,allow_cloud=True,model=GEM_ASR))])
