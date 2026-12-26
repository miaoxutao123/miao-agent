"""Replay numeric evidence and asset checksums offline. Do not run generated source or external tools."""
from hashlib import sha256
from pathlib import Path
import argparse
import json

from assessment20 import require
from assessment_beta import repairs
from history_beta import CASES
import branches_team
from project_b5 import g, ENTRY


def grade(part, count):
    checks=part["checks"]
    passed=sum(c["passed"] for c in checks)
    require(len(checks)==len({c["name"] for c in checks})==part["total"]==count and passed==part["passed"]
            and all(type(c["passed"]) is bool for c in checks),"invalid test set")
    return passed


def verify(root):
    evidence={}
    def file(name):
        data=(root/name).read_bytes()
        evidence[name]=sha256(data).hexdigest()
        return data
    def get(label):
        return json.loads(file(label+".json"))

    model=get("art")
    require(model["passed"] and model["initial"]=="waiting" and model["approved"]
            and model["choices"]==["plugin:landscape"] and set(model["model_calls"])=={"qwen4"}
            and model["dispatches"]==["create_landscape"] and model["job"]["state"]=="completed"
            and model["job"]["adapter"]=="qwen-art.v1" and model["gpu"]["available"]
            and model["png_sha256"]==sha256(file("qwen-art.png")).hexdigest(),"missing workbench result")
    media=get("media")
    require({row["name"] for row in media["files"]}=={"orrery.blend","orrery.png","landscape.png"}
            and {j["adapter"] for j in media["jobs"]}=={"pattern.v1","blender.v1"}
            and all(j["state"]=="completed" and j["progress"]==100 for j in media["jobs"]),"incomplete media")
    for row in media["files"]:
        raw=file(row["name"])
        require(len(raw)==row["bytes"] and evidence[row["name"]]==row["sha256"], "asset changed")
    gpu=get("gpu")
    require(gpu["gpu"]["available"] and gpu["blocked"] and not gpu["adapter"]["available"] and gpu["jobs"]==0
            and gpu["gpu"]["free_mib"]<gpu["requested_mib"],"VRAM gate not exercised")
    kb=get("library")
    require(kb["passed"] and kb["mode"]=="strata" and kb["synthetic"] and kb["imports"]==2
            and kb["branches"]==2 and kb["attachment"]=="masked" and kb["cross_chat"] and kb["forgotten"]==2
            and kb["semantic"]=="query_expansion" and kb["runs"]==0,"incomplete history isolation")
    search=get("search")
    require(search["authenticated"] and search["passed"] and search["mode"]=="code" and
            search["quoted_source"] and search["dispatches"]==["mcp__anysearch__search"], "search failed")
    guard=get("guard")
    run,=guard["guard"]
    require(guard["passed"] and guard["narrowed"] and guard["executed"]==["a.py"] and guard["kept"]==["b.py"]
            and run["rollbacks"]==guard["kept"] and run["passed"]==run["total"]==2
            and run["attempts"][1]["regressions"] and run["action"]=="narrowed", "bad guard decision")
    history=repairs(get("history"),CASES)
    require(branches_team.replay(get("team"))["passed"],"team failed")
    stages=get("project")
    require([(s["stage"],s["model"]) for s in stages["calls"]]==[(k,m) for k,_,m in g.STAGES] and
            len({s["id"] for s in stages["calls"]})==8 and
            all(s["proxy"]==(s["model"]!=g.QWEN) for s in stages["calls"]),"missing role or proxy")
    score={}
    prev=stages["bundle"]
    for k in ("initial","r1","r2","extra","revised"):
        row=get(k)
        if k in ("r1","r2"):
            require(row["original_sha256"]==prev and row["guard"]["selected"]==row["reviewed_sha256"] and
                    row["guard"]["total"]==36, "candidate drift")
        if k=="initial":
            require(row["reviewed_sha256"]==prev and stages["checkpoint"]==row["checkpoint"],"first candidate changed")
        if k=="extra":
            require(row["sha256"]==prev and not row["example"],"follow-up test used a different source")
        if k=="revised":
            revised={n:(g.ROOT/"examples"/"energy"/n).read_bytes().decode() for n in ENTRY}
            require(row["example"] and g.bundle(revised)[1]==row["sha256"],"shipped example changed")
        prev=row.get("reviewed_sha256",row.get("sha256"))
        score[k]=[grade(row["core"],26),grade(row["increment"],10)]
        if "post_review" in row:
            score[k].append(grade(row["post_review"],5))
    return dict(schema="miao.beta5.assessment", history=history, energy=score,
                gpu=gpu["gpu"], evidence=evidence)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    opts=parser.parse_args()
    report=verify(opts.folder)
    opts.output.write_bytes(g.encode(report))
    print("PASS",len(report["evidence"]), "verified files")
