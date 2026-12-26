"""Reconcile independently issued scores with the actual bytes, not the agent's own verdict."""
import argparse
from hashlib import sha256
import json
from pathlib import Path


def require(ok):
    if not ok:raise ValueError("inconsistent RC1 evidence")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def load(path):
    return json.loads(path.read_bytes())


def local_file(base,name):
    path=base/name
    require(path.resolve().is_relative_to(base.resolve()))
    return path


def assess(root):
    summary={"schema":"miao.rc1.assessment","runs":{}}
    freezes={v["sha256"]:v for v in map(load,(root/"freeze").glob("*.json"))}
    for key,manifest in freezes.items():
        require(key==sha256(json.dumps(manifest["files"],sort_keys=True).encode()).hexdigest())
    for path in sorted((root/"runs").iterdir()):
        if not path.is_dir():continue
        job,grade=load(path/"run.json"),load(path/"score.json")
        case=grade["case"]
        require(case in ("A","B","C","D") and path.name==case+"-"+grade["tag"])
        ref=grade["release"]
        evidence=root/"tasks"/case
        require(job["freeze"] in freezes and ref["seal"]==digest(evidence/"seal.json"))
        for name,expected in ref["hashes"].items():
            require(digest(local_file(evidence,name))==expected)
        require(job["goal"]==(evidence/"goal.txt").read_text(encoding="utf-8-sig").strip())
        hashes={}
        for file in job["files"]:
            p=local_file(path/"output",file["name"])
            hashes[digest(p)]=p.name
            require(digest(p)==file["sha256"] and p.stat().st_size==file["bytes"])
        parts=grade["parts"]
        require(bool(parts))
        for part in parts.values():
            if "sha256" in part:require(part["sha256"] in hashes)
            if part["passed"]:require(part["checks"] and all(part["checks"].values()) and part["sha256"] in hashes)
        ok=all(part["passed"] for part in parts.values())
        require(grade["passed"]==ok)
        closed=job["status"]=="completed"
        if closed:require(job["files"] and all(f["verified"] for f in job["files"]))
        models=sorted({r["model"] for r in job["calls"] if r["status"]=="returned"})
        row=dict(case=case,mode=job["mode"],status=job["status"],score=grade["score"],accepted=ok,
                 complete=ok and closed,actions=len(job["steps"]),models=models,
                 failures=sum(s["status"]=="failed" for s in job["steps"]))
        if job.get("fault"):
            fault=job["fault"]
            require(fault["before"]!=fault["after"] and fault["delta_mm"]==7)
            events=job["steps"]
            mismatch=next((i for i,t in enumerate(events) if t.get("error_code")=="verification_mismatch" and t.get("artifact")==fault["artifact"]),None)
            fixed=next((i for i,t in enumerate(events) if mismatch is not None and i>mismatch and
                       t["tool"].endswith("_write") and t["status"]=="ok" and t.get("artifact")==fault["artifact"]),None)
            row["drift_corrected"]=bool(row["complete"] and fixed is not None and any(
                t["status"]=="verified" and t.get("artifact")==fault["artifact"] for t in events[fixed+1:]))
        summary["runs"][path.name]=row
    for mode in ("local","team"):
        rows=[summary["runs"][f"{letter}-{mode}-first"] for letter in "ABC"]
        summary[mode]={"tasks":3,"files_passed":sum(r["accepted"] for r in rows),"closed":sum(r["complete"] for r in rows)}
    summary["disturbance"]=summary["runs"]["D-recovery"]["drift_corrected"]
    evidence=load(root/"experience.json")
    require(evidence["passed"] and not evidence["incorrect_suggestions"] and not evidence["unrelated"] and
            evidence["after_restart"]==evidence["selected"] and evidence["after_revoke"]==0)
    summary["experience"]={k:evidence[k] for k in ("projects","receipts","after_restart","after_revoke","alias_matches_after")}
    return summary


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--folder",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    data=assess(a.folder)
    with a.output.open("x",encoding="utf8") as target:
        json.dump(data,target,ensure_ascii=False,indent=2)
    print("PASS RC1 replay",data["local"],data["team"],"repair",data["disturbance"])
