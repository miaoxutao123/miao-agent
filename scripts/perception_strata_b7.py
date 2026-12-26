"""Measure six visual locations and ten English labels on a generated Win32 window only."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from time import perf_counter

from repository_check import strata_endpoint
from demo import ROOT
from miao.clients import Gateway, GatewayFailure
from miao.store import uid

TARGETS = ("Copy", "Search", "Export", "Open", "Refresh", "Save")


def fixture():
    env = {k: v for k,v in os.environ.items() if k.upper() in {
        "PATH", "CARGO_HOME", "RUSTUP_HOME", "RUSTUP_TOOLCHAIN", "SYSTEMROOT", "WINDIR", "TEMP", "TMP",
        "USERPROFILE", "LOCALAPPDATA", "APPDATA", "SYSTEMDRIVE", "HOMEDRIVE", "HOMEPATH", "PROGRAMFILES"}}
    env["PATH"] = str(ROOT/"bin") + os.pathsep + env["PATH"]
    env["MIAO_TEST_SYNTHETIC_PIPE"] = "1"
    p = subprocess.run(["cargo","test","--offline","--locked","fixture_pixels","--",
                        "--ignored","--nocapture","--test-threads=1"],
                       cwd=ROOT/"desktop", env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=600)
    match = re.findall(rb'MIAO_TEST_FRAME=(\{[^\r\n]+\})',p.stdout)
    if p.returncode != 0 or len(match) != 1:
        raise SystemExit("Synthetic Win32 test unavailable. Run the fixture_pixels Rust test separately.")
    data = json.loads(match[0])
    if len(data["truth"])!=10 or not data["png"].startswith("data:image/png;base64,"):
        raise SystemExit("Bad synthetic fixture")
    return data


class Locator(Gateway):
    def payload(self, request_id, selector, messages, tools):
        body=super().payload(request_id, selector, messages, tools)
        body["max_output_tokens"]=96
        return body


def point(raw,w,h):
    pair=re.fullmatch(r'\[\s*(\d{1,4})\s*,\s*(\d{1,4})\s*\]',raw)
    if not pair:
        return None
    x,y=map(int,pair.groups())
    if max(x,y)>1000:
        return None
    return [round(x*(w-1)/1000),round(y*(h-1)/1000)]


async def ask(gateway,image,prompt,row):
    selector="model:qwen4"
    rid=uid()
    messages=[dict(role="user",content=[dict(type="image_url",image_url=dict(url=image)),
                                       dict(type="text",text=prompt)])]
    start=perf_counter()
    try:
        count=await gateway.measure(rid,selector,messages,[],local_only=True)
        answer,model,usage=await gateway.generate(rid,selector,messages,tools=[],local_only=True)
        if model!="qwen4" or answer.get("tool_calls"):
            raise RuntimeError("bad visual route")
        row.update(model=model,estimated_input=count["input_tokens"],actual_input=usage.get("prompt_tokens"))
        return answer["content"].strip()
    except GatewayFailure as exc:
        row["failure"]=exc.info["reason"]
        return ""
    finally:
        row["ms"]=round((perf_counter()-start)*1000)


async def run(report):
    data=fixture()
    w,h=data["width"],data["height"]
    truth={item["name"]:item["rect"] for item in data["truth"]}
    native={}
    for name,rect in truth.items():
        hits=[n for n in data["uia"] if n["name"]==name and n["enabled"] and n["role"]=="按钮"]
        native[name]=len(hits)==1 and hits[0]["rect"]==rect
    report.update(width=w,height=h,sha256=hashlib.sha256(data["png"].encode("ascii")).hexdigest(),
                  uia=native,labels={},points=[])
    print("UIA",sum(native.values()),"/",len(truth),"dimensions",w,h,flush=True)
    async with strata_endpoint() as (url,project,token):
        gateway=Locator(url,token,project,tools=[])
        try:
            spec=(await gateway.info("models"))["qwen4"]
            if not spec["local_strata"] or not spec["local_endpoint"] or spec["via_proxy"] or "image" not in spec["input_modalities"]:
                raise SystemExit("Local Strata vision is required")
            row=report["labels"]
            raw=await ask(gateway,data["png"],"Read all English button labels visible in this window. "
                          "Return only their labels, separated by commas. No commentary.",row)
            observed=re.findall("[A-Za-z]+",raw.lower())
            row["matched"]=[n for n in truth if n.lower() in observed]
            row["unmatched_words"]=sum(word not in {n.lower() for n in truth} for word in observed)
            print("Visual labels",len(row["matched"]),"/",len(truth),row["ms"],flush=True)
            for name in TARGETS:
                x,y,bw,bh=truth[name]
                row={"label":name,"expected_rect":truth[name]}
                report["points"].append(row)
                raw=await ask(gateway,data["png"],f"Find the center of the button labeled '{name}' in this image. "
                              "Use [x,y] with both coordinates normalized to 0..1000, measured from the top left. "
                              "Output only the integer pair [x,y].",row)
                p=point(raw,w,h)
                row.update(pixel=p,hit=p is not None and x<=p[0]<x+bw and y<=p[1]<y+bh)
                print(name,p,row["hit"],row["ms"],flush=True)
        finally:
            await gateway.http.aclose()
    report["completed"]=all("model" in r for r in [report["labels"],*report["points"]])
    report["hits"]=sum(row["hit"] for row in report["points"])


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    report={"schema":"miao.synthetic-perception.b7","completed":False}
    with args.output.open("x",encoding="utf8") as stream:
        try:
            asyncio.run(run(report))
        finally:
            json.dump(report,stream,ensure_ascii=False,indent=2)
    if not report["completed"]:
        raise SystemExit("One or more local probes failed")
