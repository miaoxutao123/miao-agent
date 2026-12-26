"""Create a fresh application task through the same owner API as the App and TUI."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import secrets
import shutil
import time
from demo import ROOT,fetch,port
from local import STRATA,services,single_owner
from providers import CLOUD

APPROVED=["browser","visio","blender"]


def fingerprint():
    files=[ROOT/f"agentflow/miao/rc_{item}.py" for item in ("flow","files","actions","browser","driver")]
    files.extend(ROOT/f"scripts/rc_{item}.py" for item in ("apps","blender","visio"))
    files.extend([ROOT/"scripts/local.py",ROOT/"scripts/workflow_run_rc.py",ROOT/"agentflow/miao/clients.py",ROOT/"agentflow/miao/server.py",
                  ROOT/"gateway/config.strata.json",CLOUD,ROOT/"bin/miao-gateway.exe"])
    hashes={p.relative_to(ROOT).as_posix():sha256(p.read_bytes()).hexdigest() for p in files}
    return dict(files=hashes,sha256=sha256(json.dumps(hashes,sort_keys=True).encode()).hexdigest())


def deliver(run_root,dest,public):
    dest.mkdir()
    for item in public["files"]:
        path=run_root/"output"/item["name"]
        if not path.resolve().parent==(run_root/"output").resolve():raise ValueError()
        if sha256(path.read_bytes()).hexdigest()!=item["sha256"]:raise ValueError("file changed after review")
        shutil.copyfile(path,dest/item["name"])


def evaluate(args):
    base=args.out.resolve()
    base.mkdir(parents=True)
    cfg=json.loads((CLOUD if args.team else STRATA).read_bytes())
    if args.team and (not args.allow_cloud or cfg["openai_proxy"]!="http://127.0.0.1:10808"):
        raise ValueError("cloud runs require explicit permission and the configured proxy")
    cfg["max_queue"]=max(4,cfg.get("max_queue",0))
    public_root=args.material.resolve(strict=True)
    inputs=public_root/"input"
    goal=(public_root/"goal.txt").read_text(encoding="utf-8-sig").strip()
    materials={}
    if inputs.is_dir():
        for p in sorted(inputs.iterdir()):
            if p.is_file() and p.resolve().parent==inputs.resolve() and not p.is_symlink():
                materials[p.name]=p.read_text(encoding="utf-8-sig")
    marker=fingerprint() | dict(mode="team" if args.team else "local",started=int(time.time()),
        goal_sha256=sha256(goal.encode()).hexdigest(),
        inputs={name:sha256(text.encode()).hexdigest() for name,text in materials.items()})
    with (base/"start.json").open("x",encoding="utf8") as f:json.dump(marker,f,indent=2)
    work=base/"empty"
    state=base/"private"
    work.mkdir()
    state.mkdir()
    gw,ag=port(),port()
    while gw==ag:ag=port()
    cfg["listen"]=f"127.0.0.1:{gw}"
    config=base/"profile.json"
    config.write_text(json.dumps(cfg),encoding="utf8")
    owner=secrets.token_urlsafe(32)
    with single_owner(state),services(work,state,config,cfg,owner,port=ag,strata=True,cloud=args.team):
        def api(action,**data):
            return fetch(f"http://127.0.0.1:{ag}/v1/workflows",owner,dict(action=action,**data),timeout=60)
        visible=api("list")
        apps=[a for a in APPROVED if a in visible["capabilities"]]
        if set(apps)!=set(APPROVED):raise ValueError("check optional application installations")
        result=api("start",goal=goal,inputs=materials,mode=marker["mode"],apps=apps,
                   allow_cloud=args.team,limit=args.limit)
        last=0
        while result["status"]=="running":
            time.sleep(.75)
            result=api("get",id=result["id"])
            for row in result["steps"][last:]:
                print(last+1,row["model"],row["tool"],row["status"],row.get("error_code",""),flush=True)
                last+=1
        where=state/"flow.workflows"/result["id"]
        deliver(where,base/"deliverables",result)
        report=json.loads((where/"run.json").read_bytes())
        result["calls"]=[{k:v for k,v in r.items() if k not in {"usage"}} for r in report["calls"]]
        result["duration"]=round(time.time()-marker["started"],2)
        result["freeze"]=marker["sha256"]
        (base/"result.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
        print(result["status"],result.get("error",""),len(result["files"]),"outputs",flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--material",type=Path)
    p.add_argument("--team",action="store_true")
    p.add_argument("--allow-cloud",action="store_true")
    p.add_argument("--limit",type=int,default=18)
    p.add_argument("--freeze",action="store_true")
    a=p.parse_args()
    if a.freeze:
        with a.out.open("x",encoding="utf8") as out:json.dump(fingerprint()|{"time":int(time.time())},out,indent=2)
    elif a.material:evaluate(a)
    else:p.error("pass --material or --freeze")
