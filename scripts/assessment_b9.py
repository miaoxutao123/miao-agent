"""Verify evidence data only. No model calls, office macros or application launches."""
from argparse import ArgumentParser
import json
from pathlib import Path
from zipfile import ZipFile
import wave

from kicad_panel_b9 import digest, read_chain, validate
from voice_check_b8 import distance,normalize


def require(ok):
    if not ok:
        raise ValueError("inconsistent Beta 9 receipt")


def scores(rows):
    yes=[v for v in rows if v["expected"]]
    no=[v for v in rows if not v["expected"]]
    return dict(positive=len(yes),first=sum(v["keys"][:1]==[v["expected"]] for v in yes),
                only_expected=sum(v["keys"]==[v["expected"]] for v in yes),
                negative=len(no),false_recall=sum(bool(v["keys"]) for v in no))


def assess(folder):
    def read(name):return json.loads((folder/(name+".json")).read_bytes())
    office,browser,solid,kicad=map(read,["office","browser","engineering","kicad"])
    require(office["sha256"]==digest(folder/"Panel.vsdx"))
    with ZipFile(folder/"Panel.vsdx") as z:
        require(z.testzip() is None and "visio/pages/page1.xml" in z.namelist())
    for checks in (kicad["sha256"],kicad["input_sha256"],solid["sha256"]):
        for name,value in checks.items():
            require(Path(name).name==name and name not in (".","..") and "/" not in name and "\\" not in name)
            path=folder/name
            require(path.resolve().parent==folder.resolve() and digest(path)==value)
    measured=validate(folder,kicad["version"],read_chain(folder))
    # Convert the point tuples to the arrays used by the saved JSON document.
    require(all(kicad[k]==v for k,v in json.loads(json.dumps(measured)).items()))
    out=dict(schema="miao.replay.b9",code=office["code"],applications=[office["model"],browser["app"],solid["app"],kicad["app"]])
    require(browser["model"]=="qwen4" and browser["receipt"]["status"]=="completed")
    require([v["action"] for v in browser["steps"]]==["fill","preview"])
    require(browser["proof"]["new_ticket"] and browser["proof"]["stale_blocked"])
    require([(x["id"],x["state"],x["after"]) for x in browser["receipt"]["results"]]==
            [(browser["steps"][0]["id"],"verified","filled"),(browser["steps"][1]["id"],"verified","visible")])
    guards=read("guards")
    require({r["case"]:(r["status"],r["preview_invocations"]) for r in guards}==
            {"interrupt":("stopped",0),"reflow":("stale",0),"already":("stale",0),"wrong":("uncertain",1)})
    require(len(guards)==4 and all(r["replay"]=="stale" for r in guards))
    out.update(guards=len(guards),extents=kicad["extents_mm"],holes=kicad["npth_count"],step_holes=kicad["step_cylinders"])
    for tag in ("quality","holdout"):
        pair=[read(tag+suffix) for suffix in ("-first","-final")]
        require(pair[0]["benchmark_sha256"]==pair[1]["benchmark_sha256"])
        require([(r["query"],r["expected"]) for r in pair[0]["rows"]]==[(r["query"],r["expected"]) for r in pair[1]["rows"]])
        out[tag]=[scores(r["rows"]) for r in pair]
        for count,record in zip(out[tag],pair):
            require(all(record["metric"][k]==v for k,v in count.items()))
    learn=read("learning")
    require(all(learn[k] for k in ("passed","paused_wrong","vote_idempotent","restart","stale_refs_rejected","lesson_reused","history_removed")))
    require(len(learn["turns"])==5 and all(t["found"] and any(ref["label"] in t["citations"] for ref in t["sources"])
                for t in learn["turns"][1:]))
    active,corrected,initial=learn["versions"]
    require(initial["sha256"]==active["sha256"]!=corrected["sha256"] and active["restored_from"]==initial["revision"])
    require(active["revision"]>corrected["revision"]>initial["revision"] and initial["wrong"]==1 and not active["wrong"])
    out["learning"]={"queries":4,"versions":len(learn["versions"]),"old_ref_blocked":learn["stale_refs_rejected"]}
    team=read("team")
    require(team["proxy"]=="http://127.0.0.1:10808" and team["passed"])
    for lane,model in [("design","gpt-6.2-sol"),("read","qwen4"),("examples","k3.2-flash"),("review","gpt-6.1-terra")]:
        require(team[lane]["model"]==model and team[lane]["via_proxy"]==model.startswith("gpt-"))
    require(team["read"]["values"]==team["design"]["values"]==team["measurement"]==office["mm"])
    require(team["review"]["values"]==[int(r==office["mm"]) for r in team["variants"]]==[0,1,1,0])
    out["reviewed"]=len(team["variants"])
    art=read("creation")
    require(art["jobs"]==0 and art["budget"]["limit"]==0 and len({v["prompt"] for v in art["variants"]})==2)
    out["drafts"]=sum(all(s in v["prompt"] for s in ("猫","纸飞机")) for v in art["variants"])
    voice=read("voice")
    require(voice["tts"]["model"]=="gemini-3.8-flash-tts" and voice["asr"]["model"]=="gemini-3.5-transcribe")
    require(voice["tts"]["sha256"]==digest(folder/"voice.wav"))
    with wave.open(str(folder/"voice.wav"),"rb") as w:
        require(w.getnchannels()==1 and w.getsampwidth()==2 and w.getframerate()==24000)
        out["speech_ms"]=round(w.getnframes()*1000/w.getframerate())
    out["speech_edits"]=distance(normalize(voice["input"]),normalize(voice["asr"]["text"]))
    require(out["speech_ms"]==voice["tts"]["duration_ms"] and out["speech_edits"]==voice["asr"]["edits"]==0)
    vectors=read("embedding")
    require(vectors["indexed"]["model"]=="embed-google" and vectors["indexed"]["dimensions"]==3072)
    require(vectors["cached"]==8 and vectors["combo"]["score"]>.999 and vectors["deleted"]==1)
    out["pairs"]={k:sum(r["top"]==r["expected"] for r in vectors["paired_queries"] if r["kind"]==k)
                  for k in ("image","audio","video")}
    require(sum(out["pairs"].values())==vectors["correct"] and len(vectors["paired_queries"])==6)
    return out


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("--folder",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    result=assess(a.folder)
    with a.output.open("x",encoding="utf8") as out:json.dump(result,out,ensure_ascii=False,indent=2)
    print("PASS",result["code"],"dimensions, evidence, version history, audio and ranking")
