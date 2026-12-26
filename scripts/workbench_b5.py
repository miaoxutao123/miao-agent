"""End-to-end local-only catalog selection, owner approval and parameterized landscape."""
import argparse
import base64
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from coding_check import project, decide

DESCRIPTION = "深蓝色海边的暮色，太阳在左上方，七层远山，繁星和松树。"


def verify(ok, reason):
    if not ok:
        raise ValueError(reason)


def run(api, root, report):
    verify(api("models")["qwen4"]["local_strata"],"expected local Qwen4")
    catalog=api("capabilities")
    group={r["id"]:r for r in catalog["items"]}
    verify(not group["plugin:landscape"]["enabled"],"unexpected grant")
    for key in ("plugin:landscape","skill:source-review"):
        result=api("capabilities",{"action":"enable","id":key})
        verify(any(r["id"]==key and r["enabled"] for r in result["items"]),"grant missing")
    prompt=("请先调用 activate_capability 选择本机风景插画插件，然后只调用一次 create_landscape。"
            "prompt 参数逐字使用下述中文描述。不要访问文件或网络。提交作业后请直接回复作业编号。\n"+DESCRIPTION)
    data=api("sessions/b5-art/messages",{"message_id":"begin","role_or_model":"model:qwen4","text":prompt})
    path="runs/"+data["id"]
    report["initial"]=data["state"]
    pending=data.get("pending") or {}
    call=pending.get("body",{})
    choices=[e["body"]["id"] for e in api(path+"/events") if e["kind"]=="capability_activated"]
    report["choices"]=choices
    verify(choices==["plugin:landscape"] and call.get("name")=="create_landscape"
           and call["arguments"]=={"prompt":DESCRIPTION} and
           call.get("binding",{}).get("id")=="plugin:landscape","unexpected operation withheld")
    verify(not api("media")["jobs"],"job submitted before approval")
    report["approved"]=True
    done=decide(api,data,True)
    events=api(path+"/events")
    calls=[e["body"]["name"] for e in events if e["kind"]=="dispatched"]
    verify(done["state"]=="completed" and calls==["create_landscape"], "unexpected work")
    report["model_calls"]=[e["body"]["model"] for e in events if e["kind"]=="model"]
    report["dispatches"]=calls
    deadline=time.monotonic()+150
    while True:
        status=api("media")
        job,=status["jobs"]
        if job["state"] not in ("running","queued"):
            break
        verify(time.monotonic()<deadline,"render deadline")
        time.sleep(.8)
    report["job"]=job
    report["gpu"]=status["gpu"]
    verify(job["state"]=="completed" and job["adapter"]=="qwen-art.v1","failed render")
    result=api("media",{"action":"preview","id":job["output"]})
    image=base64.b64decode(result["data_url"].split(",",1)[1],validate=True)
    verify(image.startswith(b"\x89PNG") and "media_"+sha256(image).hexdigest()==job["output"],"invalid PNG")
    (root/"qwen-art.png").write_bytes(image)
    report["png_sha256"]=sha256(image).hexdigest()
    revoked=api("capabilities",{"action":"disable","id":"plugin:landscape"})
    verify(not any(r["id"]=="plugin:landscape" and r["enabled"] for r in revoked["items"]),"grant remained")
    report["passed"]=True


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,required=True)
    opt=parser.parse_args()
    opt.output.mkdir(parents=True)
    info={"schema":"miao.b5.workbench","passed":False}
    try:
        with TemporaryDirectory(prefix="miao-art-") as t:
            base=Path(t)
            (base/"repo").mkdir()
            with project(base) as api:
                run(api,opt.output,info)
    finally:
        (opt.output/"report.json").write_text(json.dumps(info,ensure_ascii=False,indent=2),encoding="utf8")
    print("PASS activation, approval, Qwen4 composition, media preview and revocation")
