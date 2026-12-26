"""Prompt drafting on one existing, synthetic Beta 7 test image. Never submit cloud jobs."""
from argparse import ArgumentParser
from base64 import b64encode
from hashlib import sha256
import json
from pathlib import Path

from desktop_check_b8 import local_project
from media_check_b8 import IMAGES


def run(folder):
    name,digest=IMAGES[0]
    data=(folder/name).read_bytes()
    if sha256(data).hexdigest()!=digest:raise ValueError("expected the validated synthetic fixture")
    with local_project() as api:
        api("media",dict(action="import",data_base64=b64encode(data).decode()))
        api("media",dict(action="image_limit",limit=0))
        r=api("media",dict(action="prepare_variants",ids=["media_"+digest],
            goal="两份方案都要保留白色折纸猫和橙色纸飞机，做极简纸艺海报。请用中文。"))
        state=api("media")
        assert r["model"]=="qwen4" and r["remaining"]==0 and not state["jobs"]
        drafts=r["variants"]
        assert len(drafts)==2 and drafts[0]["prompt"]!=drafts[1]["prompt"]
        return dict(schema="miao.media.b9",model=r["model"],variants=drafts,
            retained=[all(k in d["prompt"] for k in ("猫","纸飞机")) for d in drafts],
            budget=state["image_budget"],jobs=len(state["jobs"]))


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("--fixtures",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    if not __debug__ or a.output.exists():p.error("enable assertions and use fresh output")
    result=run(a.fixtures)
    with a.output.open("x",encoding="utf8") as out:json.dump(result,out,ensure_ascii=False,indent=2)
    print(result["retained"],"jobs",result["jobs"])
