"""Four model desktop-plan audit. Synthetic controls only, no Windows or input access."""
import argparse
import json
from pathlib import Path
import tempfile

from beta_team import SOL,KIMI,TERRA,ints
from coding_check import project
from providers import CLOUD


def verify(api,report,resume):
    labels=["Ruler","Margin","Notes","Status","Legend"]
    controls=[dict(id=10+i,role="复选框",name=label,action="check",state="off")
              for i,label in enumerate(labels)]
    asked="依次勾选 Legend、Ruler、Status，保持其他项不变。"
    names={c["id"]:c["name"] for c in controls}
    report.update(mapping=names,goal=asked,operations=0)
    def ask(lane,model,text,count,lo,hi):
        reply=api("project/propose",dict(synthetic=True,remaining=150000,task={"lane":lane},prompt=text))
        assert reply["model"]==model and (model not in (SOL,TERRA) or reply["via_proxy"])
        result=ints(json.loads(reply["text"].strip().removeprefix("```json").removesuffix("```")), count,lo,hi)
        report[lane]=dict(model=model,values=result,via_proxy=reply["via_proxy"],id=reply["request"])
        print(lane,model,result,flush=True)
        return result
    if resume:
        previous=json.loads(resume.read_bytes())
        if (previous["schema"]!=report["schema"] or previous["goal"]!=asked or previous.get("review")
                or previous["proxy"]!=report["proxy"]):
            raise ValueError("incompatible audit")
        for lane,model in [("design",SOL),("examples",KIMI),("proposed","qwen4")]:
            row=previous[lane]
            if row["model"]!=model or row.get("via_proxy",False)!=(lane=="design"):
                raise ValueError("wrong model route")
            report[lane]=dict(model=model,values=ints(row["values"],3,10,14),via_proxy=lane=="design")
        target,ids,counter=[report[k]["values"] for k in ("design","proposed","examples")]
        report["resumed_review"]=True
    else:
        target=ask("design",SOL,f"Given synthetic unchecked controls {names}, translate the following goal to an ordered "
            f"list of three IDs. Goal: {asked} Return only a JSON array of integers.",3,10,14)
        plan=api("desktop/plan",dict(action="plan",goal=asked,controls=controls))
        ids=[s["id"] for s in plan["steps"]]
        assert plan["model"]=="qwen4" and all(s["action"]=="check" for s in plan["steps"])
        report["proposed"]=dict(model=plan["model"],values=ids)
        counter=ask("examples",KIMI,f"Produce a negative test for an ordered plan of control IDs {target}. "
            "Swap only the first two IDs and keep the last. Return just the three integer IDs as a JSON array.",3,10,14)
    variants=[counter,ids,ids[:-1],ids+[11],ids[::-1]]
    report["variants"]=variants
    verdicts=ask("review",TERRA,f"Goal means check IDs {target} in exactly that order. Given five plans {variants}, "
        "score each 1 only for exact same length, order and values, else 0. Return only a JSON array of five integers.",5,0,1)
    report["this_invocation_spent_micros"]=api("usage")["spent_micros"]
    report["passed"]=target==ids==[14,10,13] and counter==[10,14,13] and verdicts==[0,1,0,0,0]


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--live",action="store_true",required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--resume-review",type=Path)
    a=p.parse_args()
    if not __debug__:p.error("enable Python assertions")
    proxy=json.loads(CLOUD.read_bytes())["openai_proxy"]
    assert proxy=="http://127.0.0.1:10808"
    report={"schema":"miao.team.b8","passed":False,"proxy":proxy}
    with tempfile.TemporaryDirectory(prefix="miao-team8-") as tmp,a.output.open("x",encoding="utf8") as stream:
        root=Path(tmp)
        (root/"repo").mkdir()
        try:
            with project(root,cloud=True) as api:verify(api,report,a.resume_review)
        finally:json.dump(report,stream,indent=2,ensure_ascii=False)
    if not report["passed"]:raise SystemExit("plan verification mismatch")
