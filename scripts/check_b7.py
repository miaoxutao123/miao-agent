"""Private synthetic project. Test speech, source lifecycles and native asset retrieval."""
import argparse
import base64
import hashlib
import json
import secrets
import tempfile
from pathlib import Path

from demo import fetch,port
from features_b7 import configure,flags
from local import services,single_owner,STRATA
from vector_b6_check import sample


def voice(api):
    prompt="今天的天气很好。"
    result=api("voice",dict(action="speak",text=prompt))
    audio=result["wav"]
    reply=api("voice",dict(action="transcribe",wav=audio))
    assert reply["text"].strip()
    asset="media_"+hashlib.sha256(base64.b64decode(audio)).hexdigest()
    api("media",dict(action="import",data_base64=audio))
    again=api("voice",dict(action="transcribe",asset_id=asset))
    assert again["text"]==reply["text"]
    return {"input":prompt,"transcript":reply["text"],"match":reply["text"].strip("。 ")==prompt.rstrip("。"),
            "segments":reply["segments"],"duration_ms":result["duration_ms"],"media_verified":True}


def knowledge(api,mm,poster,lake):
    def vectors(action,**kw):
        return api("vectors",dict(action=action,**kw))
    facts=["第%d页。"%i+"夏季农场周报记录了气温和湿度。"*20 for i in range(1,101)]
    facts[62]="天文台深蓝望远镜的保管人是沈青，设备编号为 LUNAR-442。"
    facts[96]="旧设备已归还。"
    opts=dict(id="synthetic",title="合成台账",metadata={"cycle":"beta7"},pages=facts)
    original=vectors("index_document",**opts)
    hit=vectors("search",query="谁保管天文台的深蓝望远镜？",metadata={"cycle":"beta7"},rerank=True)["hits"][0]
    assert hit["source"]["page"]==63 and "沈青" in hit["text"]
    picked=vectors("read_source",source_id=original["source_id"],offset=hit["source"]["index"]-1,limit=1)
    assert picked["items"][0]["text"]==hit["text"]
    facts[62]=facts[62].replace("沈青","何明")
    del facts[-8:]
    updated=vectors("index_document",**opts)
    assert updated["embedded"]==1 and updated["reused"]==91 and updated["indexed"]==92
    result=vectors("search",source_id=original["source_id"],query="谁保管深蓝望远镜？")
    assert "何明" in result["hits"][0]["text"] and all("沈青" not in item["text"] for item in result["hits"])
    assert vectors("sources")["sources"][0]["entries"]==92
    deleted=vectors("delete_source",source_id=original["source_id"],model=original["model"])
    assert deleted["deleted"]==92 and not vectors("sources")["total"]
    report=dict(dimensions=original["dimensions"],initial=original["indexed"],top_page=63,
                reused=updated["reused"],changed=updated["embedded"],deleted=deleted["deleted"])
    if mm:
        ids=[]
        for k in ("image","audio","video"):
            raw=sample(k)[k+"_url"].split(",")[1]
            api("media",dict(action="import",data_base64=raw))
            ids.append("media_"+hashlib.sha256(base64.b64decode(raw)).hexdigest())
        add=vectors("index_assets",asset_ids=ids)
        report["asset_count"]=add["indexed"]
        assert vectors("index_assets",asset_ids=ids)["reused"]==3
        hits=vectors("search",query={"asset_id":ids[1]},hybrid=False)["hits"]
        assert hits[0]["source"]["asset_id"]==ids[1] and hits[0]["cosine"]>.999
        assert len(vectors("sources")["sources"])==3
        report["audio_self"]=hits[0]["cosine"]
        if poster:
            raw=poster.read_bytes()
            asset="media_"+hashlib.sha256(raw).hexdigest()
            api("media",dict(action="import",data_base64=base64.b64encode(raw).decode()))
            vectors("index_assets",asset_ids=[asset])
            choices=vectors("search",query="a white paper cat and an orange paper airplane",hybrid=False,modalities=["image"])["hits"]
            report["poster_first"]=choices[0]["source"]["asset_id"]==asset
            report["image_scores"]=[h["cosine"] for h in choices]
            if lake:
                raw=lake.read_bytes()
                second="media_"+hashlib.sha256(raw).hexdigest()
                api("media",dict(action="import",data_base64=base64.b64encode(raw).decode()))
                vectors("index_assets",asset_ids=[second])
                report["photo_queries"]=[]
                for expected,description in [(asset,"窗前有一只橘猫和几本书"),(second,"湖面倒映着远处的雪山"),
                        (asset,"a sleeping kitten on a window sill with books"),(second,"a misty lake surrounded by mountains")]:
                    hits=vectors("search",query=description,hybrid=False,modalities=["image"])["hits"]
                    assert len(hits)==3
                    report["photo_queries"].append(dict(query=description,expected=expected,
                        ids=[h["source"]["asset_id"] for h in hits],scores=[h["cosine"] for h in hits]))
    return report


def run(args):
    cfg=json.loads(STRATA.read_bytes())
    with tempfile.TemporaryDirectory(prefix="miao-b7-") as tmp, configure(cfg,args):
        root=Path(tmp)
        work,state=root/"work",root/"state"
        work.mkdir()
        state.mkdir()
        gw,ag=port(),port()
        while gw==ag:ag=port()
        cfg["listen"]="127.0.0.1:"+str(gw)
        config=state/"launch.json"
        config.write_text(json.dumps(cfg),encoding="utf8")
        owner=secrets.token_urlsafe(32)
        with single_owner(state), services(work,state,config,cfg,owner,port=ag,strata=True):
            def api(route,data=None):
                return fetch(f"http://127.0.0.1:{ag}/v1/"+route,owner,data,timeout=180)
            result={"schema":"miao.project.b7"}
            assert set(api("models"))=={"qwen4"}
            if not args.skip_voice:
                result["voice"]=voice(api)
                print("Speech match:",result["voice"]["match"],flush=True)
            if args.cpu_python:
                result["knowledge"]=knowledge(api,args.multimodal,args.poster,args.lake)
                print("Knowledge:",result["knowledge"],flush=True)
            with args.output.open("x",encoding="utf8") as out:
                json.dump(result,out,indent=2,ensure_ascii=False)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    flags(p)
    p.set_defaults(config=None,offline=False,cloud=False)
    p.add_argument("--lake",type=Path,help="optional second local photo, used only with --poster")
    p.add_argument("--poster",type=Path,help="explicit local-only comparison image")
    p.add_argument("--skip-voice",action="store_true")
    p.add_argument("--output",type=Path,required=True)
    opts=p.parse_args()
    if opts.pie or not __debug__ or opts.output.exists() or (opts.skip_voice and not opts.cpu_python):
        p.error("use a fresh path, local models and Python assertions")
    run(opts)
