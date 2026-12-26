"""Independent native-write disturbance harness. Does not know the task or how to solve it."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import secrets
import time
from uuid import uuid4
import sys

from demo import EXE,ROOT,launch,stop,port
from local import STRATA,strata_settings
from providers import CLOUD,cloud_settings
from workflow_run_rc import fingerprint,deliver,APPROVED

sys.path.insert(0,str(ROOT/"agentflow"))
from miao.rc_flow import drive,public
from miao.rc_actions import Workspace
from miao.rc_files import stage,atomic_json,sha
from miao.clients import Gateway


class Drift(Workspace):
    """Simulate a post-save edit via the native app. Leave the command and its prior receipt unchanged."""
    mutation=None

    def execute(self,cmd):
        artifact,result=super().execute(cmd)
        if not self.mutation and cmd["action"] in ("visio_write","blender_write"):
            row=next(v for v in result["items"] if v["kind"]!="line")
            patch={"id":row["id"],"x":row["x"]+7}
            if row.get("holes"):
                patch["holes"]=[h|{"x":h["x"]+7} for h in row["holes"]]
            before=sha(self.out/artifact)
            super().execute(dict(action=cmd["action"],name=cmd["name"],mode="patch",items=[patch]))
            after=sha(self.out/artifact)
            assert before!=after
            self.mutation=dict(artifact=artifact,delta_mm=7,field="x",object=row["id"],before=before,after=after)
            atomic_json(self.root/"fault.json",self.mutation)
        return artifact,result


async def test(args):
    base=args.out.resolve()
    base.mkdir(parents=True)
    root=base/"private"
    (root/"inputs").mkdir(parents=True)
    (root/"output").mkdir()
    app=Drift(root,APPROVED)
    db=args.material.resolve(strict=True)
    body=(db/"goal.txt").read_text(encoding="utf-8-sig").strip()
    material={p.name:p.read_text(encoding="utf-8-sig") for p in sorted((db/"input").iterdir())
              if p.is_file() and not p.is_symlink()} if (db/"input").exists() else {}
    stage(app.input,material)
    cfg=json.loads((CLOUD if args.team else STRATA).read_bytes())
    assert not args.team or (args.allow_cloud and cfg["openai_proxy"]=="http://127.0.0.1:10808")
    cfg["listen"]=f"127.0.0.1:{port()}"
    token=secrets.token_urlsafe(32)
    url="http://"+cfg["listen"]
    env={k:os.environ[k] for k in ("SYSTEMROOT","TEMP","TMP") if k in os.environ}
    env.update(MIAO_GATEWAY_TOKEN=token,**strata_settings())
    if args.team:env.update(cloud_settings(env["MIAO_STRATA_KEY"]))
    config=base/"profile.json"
    atomic_json(config,cfg)
    marker=fingerprint()
    marker["fault_harness"]=sha(Path(__file__))
    atomic_json(base/"start.json",marker)
    j=dict(id=uuid4().hex,status="running",created=time.time(),goal=body,apps=APPROVED,mode="team" if args.team else "local",
           steps=[],calls=[],checks={},dependencies={},plan=[],files=[],limit=20,resumes=0)
    process=launch([ROOT/"bin"/("miao-gateway"+EXE),"-config",config,"-db",root/"ledger.db"],env,url)
    gateway=Gateway(url,token,cfg["clients"]["agent"]["project"],tools=[])
    try:
        await drive(j,app,gateway,lambda:atomic_json(root/"run.json",j),asyncio.Event())
    finally:
        await gateway.http.aclose()
        stop(process)
    deliver(root,base/"deliverables",j)
    result=public(j)|dict(fault=app.mutation,freeze=marker["sha256"],calls=j["calls"],duration=round(time.time()-j["created"],2))
    atomic_json(base/"result.json",result)
    for i,row in enumerate(j["steps"]):
        print(i+1,row["tool"],row["status"],row.get("error_code",""))
    print(j["status"],"injected",bool(app.mutation))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",required=True,type=Path)
    p.add_argument("--material",required=True,type=Path)
    p.add_argument("--team",action="store_true")
    p.add_argument("--allow-cloud",action="store_true")
    a=p.parse_args()
    if a.out.exists() or not __debug__ or a.team!=a.allow_cloud:p.error("fresh root and explicit model scope required")
    asyncio.run(test(a))
