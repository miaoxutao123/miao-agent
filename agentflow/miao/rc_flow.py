"""Owner-scoped execution of open-ended tasks. The model cannot choose a working directory."""
import asyncio
import base64
import hashlib
import json
from pathlib import Path
import re
import subprocess
import time
from uuid import uuid4

import httpx

from .clients import GatewayFailure
from .rc_actions import Workspace,capabilities,verify
from .rc_driver import audit,compact,decide
from .rc_files import atomic_json,safe_file,sha,stage
from .variables import detect,scrub


def inventory(job,workspace):
    verified=job["checks"]
    manifest=[]
    current={n:sha(safe_file(workspace.out,n)) for n in workspace.listing()["outputs"]}
    for n,digest in current.items():
        f=workspace.out/n
        refs=job["dependencies"].get(n,{})
        valid=verified.get(n)==digest and all(current.get(k)==v for k,v in refs.items())
        manifest.append(dict(name=n,sha256=digest,bytes=f.stat().st_size,verified=valid))
    job["files"]=manifest
    job["verified"]=[f["name"] for f in manifest if f["verified"]]


def public(job):
    fields=("id","goal","status","limit","apps","mode","created","summary","plan","files","active","error",
            "reviews","suggestions","resumes","input_names")
    result={k:job[k] for k in fields if k in job}
    result["steps"]=[{k:r[k] for k in ("tool","model","status","artifact","error_code","note","ms") if k in r}
                     for r in job["steps"]]
    return result


READERS={"publish":("browse",""),"write_text":("read",""),
         "visio_write":("visio_inspect",".vsdx"),"blender_write":("blender_inspect",".blend")}


def update_check(job,ws,cmd):
    action=cmd["action"]
    due=job.setdefault("readbacks_due",{})
    if action in READERS:
        reader,suffix=READERS[action]
        name=cmd["name"]
        target=name+suffix
        if target in due:
            return {"artifact":target,"status":"failed","error_code":"read_before_rewrite",
                    "note":"Existing output is uninspected. No change made. Read it first.",
                    "observation":{"required":due[target]}}
        last=next((r for r in reversed(job["steps"]) if r.get("artifact")==target and r["tool"]==action and r["status"]=="ok"),None)
        if last and cmd==last.get("command") and target in job["verified"] and action not in ("publish",):
            return {"artifact":target,"status":"failed","error_code":"unchanged",
                    "note":"Already verified this version; do not repeat the same write."}
    artifact,observed=ws.execute(cmd)
    generated=observed.get("source")=="output"
    inspected=action in ("blender_inspect","visio_inspect") or (action in ("browse","read") and generated)
    files=observed.get("files") or ([artifact] if generated else [])
    if action in READERS:
        due[artifact]={"action":reader,"name":name}
    if inspected:due.pop(artifact,None)
    if action in ("visio_write","blender_write"):
        # Preserve the intended shape specs independently of the application and its manifest.
        specs=job.setdefault("intentions",{})
        items=specs.get(artifact,{}) if cmd.get("mode")=="patch" else {}
        for key in cmd.get("remove",[]):items.pop(key,None)
        for item in cmd.get("items",[]):
            key=item["id"]
            previous=items.get(key,{})
            if "kind" in item and item["kind"]!=previous.get("kind"):previous={}
            items[key]=previous|item
        specs[artifact]=items
    if files:
        for n in files:job["checks"].pop(n,None)
    if action=="publish":
        job["dependencies"][artifact]=observed["dependencies"]
    failures=job.setdefault("pending_checks",{})
    criteria=cmd.get("expect") or failures.get(artifact)
    errors=verify(criteria,observed) if inspected or action in ("read","browse") else []
    if errors:failures[artifact]=criteria
    elif inspected:failures.pop(artifact,None)
    intended=job.get("intentions",{}).get(artifact)
    if intended and inspected:
        errors+=verify({"items":list(intended.values()),"count":len(intended)},observed)
    if observed.get("overflow"):errors.append("horizontal overflow")
    if inspected and not errors:
        for n in files:job["checks"][n]=sha(safe_file(ws.out,n))
        if action=="browse":
            job["dependencies"][artifact]={img["file"]:sha(safe_file(ws.out,img["file"])) for img in observed["images"]}
    status="failed" if errors else "verified" if inspected else "ok"
    row=dict(status=status,observation=compact(observed,14000))
    if artifact:row["artifact"]=artifact
    if errors:row.update(error_code="verification_mismatch",note=" / ".join(errors)[:400])
    return row


async def drive(job,ws,gateway,save,stop):
    async def checkpoint():
        # Native outputs can be large. Keep full digest verification off the
        # API loop, including the final checkpoint used before a download.
        await asyncio.to_thread(inventory,job,ws)
        await asyncio.to_thread(save)
    try:
        while len(job["steps"])<job["limit"]:
            if stop.is_set():
                job["status"]="stopped"
                return
            job["active"]="planning"
            await checkpoint()
            if stop.is_set():
                job["status"]="stopped"
                return
            model,cmd=await decide(gateway,job,ws)
            if stop.is_set():
                job["status"]="stopped"
                return
            plan=cmd.pop("plan",None)
            if isinstance(plan,list) and plan and all(isinstance(s,str) for s in plan):
                job["plan"]=[scrub(i)[:240] for i in plan[:14]]
            intent=scrub(str(cmd.pop("intent","")))[:240]
            action=cmd["action"]
            row=dict(model=model,tool=action,note=intent,command=cmd)
            job["active"]=action
            job["inflight"]=row
            await asyncio.to_thread(save)
            if stop.is_set():
                job.pop("inflight",None)
                job["status"]="stopped"
                return
            start=time.monotonic()
            try:
                if action=="finish":
                    await checkpoint()
                    unresolved=[item["name"] for item in job["files"] if not item["verified"]]
                    if not job["files"] or unresolved:
                        row.update(status="failed",error_code="needs_readback",
                            note="No verified result. Independently inspect/read/browse latest outputs: "+str(unresolved))
                    elif job["mode"]=="team" and len(job.get("reviews",[]))<4:
                        job["active"]="independent_review"
                        await asyncio.to_thread(save)
                        issues=await audit(gateway,job,ws)
                        if issues:
                            job["advice"]=issues
                            row.update(status="failed",error_code="review",note="Review found issues. Correct them before finishing.")
                        else:row["status"]="verified"
                    elif job.get("reviews") and any(v["issues"] for v in job["reviews"][-2:]):
                        job.update(status="blocked",error="review_unresolved")
                        row.update(status="failed",error_code="review")
                    else:row["status"]="verified"
                    if row["status"]=="verified":
                        job.update(status="completed",summary=scrub(str(cmd.get("summary") or "已重新读取并核对交付文件。"))[:2000])
                elif action=="blocked":
                    job.update(status="blocked",error="model_blocked",summary=scrub(str(cmd.get("summary","")))[:1000])
                    row["status"]="failed"
                elif action=="invalid_json":
                    row.update(status="failed",note="Use exactly one JSON action. Shorten long writes with patch.",
                               error_code="invalid_response")
                else:
                    result=await asyncio.to_thread(update_check,job,ws,cmd)
                    row.update(result)
            except subprocess.TimeoutExpired:
                job.update(status="interrupted",error="application_timeout")
                row.update(status="failed",error_code="unknown",note="Reinspect before any further action")
                if action in READERS and cmd.get("name"):
                    reader,suffix=READERS[action]
                    jname=cmd["name"]
                    job.setdefault("readbacks_due",{})[jname+suffix]={"action":reader,"name":jname}
            except (TypeError,KeyError,ValueError,ArithmeticError,SyntaxError,OSError) as exc:
                message=str(exc) if not isinstance(exc,OSError) else type(exc).__name__
                kind="invalid_geometry" if action in ("blender_write","visio_write") else "tool_error"
                label=cmd.get("name")
                if kind=="invalid_geometry" and isinstance(label,str):
                    row["artifact"]=label+(".blend" if action=="blender_write" else ".vsdx")
                row.update(status="failed",error_code=kind,note=scrub(message)[:350])
            row["ms"]=round((time.monotonic()-start)*1000)
            job["steps"].append(row)
            job.pop("inflight",None)
            if stop.is_set():job["status"]="stopped"
            if job["status"]!="running":return
            recent=job["steps"][-3:]
            if len(recent)==3 and all(
                r["status"]=="failed" and r["tool"]==action and r.get("artifact")==row.get("artifact")
                and r.get("error_code")==row.get("error_code") for r in recent):
                job.update(status="blocked",error="repeated_failure")
                return
        job.update(status="blocked",error="step_limit")
    except (GatewayFailure,httpx.HTTPError) as exc:
        reason=exc.info["reason"] if isinstance(exc,GatewayFailure) else "gateway_unavailable"
        job.update(status="interrupted",error=reason)
    except asyncio.CancelledError:
        job.update(status="interrupted",error="controller_shutdown")
        raise
    except Exception as exc:
        job.update(status="interrupted",error=type(exc).__name__)
    finally:
        job.pop("active",None)
        await checkpoint()


def _download(folder,files,name):
    path=safe_file(folder/"output",name)
    record=next((f for f in files if f["name"]==name),None)
    if record is None or path.stat().st_size>32*1024*1024:
        raise ValueError("artifact unavailable")
    data=path.read_bytes()
    if hashlib.sha256(data).hexdigest()!=record["sha256"]:
        raise ValueError("artifact changed")
    return dict(name=name,data_base64=base64.b64encode(data).decode())


class Workflows:
    def __init__(self,root,engine):
        self.root=Path(root)
        self.engine=engine
        self.running={}
        self._summaries={}
        self._listing=asyncio.Lock()
        self._capabilities=None

    @property
    def team(self):
        return self.engine.gateway.project=="cloud"

    def path(self,key):
        if not isinstance(key,str) or not re.fullmatch("[a-f0-9]{32}",key):
            raise ValueError("invalid run")
        return self.root/key

    def load(self,key):
        p=self.path(key)/"run.json"
        if not p.is_file():raise ValueError("unknown workflow")
        j=json.loads(p.read_bytes())
        if j["status"]=="running" and key not in self.running:
            j.update(status="interrupted",error="restart")
            j.pop("active",None)
        return j

    async def execute(self,j,stop):
        key=j["id"]
        ws=Workspace(self.path(key),j["apps"])
        save=lambda:atomic_json(ws.root/"run.json",j)
        try:
            await drive(j,ws,self.engine.gateway,save,stop)
            if j["status"]=="completed" and j["mode"]=="local" and getattr(self.engine,"recall",None):
                j["suggestions"]=self.engine.recall.learn_workflow(public(j))
                save()
        finally:
            self.running.pop(key,None)

    async def close(self):
        active=list(self.running.values())
        for event,_ in active:event.set()
        if active:await asyncio.gather(*(t for _,t in active),return_exceptions=True)

    def _recent(self):
        # A run is atomically replaced. Keep only public summaries from the
        # latest page. Never use this cache for resume, authorization or output.
        paths=[]
        for directory in self.root.iterdir() if self.root.is_dir() else ():
            key=directory.name
            if not re.fullmatch("[a-f0-9]{32}",key):continue
            try:stat=(directory/"run.json").stat()
            except (FileNotFoundError,NotADirectoryError):continue
            paths.append((stat.st_mtime_ns,key,stat.st_ino,stat.st_size,key in self.running))
        cache={}
        for stamp in sorted(paths,reverse=True)[:50]:
            key=stamp[1]
            cache[stamp]=self._summaries.get(stamp) or public(self.load(key))
        self._summaries=cache
        now=time.monotonic()
        if not self._capabilities or now>=self._capabilities[0]:
            self._capabilities=(now+30,capabilities())
        return dict(runs=list(cache.values()),capabilities=self._capabilities[1],team=self.team)

    async def handle(self,data):
        action=data.get("action")
        if action=="list":
            async with self._listing:
                return await asyncio.to_thread(self._recent)
        if action=="start":
            goal=data["goal"]
            if (not isinstance(goal,str) or not 1<=len(goal.strip())<=3000 or detect(goal)
                    or "{{secret:" in goal):raise ValueError("invalid goal")
            apps=data["apps"]
            if not isinstance(apps,list) or not all(isinstance(a,str) for a in apps) or not set(apps).issubset(capabilities()):
                raise ValueError("unknown application")
            limit=data.get("limit",16)
            if type(limit) is not int or not 4<=limit<=24:raise ValueError("step limit")
            j=dict(id=uuid4().hex,goal=goal.strip(),apps=sorted(set(apps)),created=time.time(),mode=data.get("mode","local"),
                   status="running",steps=[],calls=[],checks={},dependencies={},limit=limit,files=[],plan=[],resumes=0)
        else:
            j=self.load(data["id"])
        key=j["id"]
        folder=self.path(key)
        if action=="get":return public(j)
        if action=="stop":
            if key in self.running:self.running[key][0].set()
            return public(j)
        if action=="download":
            if key in self.running:raise ValueError("wait for completion")
            return await asyncio.to_thread(_download,folder,j["files"],data["name"])
        if action not in ("start","resume") or self.running:raise ValueError("busy")
        team=j["mode"]=="team"
        if (j["mode"] not in ("local","team") or (team and not self.team) or
                data.get("allow_cloud",False) is not team):
            raise ValueError("explicit model consent required")
        if action=="start":
            (folder/"inputs").mkdir(parents=True)
            (folder/"output").mkdir()
            stage(folder/"inputs",data.get("inputs",{}))
            j["input_names"]=sorted(data.get("inputs",{}))
            recall=getattr(self.engine,"recall",None)
            if not team and recall and recall.settings()["enabled"]:
                notes=await recall.lookup(goal,self.engine)
                j["lessons"]=[dict(key=s["key"],text=s["text"][:700]) for s in notes["sources"] if s["kind"]=="memory"][:3]
                if self.running:raise ValueError("busy")
        else:
            if j["status"] not in ("stopped","interrupted","blocked"):raise ValueError("already finished")
            if len(j["steps"])>=48:raise ValueError("run limit")
            j["resumes"]+=1
            j["limit"]=min(48,max(j["limit"],len(j["steps"])+8))
            j.pop("error",None)
            j["status"]="running"
            inflight=j.pop("inflight",None)
            if inflight:
                command=inflight["command"]
                if command.get("action") in READERS and command.get("name"):
                    reader,suffix=READERS[command["action"]]
                    n=command["name"]
                    j.setdefault("readbacks_due",{})[n+suffix]={"action":reader,"name":n}
                j["steps"].append({**inflight,"error_code":"unknown","status":"failed",
                                   "note":"Previous outcome unknown. Inspect saved files first; never blindly replay it."})
            j["reviews"]=[]
            j.pop("lessons",None)
        atomic_json(folder/"run.json",j)
        signal=asyncio.Event()
        self.running[key]=(signal,asyncio.create_task(self.execute(j,signal)))
        return public(j)
