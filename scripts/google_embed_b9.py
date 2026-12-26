"""Direct Google embedding verification with fixed red / blue, tone / noise fixtures."""
import argparse
import json
from pathlib import Path
import secrets
import tempfile
from demo import fetch,port,ROOT
from gemini_check_b6 import exercise_cloud
from local import services,single_owner


def verify():
    data=json.loads((ROOT/"gateway/config.google.example.json").read_bytes())
    del data["models"]["qwen4"]
    data["projects"]["strata"]=["embed-google"]
    data["roles"]={}
    data.pop("gemini_speech",None)
    with tempfile.TemporaryDirectory(prefix="miao-google-") as tmp:
        root=Path(tmp)
        work,state=root/"work",root/"state"
        work.mkdir()
        state.mkdir()
        owner=secrets.token_urlsafe(32)
        ag,gw=port(),port()
        while ag==gw:ag=port()
        data["listen"]="127.0.0.1:"+str(gw)
        config=state/"launch.json"
        config.write_text(json.dumps(data),encoding="utf8")
        with single_owner(state),services(work,state,config,data,owner,port=ag):
            def api(action,**kw):
                return fetch(f"http://127.0.0.1:{ag}/v1/vectors",owner,dict(action=action,**kw),timeout=130)
            result=exercise_cloud(api,"embed-google")
            assert result["indexed"]["version"]=="google-embedding-2-v1beta"
            result["schema"]="miao.google-embedding.b9"
            result["correct"]=sum(r["expected"]==r["top"] for r in result["paired_queries"])
            return result


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--live",required=True,action="store_true")
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    if not __debug__ or a.output.exists():p.error("use a fresh output and Python assertions")
    check=verify()
    with a.output.open("x",encoding="utf8") as f:json.dump(check,f,indent=2)
    print("PASS",check["correct"],"of 6 pairwise trials")
