"""Versioned correction and experience replay on a new disposable project with local Qwen4."""
from argparse import ArgumentParser
import json
from pathlib import Path
import re
import secrets
import sys
import tempfile

from demo import ROOT
from local import STRATA
from memory_check_b8 import project

sys.path.insert(0,str(ROOT/"agentflow"))
from miao.plugin_sdk import lesson,suggest_lesson


def run(base,r):
    cfg=json.loads(STRATA.read_bytes())
    code,next_code,step=["B"+secrets.token_hex(4).upper() for _ in range(3)]
    key="装配检验工单"
    query="装配检验工单是什么？请准确抄录编号及来源标签。"
    def call(action,**fields):return api("recall",dict(action=action,**fields))
    def accept(item):
        return call("accept",id=item["id"],previous_revision=item["previous_revision"],previous_sha256=item["previous_sha256"])
    def ask(session,question,expected=None):
        res=api("sessions/"+session+"/messages",dict(message_id=secrets.token_hex(8),role_or_model="role:main",
            text=question,mode="single"))
        view=api("runs/"+res["id"])
        assert view["state"]=="completed" and not view.get("pending")
        answer=view.get("answer") or ""
        evidence=(view.get("recall") or {}).get("sources",[])
        hits=re.findall(r"\[(R\d+)\]",answer)
        check=dict(session=session,expected=expected,found=expected in answer if expected else None,
                   sources=evidence,citations=hits)
        r["turns"].append(check)
        print(session,check["found"],len(evidence),hits,flush=True)
        if expected:
            assert check["found"] and any(s["label"] in hits for s in evidence)
        return dict(run_id=res["id"],label="R1")
    with project(base,cfg) as api:
        call("configure",enabled=True,knowledge=False,suggest=True)
        ask("learn","请记住："+key+"是"+code+"。")
        candidate=call("status")["pending"][0]
        original=accept(candidate)["items"][0]
        call("pin",key=key,revision=original["revision"],pinned=True)
        ref=ask("check",query,code)
        for _ in range(2):
            status=call("feedback",**ref,vote="helpful")
        assert status["items"][0]["helpful"]==1
        fix=call("feedback",**ref,vote="wrong",correction=key+"改为"+next_code+"。")
        assert fix["items"][0]["wrong"]==1 and fix["items"][0]["helpful"]==0
        assert call("preview",query=query)["sources"]==[]
        r["paused_wrong"]=True
        r["vote_idempotent"]=True
        current=accept(fix["pending"][0])["items"][0]
        assert current["pinned"] and not current["wrong"]
        api("recall",dict(action="resolve",**ref),409)
    with project(base,cfg) as api:
        correct=ask("verify",query,next_code)
        r["restart"]=True
        api("recall",dict(action="restore",key=key,revision=original["revision"],current_revision=original["revision"]),409)
        restored=call("restore",key=key,revision=original["revision"],current_revision=current["revision"])["items"][0]
        assert restored["sha256"]==original["sha256"] and restored["revision"]!=original["revision"]
        api("recall",dict(action="resolve",**ref),409)
        api("recall",dict(action="resolve",**correct),409)
        r["stale_refs_rejected"]=True
        last=ask("restored",query,code)
        r["versions"]=[{k:m[k] for k in ("revision","sha256","uses","current","restored_from","pinned","origin","wrong")}
                       for m in call("history",key=key)["versions"]]
        offer=lesson("终检流程","终检流程首先执行校准步骤"+step+"。",outcome="success")
        proposal=suggest_lesson(offer,sha256=offer["sha256"],run_id=last["run_id"])
        staged=api("recall",proposal)
        assert len(staged["items"])==1 and staged["pending"][0]["origin"]=="plugin_success"
        accept(staged["pending"][0])
        ask("reused","终检流程首先执行哪个步骤？请保留完整编号并标明依据。",step)
        r["lesson_reused"]=True
        call("forget",key=key,revision=restored["revision"],sha256=restored["sha256"])
        api("recall",dict(action="history",key=key),409)
        r["history_removed"]=True
        r["passed"]=True


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("--output",required=True,type=Path)
    a=p.parse_args()
    if not __debug__:p.error("requires assertions")
    receipt={"schema":"miao.learning.b9","turns":[],"passed":False}
    with tempfile.TemporaryDirectory(prefix="miao-b9-learning-") as name,a.output.open("x",encoding="utf8") as f:
        root=Path(name)
        (root/"work").mkdir()
        (root/"state").mkdir()
        try:run(root,receipt)
        finally:json.dump(receipt,f,ensure_ascii=False,indent=2)
