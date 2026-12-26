"""One owner action per opening. Speech never becomes a chat or tool command."""
from base64 import b64decode
from hashlib import sha256

from rich.text import Text
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, Select, Static

from .voice_b7 import GEM_ASR,GEM_TTS,VOICES
from .tui_views import Details, GOLD, GRAY, MINT, Picker, plain

LANGUAGES = {"zh-CN": "普通话", "en-US": "美式英语"}


class SpeechText(ModalScreen):
    BINDINGS = [("escape", "back", "返回")]
    DEFAULT_CSS = "SpeechText .popup {max-height: 20;}"

    def __init__(self, language, cloud=False):
        super().__init__()
        self.language = language
        self.cloud = cloud

    def compose(self):
        with Vertical(classes="popup"):
            yield Static(("Gemini 3.8 Flash TTS · " if self.cloud else "本机语音合成  ·  ") + LANGUAGES[self.language], classes="heading")
            yield Input(placeholder="输入短文本，按 Enter 核对", id="speech-text")
            if self.cloud:
                yield Select([("音色 · "+name,name) for name in VOICES],allow_blank=False,value=VOICES[0],id="speech-voice")
            else:
                yield Select([("标准语速",0),("舒缓",-2),("较快",2)],allow_blank=False,value=0,id="speech-rate")
            yield Static("最多 320 字，保存为项目内的 WAV 素材。不会自动播放。")

    def on_input_submitted(self, event):
        text = event.value.strip()
        if not 1 <= len(text) <= 320 or plain(text) != text:
            self.app.notify("请提供 1 至 320 字的普通文本。", severity="warning")
            return
        self.dismiss((text,self.query_one(Select).value))

    def action_back(self):
        self.dismiss()


async def _speak(app, language, model=None):
    cloud=model==GEM_TTS
    reply = await app.push_screen_wait(SpeechText(language,cloud))
    if not reply:
        return
    text,rate=reply
    report = await app.request("variables/inspect", {"text":text})
    if not report or report.get("matches") != [] or "{{secret:" in text:
        app.notify("文本未通过敏感信息检查，未合成。", severity="warning")
        return
    info = Text(f"Google Gemini 3.8 Flash TTS · 音色 {rate}\n\n" if cloud else f"Windows  ·  {LANGUAGES[language]}  ·  WAV  ·  语速 {rate:+d}\n\n", MINT)
    info.append(text)
    info.append("\n\n音频将保存在本机项目素材库，不会播放或发送给对话模型。", GOLD)
    if cloud:
        info.append("\n只将以上文字发送给 Google 语音合成一次，可能计费。", GOLD)
    if not await app.push_screen_wait(Details("核对语音内容", info, confirm="允许本次云端合成" if cloud else "合成并保存")):
        return
    request=dict(action="speak",language=language,text=text)
    if cloud:
        request.update(model=GEM_TTS,voice=rate,allow_cloud=True)
    elif rate:
        request["rate"]=rate
    reply = await app.request("voice", request)
    if not reply:
        return
    wav = reply["wav"]
    digest = sha256(b64decode(wav, validate=True)).hexdigest()
    receipt = await app.request("media", dict(action="import", data_base64=wav))
    if not receipt or not any(a["id"] == "media_"+digest for a in receipt["assets"]):
        app.notify("保存未确认，请核对媒体工作台。不会自动重试。", severity="warning")
        return
    info = Text(f"{LANGUAGES[language]}  ·  {reply['duration_ms']/1000:.2f} 秒\n\n", MINT)
    info.append("media_" + digest)
    info.append("\n\n可在媒体工作台预览和导出。相同的音频复用已有素材。", GRAY)
    await app.push_screen_wait(Details("已保存 WAV 素材", info))


async def _transcribe(app, language, model=None):
    media = await app.request("media")
    if not media:
        return
    choices = []
    for asset in media["assets"]:
        if asset["mime"] != "audio/wav" or asset["size"] > 4*1024*1024:
            continue
        p = asset["preview"]
        if (p["duration_ms"] > 30000 or p["bits"] != 16 or p["channels"] not in (1,2)
                or not 8000 <= p["sample_rate"] <= 48000):
            continue
        title = f"{asset['label']}  ·  {p['duration_ms']/1000:.2f} 秒  ·  {p['sample_rate']} Hz"
        choices.append((title, asset))
    if not choices:
        await app.push_screen_wait(Details("暂无可转写素材", Text(
            "请在媒体工作台导入 16 位 PCM WAV。支持单声道或双声道，采样率 8 至 48 kHz，"
            "长度不超过 30 秒，文件不超过 4 MiB。也可先在此处合成短句。")))
        return
    asset = await app.push_screen_wait(Picker("选择本机 WAV  ·  " + LANGUAGES[language], choices))
    if not asset:
        return
    cloud=model==GEM_ASR
    backend="Google Gemini 3.5" if cloud else "SenseVoice" if model=="sensevoice-small" else "Windows"
    info = Text(f"{backend}  ·  {LANGUAGES[language]}\n\n", MINT)
    info.append(plain(asset["label"]) + "\n" + plain(asset["id"]))
    info.append("\n\n只将选定素材的音频发送给 Google 转写一次，可能计费。" if cloud else
                "\n\n只在本机识别，结果仅供查看，不会作为指令执行。", GOLD if cloud else GRAY)
    if not await app.push_screen_wait(Details("核对转写素材", info, confirm="允许本次云转写" if cloud else "转写一次")):
        return
    request=dict(action="transcribe", language=language, asset_id=asset["id"])
    if model:
        request["model"]=model
    if cloud:
        request["allow_cloud"]=True
    reply = await app.request("voice", request)
    if not reply:
        return
    segments = reply["segments"]
    view = Text(f"{LANGUAGES[language]}  ·  {reply['duration_ms']/1000:.2f} 秒  ·  {len(segments)} 段\n", MINT)
    if "elapsed_ms" in reply:
        view.append(f"{backend}  ·  处理耗时 {reply['elapsed_ms']} ms\n", GRAY)
    if not segments:
        view.append("\n未识别到语音。可核对语言和素材内容。", GOLD)
    for index, segment in enumerate(segments, 1):
        quality=f"   置信度 {segment['confidence']:.0%}" if segment.get("confidence") is not None else ""
        view.append(f"\n{index:02d}   {segment['duration_ms']/1000:.2f} 秒{quality}\n", GRAY)
        view.append(plain(segment["text"]) + "\n")
    await app.push_screen_wait(Details("Gemini 转写结果" if cloud else "本机转写结果", view))


async def voice(app):
    caps = await app.request("model-capabilities")
    if not caps:
        return
    rows = []
    for op, name in (("asr", "转写现有 WAV"), ("tts", "合成并保存 WAV")):
        capability=caps["operations"].get(op,{})
        if capability.get("available"):
            models=capability.get("models",{})
            if op=="asr" and "sensevoice-small" in models:
                rows.extend((f"{name}  ·  {label}  ·  SenseVoice", (op,key,"sensevoice-small"))
                            for key,label in LANGUAGES.items())
                if "windows-dictation" in models:
                    rows.extend((f"{name}  ·  {label}  ·  Windows", (op,key,"windows-dictation"))
                                for key,label in LANGUAGES.items())
            elif not models or ("windows-dictation" if op=="asr" else "windows-speech") in models:
                rows.extend((f"{name}  ·  {label}", (op,key,None)) for key,label in LANGUAGES.items())
            remote=GEM_ASR if op=="asr" else GEM_TTS
            if remote in models:
                rows.extend((f"云端  ·  {name}  ·  {label}  ·  {remote}", (op,key,remote))
                            for key,label in LANGUAGES.items())
    if not rows:
        await app.push_screen_wait(Details("本机语音未启用", Text("请在 Windows 网关配置中启用语音，并检查已安装的语音包。")))
        return
    choice = await app.push_screen_wait(Picker("本机语音与可选云服务  ·  选择操作和语言", rows))
    if choice:
        operation, language, model = choice
        if operation == "asr":
            await _transcribe(app, language, model)
        else:
            await _speak(app, language, model)
