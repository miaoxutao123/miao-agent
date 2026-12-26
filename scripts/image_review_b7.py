"""Check an existing synthetic image job with local vision, without any cloud credentials."""
import argparse
import json
from pathlib import Path
import secrets
import tempfile

from demo import port,fetch
from local import STRATA,services,single_owner


def review(folder):
    original=json.loads((folder/"image.json").read_bytes())
    if original.get("status")!="completed":
        raise ValueError("no completed job")
    state=folder/"state"
    with tempfile.TemporaryDirectory() as tmp,single_owner(state):
        spec=json.loads(STRATA.read_bytes())
        port1,port2=port(),port()
        while port1==port2:port2=port()
        spec["listen"]=f"127.0.0.1:{port1}"
        config=Path(tmp)/"gateway.json"
        config.write_text(json.dumps(spec),encoding="utf8")
        owner=secrets.token_urlsafe(32)
        with services(folder/"work",state,config,spec,owner,port=port2,strata=True):
            url=f"http://127.0.0.1:{port2}/v1/media"
            task=next(row for row in fetch(url,owner)["jobs"] if row["id"]==original["request"])
            assert task["output"]=="media_"+original["sha256"]
            result=fetch(url,owner,dict(action="review_image",id=task["id"]),timeout=158)
            assert result["model"]=="qwen4"
            return {"schema":"miao.image-review.b7","input":original["sha256"],
                    "width":task["width"],"height":task["height"],"warning":task.get("warning"),**result}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder",type=Path)
    p.add_argument("--output",required=True,type=Path)
    a=p.parse_args()
    result=review(a.folder.resolve(strict=True))
    print(result["width"],result["height"],result["verdict"])
    with a.output.open("x",encoding="utf8") as stream:
        json.dump(result,stream,ensure_ascii=False,indent=2)
