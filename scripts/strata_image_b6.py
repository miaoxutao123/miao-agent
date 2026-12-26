"""Test image counting and inference through a fresh local Miao gateway, without taking a screenshot."""
import argparse
import asyncio
import base64
import json
from pathlib import Path
import re
import struct
import zlib

from repository_check import strata_endpoint
from miao.clients import Gateway, GatewayFailure
from miao.store import uid


def image(index):
    # Pure, generated calibration inputs. No screen or local photo access.
    def block(label,data):
        return struct.pack(">I",len(data))+label+data+struct.pack(">I",zlib.crc32(label+data))
    w,h=224,160
    rows=bytearray()
    for y in range(h):
        rows.append(0)
        for x in range(w):
            i=int(x>=w//2)+2*int(y>=h//2)
            rows.extend((240,36,30) if i==index else (20,65,245))
    return (b"\x89PNG\r\n\x1a\n"+block(b"IHDR",struct.pack(">2I5B",w,h,8,2,0,0,0))+
            block(b"IDAT",zlib.compress(bytes(rows)))+block(b"IEND",b""))


async def run(result):
    async with strata_endpoint() as (url,project,token):
        gateway=Gateway(url,token,project,tools=[])
        try:
            catalog=await gateway.info("models")
            spec=catalog["qwen4"]
            assert spec["local_strata"] and spec["input_modalities"]==["text","image"]
            question="Which quadrant is red? 1=top left 2=top right 3=bottom left 4=bottom right. Only output the single digit."
            selector="model:qwen4"
            plain=[dict(role="user",content=question)]
            before=await gateway.measure(uid(),selector,plain,[])
            result["plain_tokens"]=before["input_tokens"]
            for target in (3,2,4,1):
                rid=uid()
                url="data:image/png;base64,"+base64.b64encode(image(target-1)).decode()
                message=[dict(role="user",content=[dict(type="image_url",image_url=dict(url=url)),dict(type="text",text=question)])]
                row=dict(target=target,id=rid)
                result["checks"].append(row)
                try:
                    count=await gateway.measure(rid,selector,message,[])
                    row.update(input_tokens=count["input_tokens"], raw=count.get("strata_tokens"),
                               method=count["count_method"], estimated=count.get("estimated",False))
                except GatewayFailure as exc:
                    row["count_error"]=exc.info["reason"]
                answer,model,usage=await gateway.generate(rid,selector,message,tools=[])
                raw=answer["content"].strip()
                observed=int(raw) if re.fullmatch("[1-4]",raw) else None
                row.update(model=model,received=observed,usage=usage,hit=observed==target)
                print(target,observed,row.get("input_tokens"),usage.get("prompt_tokens"),flush=True)
            result["passed"]=all(c["model"]=="qwen4" and c["hit"] and
                c.get("estimated") and c["input_tokens"]>=c["usage"]["prompt_tokens"] and c["input_tokens"]>result["plain_tokens"]
                for c in result["checks"])
        finally:
            await gateway.http.aclose()


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output",type=Path,required=True)
    opts=cli.parse_args()
    info=dict(schema="miao.strata-image.v1",passed=False,checks=[])
    with opts.output.open("x",encoding="utf8") as out:
        try:
            asyncio.run(run(info))
        finally:
            json.dump(info,out,indent=2)
    if not info["passed"]:
        raise SystemExit("image count or quadrant mismatch")
