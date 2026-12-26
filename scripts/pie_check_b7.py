"""One explicitly authorized image, then index that asset through Gemini. No automatic retries."""
import argparse
import base64
import hashlib
import json
import secrets
from pathlib import Path
from time import sleep, monotonic
from types import SimpleNamespace

from demo import ROOT, fetch, port
from features_b7 import configure
from local import STRATA, services, single_owner

PROMPT=("Create an original square editorial illustration. A single ivory origami cat with small black dot eyes "
        "sits on a deep teal desk looking up at one bright tangerine paper airplane flying above it. "
        "Layered cut-paper geometry, warm side light, visible paper grain, long soft shadows, clean composition. "
        "The cat and airplane are the two clear focal points. No lettering or logos.")


def check(api, out, model, image_only, landscape=False):
    prompt=("A minimal graphic poster. One white folded paper cat with black eyes and an orange paper airplane, "
            "centered on a mint background. Matte paper collage. No text." if model=="grok-imagine-image-lite" else PROMPT)
    if landscape:
        prompt="Photograph of a single red sailboat floating on a blue alpine lake, snow-covered mountains behind it, daytime, clear sky."
    path=out/"image.json"
    if path.exists():
        report=json.loads(path.read_bytes())
        if report["model"]!=model or report["prompt"]!=prompt:
            raise SystemExit("choose the original model to resume")
    else:
        report=dict(schema="miao.image.b7",model=model,request=secrets.token_hex(16),prompt=prompt)
    def record(**values):
        report.update(values)
        path.write_text(json.dumps(report,indent=2),encoding="utf8")
    rid=report["request"]
    options=dict(action="submit",adapter="pie-image.v1",allow_cloud=True,model=model,request_id=rid,prompt=prompt)
    listing=api("media")
    assert any(model in entry.get("models",[]) for entry in listing["adapters"])
    if not path.exists():
        record(submitted=True)
        ack=api("media",options)
        assert ack["submitted_id"]==rid
    start=monotonic()
    while True:
        job=next((item for item in api("media")["jobs"] if item["id"]==rid),None)
        if not job:
            raise SystemExit("unknown submission. No replay.")
        if job["state"] not in ("queued","running") or monotonic()-start>325:
            break
        sleep(2)
    record(status=job["state"],error=job.get("error"))
    print("image",job["state"],job.get("error"),flush=True)
    if job["state"]!="completed":
        raise SystemExit("No image returned. No replay.")
    asset=job["output"]
    data=api("media",{"action":"preview","id":asset})
    export=api("media",{"action":"download","id":asset})
    assert data==export and data["mime"] in ("image/png","image/jpeg")
    raw=base64.b64decode(data["data_url"].split(",")[1],validate=True)
    digest=hashlib.sha256(raw).hexdigest()
    assert asset=="media_"+digest
    filename=("lake." if landscape else "origami.")+data["mime"].split("/")[1]
    (out/filename).write_bytes(raw)
    record(file=filename,sha256=digest,bytes=len(raw),preview_matches=True)
    if not report.get("duplicate_reused"):
        again=api("media",options)
        assert again["submitted_id"]==rid and sum(j["id"]==rid for j in again["jobs"])==1
        record(duplicate_reused=True)
    print("PASS preview, download and deduplication",flush=True)
    if image_only or report.get("passed"):
        return
    opts={"model":"embed-gemini","allow_cloud":True}
    from vector_b6_check import sample
    other=sample("image",alternate=True)["image_url"].split(",")[1]
    api("media",{"action":"import","data_base64":other})
    other_id="media_"+hashlib.sha256(base64.b64decode(other)).hexdigest()
    request=dict(action="index_assets",asset_ids=[other_id,asset],**opts)
    indexed=api("vectors",request)
    cached=api("vectors",request)
    assert indexed["dimensions"]==3072 and cached["reused"]==2
    resp=api("vectors",dict(action="search",query="a sailboat on a mountain lake" if landscape else "a paper cat and an orange paper airplane",modalities=["image"],
                            hybrid=False,**opts))
    hits=resp["hits"]
    assert len(hits)==2
    record(cached=cached["reused"],dimensions=indexed["dimensions"],cosines=[h["cosine"] for h in hits],
           top=hits[0]["id"],matched=hits[0]["source"]["asset_id"]==asset)
    assert report["matched"]
    record(passed=True)
    print("PASS Gemini retrieval",flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--live",action="store_true",required=True)
    p.add_argument("--model",choices=["gpt-image-2.5","gpt-image-2.6","grok-imagine-image-lite"],default="gpt-image-2.6")
    p.add_argument("--landscape",action="store_true",help="independent synthetic lake and sailboat fixture")
    p.add_argument("--image-only",action="store_true",help="stop after generation and duplicate checks")
    p.add_argument("--folder",type=Path,required=True)
    args=p.parse_args()
    if not __debug__:p.error("requires Python assertions")
    out=args.folder.resolve()
    work,state=out/"work",out/"state"
    work.mkdir(exist_ok=True,parents=True)
    state.mkdir(exist_ok=True)
    owner=secrets.token_urlsafe(32)
    cfg=json.loads(STRATA.read_bytes())
    flags=SimpleNamespace(config=None,offline=False,cloud=False,pie=True,cpu_python=None,multimodal=False,deps=None)
    ag,gw=port(),port()
    while ag==gw: ag=port()
    cfg["listen"]=f"127.0.0.1:{gw}"
    with single_owner(state), configure(cfg,flags):
        config=state/"launch.json"
        config.write_text(json.dumps(cfg),encoding="utf8")
        with services(work,state,config,cfg,owner,port=ag,strata=True):
            check(lambda name,data=None:fetch(f"http://127.0.0.1:{ag}/v1/"+name,owner,data,timeout=150),out,args.model,args.image_only,args.landscape)
