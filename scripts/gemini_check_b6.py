"""Explicit opt-in. Send only generated test fixtures to the fixed Gemini embedding relay."""
import argparse
from pathlib import Path


def exercise_cloud(api,alias='embed-gemini'):
    from vector_b6_check import sample
    kinds=("image","audio","video")
    media={k:sample(k) for k in kinds}
    docs=[dict(id=k,**v) for k,v in media.items()]
    docs.extend(dict(id=k+"-alt",**sample(k,alternate=True)) for k in kinds)
    docs.extend([{"id":"red","text":"a solid red square"},{"id":"blue","text":"a solid blue square"}])
    mixed={"text":"A short film with a red square and a steady tone."}
    for item in media.values():
        mixed.update(item)
    opts={"model":alias,"allow_cloud":True}
    out={"schema":"miao.gemini.integration.b6","passed":False}
    initial=api("upsert",items=docs,**opts)
    assert initial["space"]=="gemini-embedding-2" and initial["embedded"]==8 and initial["dimensions"]==3072
    out["indexed"]=initial
    out["cached"]=api("upsert",items=docs,**opts)["reused"]
    assert out["cached"]==8
    print("PASS four input types and cache",flush=True)
    out["paired_queries"]=[]
    for kind in kinds:
        labels=("a steady high pitched electronic beep","static hiss white noise") if kind=="audio" else (
                "a solid red square","a solid blue square")
        for i,caption in enumerate(labels):
            choices=api("search",query=caption,hybrid=False,modalities=[kind],**opts)["hits"]
            assert {h["id"] for h in choices}=={kind,kind+"-alt"}
            out["paired_queries"].append(dict(query=caption,kind=kind,expected=kind+("-alt" if i else ""),
                top=choices[0]["id"],score=choices[0]["cosine"],second=choices[1]["cosine"]))
        print("PASS retrieval",kind,flush=True)
    hits=api("search",query=media["image"],hybrid=False,modalities=["text"],**opts)["hits"]
    assert {h["id"] for h in hits}=={"red","blue"}
    out["reverse"]={h["id"]:h["cosine"] for h in hits}
    out["assets"]=api("upsert",items=[dict(id="combined",**mixed)],**opts)
    combo=api("search",query=mixed,limit=1,hybrid=False,**opts)["hits"][0]
    out["combo"]=dict(id=combo["id"],score=combo["cosine"])
    assert combo["id"]=="combined" and combo["cosine"]>.999
    out["deleted"]=api("delete",ids=["combined"],model=alias)["deleted"]
    out["stats"]=api("stats")
    assert out["deleted"]==1 and out["stats"]["entries"]==8
    out["passed"]=True
    return out


if __name__=="__main__":
    from vector_runtime_b6 import run
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--live",required=True,action="store_true")
    p.add_argument("--output",type=Path,default=Path(".runtime/b6-gemini.json"))
    p.set_defaults(gemini=True,check=True,cpu_python=None,models=None,multimodal=False)
    args=p.parse_args()
    if not __debug__ or args.output.exists() or not args.output.parent.is_dir():
        p.error("enable assertions and select a fresh file in an existing directory")
    run(args)
