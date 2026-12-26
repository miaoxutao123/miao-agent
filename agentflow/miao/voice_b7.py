"""Owner-only, ephemeral audio. Never execute transcripts or attach them to a run."""
import asyncio
import base64
import re
import io
import secrets
import wave

from .variables import detect
from .clients import GatewayFailure

GEM_TTS="gemini-3.8-flash-tts"
GEM_ASR="gemini-3.5-transcribe"
VOICES=("Kore","Puck","Aoede","Orus")


def pcm(raw, seconds):
    try:
        with wave.open(io.BytesIO(raw),"rb") as wav:
            rate,n=wav.getframerate(),wav.getnframes()
            if not (8000<=rate<=48000 and 0<n<=seconds*rate and wav.getsampwidth()==2
                    and wav.getnchannels() in (1,2) and len(wav.readframes(n))==n*2*wav.getnchannels()):
                raise ValueError("invalid PCM")
            return round(n*1000/rate)
    except (wave.Error, EOFError) as exc:
        raise ValueError("invalid wave") from exc


class VoiceSession:
    def __init__(self):
        self.active={}

    async def request(self,data,gateway,media):
        data=dict(data)
        token=data.pop("token", None)
        if token is None:
            return await handle(data,gateway,media)
        if not isinstance(token,str) or not re.fullmatch("[0-9a-f]{32}",token):
            raise ValueError("invalid voice token")
        if data=={"action":"interrupt"}:
            current=self.active.get(token)
            return {"interrupted":bool(current and current.cancel())}
        if token in self.active:
            raise ValueError("already active")
        task=self.active[token]=asyncio.create_task(handle(data,gateway,media))
        try:
            return await task
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise
            return {"interrupted":True}
        finally:
            del self.active[token]


async def handle(data,gateway,media):
    language=data.get("language","zh-CN")
    if language not in ("zh-CN","en-US"):
        raise ValueError("unsupported language")
    model=data.get("model")
    cloud=model in (GEM_TTS,GEM_ASR)
    if cloud:
        if data.get("allow_cloud") is not True:
            raise ValueError("one-time cloud permission required")
        data={k:v for k,v in data.items() if k!="allow_cloud"}
    rid=secrets.token_hex(16)
    request={"project_id":gateway.project,"request_id":rid,"language":language}
    if data.get("action")=="speak":
        rate=data.get("rate",0)
        if type(rate) is not int or not -3<=rate<=3:
            raise ValueError("invalid speech rate")
        if rate:
            request["rate"]=rate
        if cloud:
            voice=data.get("voice","Kore")
            if model!=GEM_TTS or voice not in VOICES or rate:
                raise ValueError("invalid cloud synthesizer")
            request.update(model=model,voice=voice)
        if data.keys()-{"action","language","text","rate"}-({"model","voice"} if cloud else set()):
            raise ValueError("invalid speech input")
        text=data.get("text")
        if not isinstance(text,str) or not text.strip() or len(text)>320 or detect(text) or "{{secret:" in text:
            raise ValueError("invalid speech text")
        request["text"]=text
        route="speech"
    elif data.get("action")=="transcribe":
        if "model" in data:
            if data["model"] not in ("windows-dictation","sensevoice-small",GEM_ASR):
                raise ValueError("unknown local recognizer")
            request["model"]=data["model"]
        if data.keys()-{"action","language","wav","asset_id","model"} or ("wav" in data)==("asset_id" in data):
            raise ValueError("select a single source")
        if "asset_id" in data:
            if not isinstance(data["asset_id"],str):
                raise ValueError("invalid asset")
            mime,raw=await media.embedding_asset(data["asset_id"])
            if mime!="audio/wav":
                raise ValueError("WAV required")
        else:
            if not isinstance(data["wav"],str):
                raise ValueError("invalid WAV")
            raw=base64.b64decode(data["wav"],validate=True)
        if len(raw)>4*1024*1024:
            raise ValueError("clip too large")
        duration=pcm(raw,30)
        if cloud:
            # Re-encode just PCM. Strip metadata from workspace recordings.
            clean=io.BytesIO()
            with wave.open(io.BytesIO(raw),"rb") as src, wave.open(clean,"wb") as dst:
                dst.setparams(src.getparams())
                dst.writeframes(src.readframes(src.getnframes()))
            raw=clean.getvalue()
        request["wav"]=base64.b64encode(raw).decode()
        route="transcriptions"
    else:
        raise ValueError("unknown speech action")
    headers={"X-Miao-Allow-Cloud":"1"} if cloud else {"X-Miao-Local-Only":"1"}
    res=await gateway.http.post("/v1/audio/"+route,json=request,headers=headers,timeout=100 if cloud else 42)
    if res.status_code!=200:
        if cloud:
            reason="cloud_speech_unconfirmed"
            try:
                status=res.json().get("upstream_status")
                if type(status) is int and 400<=status<600:
                    reason=f"gemini_speech_http_{status}"
            except (ValueError,AttributeError):
                pass
            raise GatewayFailure(reason)
        raise GatewayFailure("speech_busy" if res.status_code==429 else "speech_unavailable")
    reply=res.json()
    if not isinstance(reply,dict) or reply.get("request_id")!=rid or cloud and reply.get("model")!=model:
        raise GatewayFailure("invalid_reply")
    details={k:reply[k] for k in ("model","elapsed_ms") if k in reply}
    if route=="speech":
        wave_data=reply["wav"]
        return {**details,"language":language,"wav":wave_data,"duration_ms":pcm(base64.b64decode(wave_data,validate=True),180)}
    segments=reply["segments"]
    return {**details,"language":language,"segments":segments,"text":" ".join(seg["text"] for seg in segments),
            "duration_ms":duration}
