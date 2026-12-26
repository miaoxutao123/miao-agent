"""Recompute Beta 6 observables from named JSON receipts without running models."""
import argparse
from collections import Counter
import json
import math
from pathlib import Path


def require(value):
    if not value:
        raise ValueError("inconsistent Beta 6 receipt")


def cases(rows, modes, field):
    expected={(m, i) for m in modes for i in (0, 1)}
    passed=Counter()
    for r in rows:
        m=r[field]
        kind=m if field=="kind" else "audio"
        choices=(kind,kind+"-alt")
        k=(m,choices.index(r["expected"]))
        require(k in expected and r["top"] in choices and -1.00001<=r["second"]<=r["score"]<=1.00001)
        expected.remove(k)
        passed[m]+=int(r["top"]==r["expected"])
    require(not expected)
    return {m:passed[m] for m in modes}


def assess(folder):
    def read(name):
        return json.loads((folder/(name+".json")).read_bytes())
    before=read("strata-before")
    after=read("strata")
    require(not before["passed"] and after["passed"])
    for r in (before,after):
        require(r["schema"]=="miao.strata-image.v1" and sorted(t["target"] for t in r["checks"])==[1,2,3,4])
        require(all(t["model"]=="qwen4" and t["target"]==t["received"] for t in r["checks"]))
    require(all(t["input_tokens"]<t["usage"]["prompt_tokens"] for t in before["checks"]))
    require(all(t["estimated"] and t["method"]=="strata_image_estimate" and
                t["raw"]<t["usage"]["prompt_tokens"]<=t["input_tokens"] for t in after["checks"]))
    first=after["checks"][0]
    summary={"schema":"miao.replay.b6","vision":{"hits":4,"raw":first["raw"],
             "estimate":first["input_tokens"],"actual":first["usage"]["prompt_tokens"]}}
    for name,dims,cache,count,space in (("text",512,3,2,"bge-zh"),("local",768,3,9,"eg2-mm"),
                                        ("gemini",3072,8,8,"gemini-embedding-2")):
        r=read(name)
        require(r["passed"] and r["schema"]==("miao.gemini.integration.b6" if name=="gemini" else "miao.cpu.integration.b6"))
        require(r["indexed"]["dimensions"]==dims and r["indexed"]["space"]==space and
                r["cached"]==cache==r["indexed"]["embedded"] and r["deleted"]==1 and
                r["stats"]["entries"]==count==r["stats"]["vectors"])
        info=summary[name]={"dimensions":dims,"cached":cache,"entries":count}
        if name!="gemini":
            rows=r["text"]
            require(len(rows)==3 and rows[0]["id"]=="city" and all(math.isfinite(v["rerank"]) for v in rows))
            require(rows[0]["rerank"]>max(v["rerank"] for v in rows[1:]))
            info["text_rank_1"]="city"
        if name!="text":
            require(r["combo"]["id"]=="combined" and .999<r["combo"]["score"]<1.00001)
            info["paired"]=cases(r["paired_queries"],["image","audio","video"],"kind")
            info["hits"]=sum(info["paired"].values())
            info["misses"]=[q["query"] for q in r["paired_queries"] if q["top"]!=q["expected"]]
        if name=="local":
            info["audio_diagnostics"]=cases(r["audio_diagnostics"],["en","zh","wav"],"mode")
        if name=="gemini":
            info["red_to_text"]=r["reverse"]["red"]>r["reverse"]["blue"]
            require([(q["query"],q["expected"]) for q in r["paired_queries"]]==
                    [(q["query"],q["expected"]) for q in read("local")["paired_queries"]])
    return summary


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    report=assess(args.folder)
    with args.output.open("x",encoding="utf-8") as out:
        json.dump(report,out,indent=2,ensure_ascii=False)
    print("PASS receipt checks. Paired hits out of six:",report["local"]["hits"],"local,",report["gemini"]["hits"],"Gemini.")
