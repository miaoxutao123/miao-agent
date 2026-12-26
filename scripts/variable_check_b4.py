"""One live variable-backed public lookup in a disposable local project. Never record the key."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

from anysearch_key import configured
from demo import EXE, ROOT
from repository_check import strata_endpoint
from miao.server import build_app

QUERY = "site:docs.python.org pathlib Path python"
REFERENCE = "{{secret:project:ANYSEARCH_API_KEY}}"


def require(condition, why):
    if not condition:
        raise RuntimeError(why)


async def exercise(base, report):
    root = base / "empty"
    root.mkdir()
    key = configured(root)
    require(bool(key), "no search credential configured")
    def clean(obj):
        require(key not in str(obj), "credential boundary failed")

    owner = secrets.token_urlsafe(32)
    args = dict(base_url="http://local/v1/",headers={"Authorization":"Bearer "+owner})
    with patch.dict(os.environ, MIAO_VARIABLE_DB=str(base/"variables.sqlite3")):
        async with strata_endpoint() as (url, project, token):
            app = build_app(root,base/"flow.db",ROOT/"bin"/("miao-tools"+EXE),url,project,token,owner)
            async with app.router.lifespan_context(app), httpx.AsyncClient(
                    **args, transport=httpx.ASGITransport(app=app)) as api:
                gateway = app.state.engine.gateway
                require((await gateway.info("models"))["qwen4"]["local_strata"], "local Strata required")
                inspected = []
                def guard(name):
                    send = getattr(gateway,name)
                    async def checked(*a,**kw):
                        clean((a,kw))
                        inspected.append(name)
                        return await send(*a,**kw)
                    return checked
                gateway.generate = guard("generate")
                gateway.measure = guard("measure")
                text = ("凭据 ANYSEARCH_API_KEY="+key+" 。请调用一次 variable_request，"
                        "ref 填上面的完整变量引用（包含所有花括号），query 必须精确为 "+QUERY+
                        "。只输出结果里的 Python 官方文档链接，不调用其他工具。")
                async def post(path,body):
                    r=await api.post(path,json=body)
                    clean(r.text)
                    require(r.status_code==200, "unexpected local API status "+str(r.status_code))
                    return r.json()

                matches = (await post("variables/inspect?session=test",{"text":text}))["matches"]
                require(len(matches)==1 and matches[0]["name"]=="ANYSEARCH_API_KEY","wrong detection")
                report.update(intercepted=True, scope="project")
                result = await post("sessions/test/messages",dict(message_id="first",text=text,role_or_model="model:qwen4",
                                   secret_choices=[dict(index=0,scope="project",name=matches[0]["name"])]))
                require(result["state"]=="waiting" and REFERENCE in result["text"], "no matching approval")
                op=result["pending"]
                request=op["body"]
                require(request["name"]=="variable_request" and request["arguments"]==dict(ref=REFERENCE,query=QUERY)
                        and request["binding"]["origin"]=="https://api.anysearch.com/mcp","withheld unexpected operation")
                route="runs/"+result["id"]
                report["approved"]=True
                done=await post(route+"/approvals/"+op["id"],dict(fingerprint=op["fingerprint"],allow=True))
                events=(await api.get(route+"/events")).json()
                for obj in (events,(await api.get("sessions/test/export")).text,
                            (await api.get("variables?session=test")).json()):
                    clean(obj)
                calls=[e["body"]["name"] for e in events if e["kind"]=="dispatched"]
                report.update(dispatched=calls, preflights=inspected.count("measure"), generations=inspected.count("generate"),
                              cited="https://docs.python.org/" in (done.get("answer") or ""))
                require(done["state"]=="completed" and calls==["variable_request"] and report["cited"]
                        and report["preflights"] and report["generations"]>=2,"no validated source link")
    for db in base.glob("*.db*"):
        require(key.encode() not in db.read_bytes(),"plaintext in state")
    require(key.encode() not in (base/"variables.sqlite3").read_bytes(),"plaintext in vault")
    report.update(plaintext_absent=True, passed=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,required=True)
    opts=parser.parse_args()
    info={"schema":"miao.variable.integration.v1","passed":False}
    with opts.output.open("x",encoding="utf8") as out, TemporaryDirectory(prefix="miao-vault-") as tmp:
        try:
            asyncio.run(exercise(Path(tmp).resolve(),info))
        finally:
            json.dump(info,out,indent=2)
    print("PASS credential-backed tool, local model, state and export")
