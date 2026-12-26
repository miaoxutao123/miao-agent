"""Explicit, one-shot synthetic Gemini TTS and ASR verification. No physical audio IO."""
import argparse
from base64 import b64decode, b64encode
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import secrets
import tempfile
import wave

from demo import fetch, port
from local import services, single_owner, STRATA
from voice_check_b8 import normalize, distance

TTS="gemini-3.8-flash-tts"
ASR="gemini-3.5-transcribe"
PROMPT="今天的天气很好。"


def test(api,receipt,path):
    ops=api("model-capabilities")["operations"]
    assert TTS in ops["tts"]["models"] and ASR in ops["asr"]["models"]
    if path.exists():
        record=json.loads(path.read_bytes())
        raw=path.with_suffix(".wav").read_bytes()
        if (record["input"]!=PROMPT or record["tts"]["sha256"]!=sha256(raw).hexdigest()
                or record.get("passed") or record["tts"]["model"]!=TTS):
            raise SystemExit("expected matching incomplete synthetic receipt")
        receipt["tts"]=record["tts"]
        receipt["reused_audio"]=True
    else:
        audio=api("voice",dict(action="speak",text=PROMPT,language="zh-CN",model=TTS,allow_cloud=True,voice="Kore"))
        raw=b64decode(audio["wav"],validate=True)
        with wave.open(BytesIO(raw),"rb") as w:
            assert w.getsampwidth()==2 and 0<w.getnframes()<=30*w.getframerate()
            assert audio["model"]==TTS
            receipt["tts"]=dict(model=TTS,rate=w.getframerate(),duration_ms=audio["duration_ms"],
                bytes=len(raw),sha256=sha256(raw).hexdigest(),elapsed_ms=audio.get("elapsed_ms"))
        with path.with_suffix(".wav").open("xb") as f:f.write(raw)
        print("TTS",receipt["tts"],flush=True)
        path.write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding="utf8")
    result=api("voice",dict(action="transcribe",language="zh-CN",model=ASR,allow_cloud=True,wav=b64encode(raw).decode()))
    assert result["model"]==ASR and result["text"]
    edits=distance(normalize(PROMPT),normalize(result["text"]))
    receipt["asr"]=dict(model=ASR,text=result["text"],duration_ms=result["duration_ms"],
                        elapsed_ms=result.get("elapsed_ms"),edits=edits)
    receipt["passed"]=edits==0
    print("ASR",receipt["asr"],flush=True)


def run(path,resume):
    cfg=json.loads(STRATA.read_bytes())
    cfg["gemini_speech"]=True
    if path.suffix!=".json" or (resume and not path.is_file()) or (not resume and (path.exists() or path.with_suffix(".wav").exists())):
        raise SystemExit("provide a fresh JSON path or explicitly resume ASR")
    with tempfile.TemporaryDirectory(prefix="miao-voice9-") as tmp:
        base=Path(tmp)
        work,state=base/"work",base/"state"
        work.mkdir()
        state.mkdir()
        gw,ag=port(),port()
        while gw==ag:ag=port()
        cfg["listen"]=f"127.0.0.1:{gw}"
        config=state/"config.json"
        config.write_text(json.dumps(cfg),encoding="utf8")
        owner=secrets.token_urlsafe(32)
        receipt=dict(schema="miao.speech.b9",input=PROMPT,passed=False)
        with single_owner(state),services(work,state,config,cfg,owner,port=ag):
            test(lambda route,data=None:fetch(f"http://127.0.0.1:{ag}/v1/"+route,owner,data,timeout=115),receipt,path)
            path.write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding="utf8")
        if not receipt["passed"]:raise SystemExit("transcription mismatch")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--live",action="store_true",required=True)
    p.add_argument("--resume-asr",action="store_true",help="explicitly re-submit only the matching local test WAV")
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    if not __debug__:p.error("requires assertions")
    run(a.output,a.resume_asr)
