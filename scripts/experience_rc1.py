"""Deterministic three-project lifecycle check. No providers, real project files or trial prompts."""
import argparse
import asyncio
from contextlib import ExitStack
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"agentflow"))
from miao.plugin_sdk import select_transfer
from miao.recall_b8 import Recall
from miao.recall_history import rank
from miao.store import Store


async def exercise():
    local=SimpleNamespace(gateway=SimpleNamespace(project="strata"))
    async def call(project,action,**data):
        return await project.handle(dict(action=action,**data),local)

    async def adopt(project,item):
        return await call(project,"accept",id=item["id"],previous_sha256=item["previous_sha256"],
                          previous_revision=item["previous_revision"])

    async def hits(project,questions):
        return [row["key"] for question in questions
                for row in (await call(project,"preview",query=question))["sources"]]

    with tempfile.TemporaryDirectory(prefix="MiaoRC1Transfer-") as tmp, ExitStack() as stack:
        def open_project(label):
            path=Path(tmp)/label
            path.mkdir(exist_ok=True)
            store=Store(Path(tmp)/(label+".db"),path,"strata")
            stack.callback(store.db.close)
            return Recall(store,None)
        a,b,c=map(open_project,"ABC")
        await call(a,"configure",enabled=True,knowledge=False,suggest=True)
        tools=(("visio_write","visio_inspect"),("blender_write","blender_inspect"),
               ("write_text","read"),("publish","browse"))
        events=[]
        for i,(writer,verify) in enumerate(tools):
            data={"id":f"demo-{i}","status":"completed","steps":[
                {"tool":writer,"status":"failed","error_code":"output_mismatch","artifact":"demo.dat"},
                {"tool":writer,"status":"ok","artifact":"demo.dat"},
                {"tool":verify,"status":"verified","artifact":"demo.dat"}]}
            events.append(data)
            assert len(a.learn_workflow(data))==1
        a_state=a.status()
        assert not a_state["items"] and len(a_state["pending"])==len(events)
        named=["金桂","春山","白露","微光"]
        for row in a_state["pending"]:
            saved=await adopt(a,row)
            assert saved["items"][0]["evidence"]["tool"] in {pair[0] for pair in tools}
        current=a.status()["items"]
        questions=[f"查找{name}。" for name in named]
        absent=["查找清明。","查找瑞雪。","查找远航。","查找晚霞。"]
        before=await hits(a,questions)
        choices=[]
        for row,alias in zip(current,named):
            pick=dict(key=row["key"],revision=row["revision"])
            choices.append(pick)
            await call(a,"aliases",**pick,aliases=[alias])
        aliases=await hits(a,questions)
        false_matches=await hits(a,absent)
        assert not before and aliases==[x["key"] for x in current] and not false_matches
        package=await call(a,"export_selected",picks=choices[:3])
        pack=package["bundle"]
        assert len(pack["items"])==3 and "evidence" not in str(pack) and "aliases" not in str(pack)
        selected=[p["key"] for p in choices[:2]]
        review=select_transfer(pack,sha256=pack["sha256"],keys=selected)
        assert not (await call(b,"preview_import",bundle=pack))["items"][0]["conflict"]
        staged=await b.handle(review,local)
        assert not staged["items"] and len(staged["pending"])==2
        for item in staged["pending"]:
            await adopt(b,item)
        b.store.db.close()
        b=open_project("B")
        resumed=b.status()
        assert len(resumed["items"])==2 and not c.status()["items"]
        assert not await hits(b,questions)
        assert set(await hits(b,selected))==set(selected)
        after=await call(b,"revoke_import",sha256=pack["sha256"])
        assert not after["items"] and not after["imports"] and len(a.status()["items"])==4
        bad=[]
        await call(c,"configure",enabled=True,knowledge=False,suggest=True)
        for event in events:
            for trial in [event|{"status":"unknown"},event|{"steps":event["steps"][:2]},
                          event|{"steps":event["steps"][:2]+[event["steps"][2]|{"artifact":"other.dat"}]}]:
                bad.append(bool(c.learn_workflow(trial)))
        assert not any(bad)
        age=[0,45,90,180,360,720]
        fact=dict(revision=1,last_used=None,updated_at=100000,uses=0,confidence=2/3,pinned=False)
        scores=[round(rank(fact,100000+days*86400),6) for days in age]
        assert all(a>b for a,b in zip(scores,scores[1:]))
        return dict(schema="miao.experience.rc1",synthetic=True,projects=3,
                    receipts=len(events),ineligible=len(bad),incorrect_suggestions=sum(bad),
                    alias_matches_before=len(before),alias_matches_after=len(aliases),
                    absent_questions=len(absent),alias_false_matches=len(false_matches),
                    exported=len(pack["items"]),selected=len(selected),before_accept=len(staged["items"]),
                    after_restart=len(resumed["items"]),after_revoke=len(after["items"]),
                    source_after_revoke=len(a.status()["items"]),unrelated=len(c.status()["items"]),
                    simulated_days=age,simulated_scores=scores,passed=True)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    if not __debug__ or a.output.exists():
        p.error("enable assertions and select a fresh output path")
    result=asyncio.run(exercise())
    with a.output.open("x",encoding="utf8") as f:
        json.dump(result,f,ensure_ascii=False,indent=2)
    print("PASS lifecycle, age scoring, aliases, import selection, restart and revocation.")
