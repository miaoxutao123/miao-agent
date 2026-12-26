"""Offline verification of bounded receipts only. Does not open apps or contact models."""
from argparse import ArgumentParser
from pathlib import Path
import json
from voice_check_b8 import summarize, PROMPTS


def require(condition):
    if not condition:
        raise ValueError("inconsistent Beta 8 evidence")


def assess(folder):
    def read(name):
        return json.loads((folder/(name+".json")).read_bytes())
    summary={"schema":"miao.replay.b8"}
    controls=read("planner")["cases"]
    require(len(controls)==5)
    summary["planner_hits"]=sum([v["id"] for v in row["steps"]]==row["expected"] for row in controls)
    native=read("native")
    require(native["interrupt"]["status"]=="stopped" and len(native["interrupt"]["results"])==1)
    require(native["form"]["denial_consumed"] and native["form"]["remaining_untouched"])
    summary["desktop"]={}
    for kind,goal in [("winrar",["Miao-Report.txt"]),("tabs",None),("form",["Coastal sites","River gauges","Terrain map"])]:
        receipt=read(kind)
        require(receipt["schema"]=="miao.desktop.b8" and receipt["passed"] and len(receipt["runs"])==1)
        r=receipt["runs"][0]
        require(r["model"]=="qwen4" and r["result"]["status"]=="completed")
        catalog={c["id"]:c for c in r["controls"]}
        steps=r["steps"]
        rows=r["result"]["results"]
        require(0<len(rows)==len(steps)<=5)
        names=[]
        for step,row in zip(steps,rows):
            entry=catalog[step["id"]]
            require(step["action"]==row["action"]==entry["action"] and row["id"]==step["id"])
            require(row["state"]=="verified" and row["before"]==entry["state"] and
                    row["after"]=={"check":"on","select":"selected"}[entry["action"]])
            names.append(entry["name"])
        proof=r["proof"]
        if goal:
            require(names==goal)
        if kind=="tabs":
            require(len(names)==1 and proof["title_verified"] and proof["prior_target_invalid"]
                    and proof["stale_second_step_blocked"] and r["changed"]["status"]=="stale")
        if kind=="form":require(proof["remaining_untouched"] and proof["interrupted_after"]==1)
        if kind=="winrar":require(proof["files_created"]==0 and proof["stale_blocked"])
        summary["desktop"][kind]={"application":r["app"],"labels":names,"steps":len(rows),"planning_ms":r["ms"]}
    initial=read("memory-before")
    mem=read("memory")
    require(all(mem[k] for k in ("candidate_isolated","restart","conflict_detected","old_reference_blocked","forgotten","plugin_review")))
    require(len(mem["runs"])==5 and all(r["state"]=="completed" for r in mem["runs"]))
    for n in (1,3,4):
        row=mem["runs"][n]
        require(row["expected_found"] and len(row["sources"])==1 and row["sources"][0]["label"] in row["citations"])
        require("text" not in row["sources"][0])
    first,later,doc=(mem["runs"][n]["sources"][0] for n in (1,3,4))
    require(first["session"]=="first" and later["session"]=="third" and first["sha256"]!=later["sha256"])
    require(doc["kind"]=="knowledge" and doc["page"]==2 and doc["method"]=="hybrid")
    summary["memory_sources"]=[[len(m["runs"][n]["sources"]) for n in (1,3,4)] for m in (initial,mem)]
    team=read("team")
    earlier=read("team-first")
    require(team["resumed_review"] and team["proxy"]=="http://127.0.0.1:10808" and team["operations"]==0)
    for lane,model in [("proposed","qwen4"),("design","gpt-6.2-sol"),("examples","k3.2-flash"),("review","gpt-6.1-terra")]:
        require(team[lane]["model"]==model and team[lane]["via_proxy"]==model.startswith("gpt-"))
        if lane!="review":require(earlier[lane]["values"]==team[lane]["values"])
    target=team["design"]["values"]
    require(target==team["proposed"]["values"]==[14,10,13] and team["examples"]["values"]==[10,14,13])
    verdicts=[int(v==target) for v in team["variants"]]
    require(verdicts==team["review"]["values"]==[0,1,0,0,0])
    summary["accepted_variants"]=sum(verdicts)
    media=read("creation")
    require(media["budget"]["limit"]==0 and media["budget"]["used"]==0)
    require([r["choice"] for r in media["comparisons"]]==["B","A"])
    require(all(term in media["revision"]["prompt"] for term in ("猫","纸飞机")))
    voice=read("speech")
    require(tuple(row["input"] for row in voice["rows"])==PROMPTS)
    summary["speech"]=summarize(voice["rows"])
    require(summary["speech"]==voice["summary"] and voice["silence_rejected"])
    return summary


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("--folder",required=True,type=Path)
    p.add_argument("--output",required=True,type=Path)
    args=p.parse_args()
    data=assess(args.folder)
    with args.output.open("x",encoding="utf8") as f:
        json.dump(data,f,indent=2,ensure_ascii=False)
    print("PASS evidence. Verified desktop actions:",sum(r["steps"] for r in data["desktop"].values()))
