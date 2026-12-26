"""Compare the fixed Beta 7 synthetic image against a requirement. Keep all pixels on device."""
import argparse
import asyncio
import base64
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from uuid import uuid4

from beta_team import KIMI,TERRA,SOL,ints
from coding_check import project
from repository_check import strata_endpoint
from miao.clients import Gateway

FIXTURE="0d236a19f050f3d0a9c633e6f4a4f44d62375e6ccce66863aca8c2ab136565d2"
LABELS="a cat, a folded paper animal, a paper airplane, a real furry domestic cat, a window"
GOAL="A minimal graphic poster. One white folded paper cat with black eyes and an orange paper airplane, centered on a mint background. Matte paper collage. No text."


def bits(content,count=5):
    value=json.loads(content.strip().removeprefix("```json").removesuffix("```"))
    if isinstance(value,list):
        value=[int(v) if isinstance(v,bool) else v for v in value]
    return ints(value,count,0,1)


async def observe(raw):
    async with strata_endpoint() as (url,proj,token):
        gw=Gateway(url,token,proj,tools=[])
        try:
            rid=uuid4().hex
            msg=[{"role":"user","content":[
                {"type":"image_url","image_url":{"url":"data:image/jpeg;base64,"+base64.b64encode(raw).decode()}},
                {"type":"text","text":"独立判断图中是否存在以下五项，顺序不可改变。1. 猫 2. 纸折成的动物 3. 纸飞机 4. 有毛的真实家猫 5. 窗户。"
                    "存在填1，不存在填0。请严格输出长度为5的一维JSON整数数组，每个元素为0或1。不要输出位置或任何解释。"}]}]
            result,name,usage=await gw.generate(rid,"model:qwen4",msg,tools=[],local_only=True)
            assert name=="qwen4" and not result.get("tool_calls")
            return dict(model=name,via_proxy=False,values=bits(result["content"]),id=rid)
        finally:
            await gw.http.aclose()


def run(raw,report):
    report["observer"]=asyncio.run(observe(raw))
    seen=report["observer"]["values"]
    print("Qwen4",seen,flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        base=Path(tmp)
        (base/"repo").mkdir()
        with project(base,cloud=True) as api:
            def ask(lane,model,prompt,n=5):
                result=api("project/propose",{"task":{"lane":lane},"synthetic":True,"remaining":150000,"prompt":prompt})
                assert result["model"]==model and (model not in (SOL,TERRA) or result["via_proxy"])
                value=bits(result["text"],n)
                report[lane]=dict(model=model,values=value,id=result["request"],via_proxy=result["via_proxy"])
                print(lane,model,value,flush=True)
                return value
            want=ask("design",SOL,"From the following synthetic design goal, mark each object required (1) or not required (0). "
                     "Objects in order: "+LABELS+". Return only a JSON array of five integers. Goal: "+GOAL)
            diff=ask("examples",KIMI,f"Binary requirement vector {want}. Binary observation vector {seen}. "
                     "For each pair compute 1 only when required but absent, else 0. Return JSON array of five integers.")
            vote=ask("review",TERRA,f"Required bits {want}. Observed bits {seen}. Proposed missing bits {diff}. "
                     "Return only JSON [missing_mask_correct,all_required_objects_present], two integers, 1 true or 0 false.",2)
            report["spent_micros"]=api("usage")["spent_micros"]
    missing=[int(a==1 and b==0) for a,b in zip(want,seen)]
    report["passed"]=want==[1,1,1,0,0] and seen==[1,0,0,1,1] and diff==missing and vote==[1,0]


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--live",action="store_true",required=True)
    p.add_argument("--fixture",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    data=a.fixture.read_bytes()
    if not __debug__ or sha256(data).hexdigest()!=FIXTURE:p.error("use the known synthetic fixture and Python assertions")
    report={"schema":"miao.visual-team.b7","fixture":FIXTURE,"passed":False,"labels":LABELS}
    with a.output.open("x",encoding="utf8") as stream:
        try:run(data,report)
        finally:json.dump(report,stream,indent=2)
    if not report["passed"]:raise SystemExit("review discrepancy")
