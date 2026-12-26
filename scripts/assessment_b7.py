"""Recompute selected Beta 7 observations from data only. No models, secrets, or network."""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from statistics import median


def require(value):
    if not value:
        raise ValueError("inconsistent Beta 7 observations")


def assess(folder):
    def read(name):
        return json.loads((folder/(name+".json")).read_bytes())
    stats={"schema":"miao.replay.b7"}
    for name,dims in [("local",512),("multimodal",768)]:
        r=read(name)
        k=r["knowledge"]
        require(r["schema"]=="miao.project.b7" and k["dimensions"]==dims)
        require(k["initial"]==100 and k["top_page"]==63 and k["reused"]==91 and k["changed"]==1
                and k["deleted"]==k["changed"]+k["reused"])
        stats[name]={field:k[field] for field in ("dimensions","initial","top_page","reused","changed","deleted")}
    require(k["asset_count"]==3 and k["audio_self"]>.999)
    photos=k["photo_queries"]
    require(len(photos)==4)
    for row in photos:
        require(len(set(row["ids"]))==len(row["scores"])==len(row["ids"])==3 and row["expected"] in row["ids"])
        require(row["scores"]==sorted(row["scores"],reverse=True) and all(-1.00001<=v<=1.00001 for v in row["scores"]))
    stats["top_photo"]=sum(r["ids"][0]==r["expected"] for r in photos)
    voice=read("local")["voice"]
    require(voice["media_verified"] and voice["transcript"]==" ".join(s["text"] for s in voice["segments"]))
    stats["speech_match"]=voice["input"].rstrip("。")==voice["transcript"].rstrip("。")
    native=read("native")
    require(native["buttons"]==100 and native["windows"]==len(native["latency_ms"])==10)
    stats["uia_median_ms"]=median(native["latency_ms"])
    stats["wgc_ms"]=native["wgc_ms"]
    probe=read("perception")
    require(probe["completed"] and len(probe["uia"])==10 and all(probe["uia"].values()))
    require(len(probe["points"])==6 and probe["labels"]["model"]=="qwen4")
    stats["read_labels"]=len(set(probe["labels"]["matched"])&set(probe["uia"]))
    hits=0
    for point in probe["points"]:
        x,y,w,h=point["expected_rect"]
        a,b=point["pixel"]
        hit=x<=a<x+w and y<=b<y+h
        require(point["hit"]==hit and point["model"]=="qwen4")
        hits+=int(hit)
    require(hits==probe["hits"])
    stats["inside"]=hits
    stats["localization_median_ms"]=median(row["ms"] for row in probe["points"])
    stats["outputs"]={}
    fixtures=set()
    for name in ("cat","lake"):
        image,review=read(name),read(name+"-review")
        expected_file="origami.jpeg" if name=="cat" else "lake.jpeg"
        raw=(folder/expected_file).read_bytes()
        require(image["status"]=="completed" and image["duplicate_reused"] and image["preview_matches"])
        require(sha256(raw).hexdigest()==image["sha256"]==review["input"] and len(raw)==image["bytes"])
        require(review["model"]=="qwen4" and review["verdict"] in {"match","mismatch","uncertain"})
        require((review["warning"]=="size_mismatch")==([review["width"],review["height"]]!=[1024,1024]))
        fixtures.add("media_"+image["sha256"])
        stats["outputs"][name]=review["verdict"]
    require({r["expected"] for r in photos}==fixtures)
    stats["unknown"]=[]
    for name in ("image25","image26"):
        r=read(name)
        require(r["status"]=="unknown" and r["error"]=="provider_unconfirmed")
        stats["unknown"].append(r["model"])
    team=read("team")
    require(team["fixture"]==read("cat")["sha256"])
    for lane,model in [("observer","qwen4"),("examples","k3.2-flash"),("design","gpt-6.2-sol"),("review","gpt-6.1-terra")]:
        require(team[lane]["model"]==model and team[lane]["via_proxy"]==model.startswith("gpt-"))
    seen,wanted=team["observer"]["values"],team["design"]["values"]
    require(seen==[1,0,0,1,1] and wanted==[1,1,1,0,0])
    missing=[int(a and not b) for a,b in zip(wanted,seen)]
    require(team["examples"]["values"]==missing and team["review"]["values"]==[1,int(not any(missing))])
    stats["team_missing"]=sum(missing)
    return stats


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("--folder",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    args=p.parse_args()
    result=assess(args.folder)
    with args.output.open("x",encoding="utf8") as stream:
        json.dump(result,stream,ensure_ascii=False,indent=2)
    print("PASS data consistency. Photos ranked first:",result["top_photo"],"of 4. Semantic checks:",result["outputs"])
