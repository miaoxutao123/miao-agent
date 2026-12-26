"""Audit the fixed three-application fixture. No documents, images or arbitrary model text leave the PC."""
from argparse import ArgumentParser
from pathlib import Path
import json
import tempfile

from beta_team import SOL,KIMI,TERRA,ints
from coding_check import project
from providers import CLOUD
from bridge_browser_b9 import read_panel


def check(api,folder,receipt):
    def ask(lane,model,prompt,n=5,limit=200):
        if lane in receipt:
            known=receipt[lane]
            if known["model"]!=model or known["via_proxy"]!=model.startswith("gpt-"):
                raise ValueError("unexpected route in resume data")
            return ints(known["values"],n,0,limit)
        reply=api("project/propose",dict(synthetic=True,remaining=150000,task={"lane":lane},prompt=prompt))
        assert reply["model"]==model and reply["via_proxy"]==model.startswith("gpt-")
        values=ints(json.loads(reply["text"].strip().removeprefix("```json").removesuffix("```")),n,0,limit)
        receipt[lane]=dict(model=model,values=values,via_proxy=reply["via_proxy"],request=reply["request"])
        print(lane,model,values,flush=True)
        return values
    code=read_panel(folder)
    browser=json.loads((folder/"browser.json").read_bytes())
    actual=json.loads((folder/"engineering.json").read_bytes())
    assert actual["code"]==browser["proof"]["observed"]==code and browser["passed"]
    width,height,t=actual["extents_mm"]
    x,y=zip(*actual["centres_mm"])
    measured=[width,height,max(x)-min(x),max(y)-min(y),t]
    assert measured==[120,80,90,50,4] and actual["manifold"]
    receipt["measurement"]=measured
    spec=ask("design",SOL,"A synthetic plate is 120 by 80 mm with through hole center spacing of 90 by 50 mm and 4 mm thickness. "
        "Give [width,height,x_pitch,y_pitch,thickness] as a JSON array of integers.")
    parsed=ask("read","qwen4","Decode the local preview code "+code+" into [width,height,x_pitch,y_pitch,thickness]. "
        "P denotes pitch, T denotes thickness. Output just five integers as a JSON array.")
    negative=ask("examples",KIMI,f"Create a negative fixture by increasing only the last dimension of {spec} by exactly 1. "
        "Keep the first four values unchanged. Only a JSON array of five integers.")
    variants=[negative,parsed,list(map(int,measured)),spec[:2]+spec[3:1:-1]+spec[4:]]
    vote=ask("review",TERRA,f"Compare each candidate against exact specification {spec}. Candidates: {variants}. "
        "Return only a JSON array of four integers, 1 if all five dimensions exactly match, else 0.",4,1)
    receipt["variants"]=variants
    receipt["passed"]=spec==parsed==measured and negative==[120,80,90,50,5] and vote==[0,1,1,0]
    receipt["this_run_micros"]=api("usage")["spent_micros"]


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("--live",action="store_true",required=True)
    p.add_argument("--folder",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--resume",type=Path)
    a=p.parse_args()
    assert json.loads(CLOUD.read_bytes())["openai_proxy"]=="http://127.0.0.1:10808"
    r={"schema":"miao.team.b9","passed":False,"proxy":"http://127.0.0.1:10808"}
    if not __debug__:p.error("enable assertions")
    if a.resume:
        previous=json.loads(a.resume.read_bytes())
        if previous.get("schema")!=r["schema"] or previous.get("passed"):p.error("use a partial receipt")
        for k in ("design","read","examples","review"):
            if k in previous:r[k]=previous[k]
    with tempfile.TemporaryDirectory(prefix="miao-b9-team-") as base,a.output.open("x",encoding="utf8") as f:
        root=Path(base)
        (root/"repo").mkdir()
        try:
            with project(root,cloud=True) as api:check(api,a.folder,r)
        finally:json.dump(r,f,indent=2)
    if not r["passed"]:raise SystemExit("team mismatch")
