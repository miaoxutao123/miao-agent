"""Compare two local recognizers on the same explicitly synthesized utterances; no audio device IO."""
import argparse
from base64 import b64encode
from io import BytesIO
import json
from pathlib import Path
import secrets
import statistics
import tempfile
import time
import wave

from demo import ROOT,fetch,port
from local import services,single_owner
from voice_runtime_b8 import configure,flags


PROMPTS=(
    "今天的天气很好。",
    "今天的天气很好。请打开项目知识库。",
    "请打开桌面感知面板。",
    "我想查找雪山和湖泊的照片。",
    "会议改到星期五下午三点。",
    "系统正在处理本地任务。",
)

MODELS=("windows-dictation","sensevoice-small")


def normalize(s):
    return "".join(c for c in s.casefold() if c.isalnum())


def distance(s,t):
    row=list(range(len(t)+1))
    for i,a in enumerate(s,1):
        next_row=[i]
        for j,b in enumerate(t,1):
            next_row.append(min(next_row[-1]+1,row[j]+1,row[j-1]+int(a!=b)))
        row=next_row
    return row[-1]


def summarize(rows):
    summary={}
    total=sum(len(normalize(r["input"])) for r in rows)
    for model in MODELS:
        values=[r[model] for r in rows]
        edits=[distance(normalize(r["input"]),normalize(r[model]["text"])) for r in rows]
        latency=[v["latency_ms"] for v in values]
        summary[model]={"exact":sum(n==0 for n in edits),"edits":sum(edits),"characters":total,
            "cer":round(sum(edits)/total,4),"median_ms":statistics.median(latency)}
    return summary


def check(api):
    catalog=api("model-capabilities")["operations"]
    assert set(catalog["asr"]["models"])==set(MODELS)
    assert catalog["tts"]["available"]
    def voice(action,**fields):
        return api("voice",dict(action=action,language="zh-CN",**fields))
    rows=[]
    for i,prompt in enumerate(PROMPTS):
        spoken=voice("speak",text=prompt)
        row={"input":prompt,"duration_ms":spoken["duration_ms"]}
        for model in MODELS:
            started=time.monotonic()
            result=voice("transcribe",wav=spoken["wav"],model=model)
            latency=round(1000*(time.monotonic()-started))
            assert result["model"]==model
            if model==MODELS[1]:
                assert all(segment["confidence"] is None for segment in result["segments"])
            row[model]={"text":result["text"],"latency_ms":latency,"gateway_ms":result["elapsed_ms"]}
        print("utterance",i+1,*(row[m]["text"] for m in MODELS),flush=True)
        rows.append(row)
    pause=BytesIO()
    with wave.open(pause,"wb") as f:
        f.setparams((1,2,16000,16000,"NONE",""))
        f.writeframes(bytes(32000))
    quiet=voice("transcribe",wav=b64encode(pause.getvalue()).decode())
    assert quiet["model"]==MODELS[1] and not quiet["segments"]
    slow=voice("speak",text=PROMPTS[0],rate=-2)["duration_ms"]
    fast=voice("speak",text=PROMPTS[0],rate=2)["duration_ms"]
    assert slow>rows[0]["duration_ms"]>fast
    return {"schema":"miao.speech.b8","backend":"sherpa-onnx","rows":rows,"summary":summarize(rows),
            "silence_rejected":True,"tts_ms":{"slower":slow,"normal":rows[0]["duration_ms"],"faster":fast}}


def run(args):
    cfg=json.loads((ROOT/"gateway/config.example.json").read_bytes())
    cfg["windows_speech"]=True
    del cfg["models"]["local"]
    with tempfile.TemporaryDirectory(prefix="miao-asr-") as tmp,configure(cfg,args):
        base=Path(tmp)
        work,state=base/"work",base/"state"
        work.mkdir()
        state.mkdir()
        gw,ag=port(),port()
        while gw==ag:
            ag=port()
        cfg["listen"]=f"127.0.0.1:{gw}"
        config=state/"config.json"
        config.write_text(json.dumps(cfg),encoding="utf8")
        owner=secrets.token_urlsafe(32)
        with single_owner(state),services(work,state,config,cfg,owner,port=ag):
            report=check(lambda route,data=None:fetch(f"http://127.0.0.1:{ag}/v1/"+route,owner,data,timeout=50))
            with args.output.open("x",encoding="utf8") as stream:
                json.dump(report,stream,indent=2,ensure_ascii=False)
            print(report["summary"])


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    flags(parser)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    if not args.voice_python or not __debug__ or args.output.exists():
        parser.error("enable assertions and supply --voice-python and a new --output path")
    run(args)
