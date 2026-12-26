"""On-device prompt revision, comparison and order-limit check. No image generation."""
import argparse
import base64
import json
from pathlib import Path
from hashlib import sha256

from desktop_check_b8 import local_project

IMAGES=[("origami.jpeg","0d236a19f050f3d0a9c633e6f4a4f44d62375e6ccce66863aca8c2ab136565d2"),
        ("lake.jpeg","edcd561e271826c0e35eb79db6dd5c2a300df706e3532f76fbdff1636a5453b5")]


def evaluate(api,folder,report):
    def media(action,**options):return api("media",dict(action=action,**options))
    ids=[]
    for name,digest in IMAGES:
        raw=(folder/name).read_bytes()
        if sha256(raw).hexdigest()!=digest:raise ValueError("unexpected fixture")
        media("import",data_base64=base64.b64encode(raw).decode())
        ids.append("media_"+digest)
    report["budget"]=media("image_limit",limit=0)["image_budget"]
    goal="选择一张带有薄雾、山峦及湖面倒影的户外摄影图。"
    for order in [ids,list(reversed(ids))]:
        result=media("compare_images",goal=goal,ids=order)
        report["comparisons"].append({k:result[k] for k in ("choice","note","model")})
        print("selection",result["choice"],flush=True)
    fix=media("refine_image",ids=ids[:1],goal="一只白色折纸猫仰望橙色纸飞机，极简纸艺海报。")
    report["revision"]={k:fix[k] for k in ("prompt","note","model")}
    assert not api("media")["jobs"]
    report["passed"]=[r["choice"] for r in report["comparisons"]]==["B","A"] and "纸飞机" in fix["prompt"] and "猫" in fix["prompt"]


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--fixtures",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    if not __debug__:p.error("enable assertions")
    result={"schema":"miao.creation.b8","passed":False,"comparisons":[]}
    with a.output.open("x",encoding="utf8") as f:
        try:
            with local_project() as service:evaluate(service,a.fixtures,result)
        finally:json.dump(result,f,indent=2,ensure_ascii=False)
    if not result["passed"]:raise SystemExit("review discrepancy")
