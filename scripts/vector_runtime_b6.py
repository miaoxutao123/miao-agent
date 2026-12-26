"""Start project retrieval with local CPU models, opted-in Gemini, or both. No on-demand downloads."""
import argparse
from contextlib import contextmanager, nullcontext
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time

from demo import ROOT, HTTP, port, fetch, stop
from local import services, single_owner
from retrieval_cpu_b6 import TEXT, RANK, MULTI


@contextmanager
def cpu(args):
    bind = port()
    url = "http://127.0.0.1:"+str(bind)
    token=secrets.token_urlsafe(32)
    env = {k:v for k,v in os.environ.items() if k.upper() in {
        "PATH","TEMP","TMP","WINDIR","SYSTEMROOT","USERPROFILE","LOCALAPPDATA","PROGRAMFILES","LANG"}}
    env.update(MIAO_RETRIEVAL_KEY=token,HF_HOME=str(args.models.resolve()/".hf"),PYTHONDONTWRITEBYTECODE="1")
    if args.deps:
        env["PYTHONPATH"]=str(args.deps.resolve(strict=True))
    command=[str(args.cpu_python.resolve(strict=True)), "-B","-P","-X","utf8","-c",
             "import sys,runpy;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('retrieval_cpu_b6',run_name='__main__',alter_sys=True)", str(ROOT/"scripts"),
             "--port",str(bind),"--models",str(args.models.resolve(strict=True))]
    if args.multimodal:
        command.append("--multimodal")
    proc=subprocess.Popen(command,env=env,cwd=ROOT,stdin=subprocess.DEVNULL,
                          creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    try:
        until=time.monotonic()+180
        while True:
            if proc.poll() is not None or time.monotonic()>until:
                raise RuntimeError("CPU model service unavailable")
            try:
                with HTTP.open(url+"/healthz",timeout=.5) as response:
                    if response.status==200:
                        break
            except OSError:
                time.sleep(.2)
        settings=dict(MIAO_EMBED_MODEL=MULTI if args.multimodal else TEXT, MIAO_RERANK_MODEL=RANK,
                      MIAO_EMBED_URL=url+"/v1/embeddings", MIAO_RERANK_URL=url+"/v1/rerank",
                      MIAO_RETRIEVAL_KEY=token)
        previous={key:os.getenv(key) for key in settings}
        os.environ.update(settings)
        try:
            yield
        finally:
            for key,value in previous.items():
                if value is None:
                    os.environ.pop(key,None)
                else:
                    os.environ[key]=value
    finally:
        stop(proc)


def exercise(api,multimodal):
    """Require both text results and live CPU reranking. Media scores are observations, not labels."""
    from vector_b6_check import sample
    examples=[{"id":"city","text":"巴黎是法国的首都。"},{"id":"fox","text":"红狐狸在树林中奔跑。"},
              {"id":"red","text":"A solid red square on a red background."}]
    report={"schema":"miao.cpu.integration.b6","multimodal":multimodal}
    report["indexed"]=api("upsert",items=examples)
    cached=api("upsert",items=examples)
    assert cached["embedded"]==0 and cached["reused"]==3
    report["cached"]=cached["reused"]
    hits=api("search",query="法国首都是哪里？",limit=3,rerank=True)
    report["text"]=[dict(id=h["id"],cosine=h["cosine"],rerank=h["rerank_score"]) for h in hits["hits"]]
    assert hits["hits"][0]["id"]=="city" and hits["reranked"]==3
    if multimodal:
        files={kind:sample(kind) for kind in ("image","audio","video")}
        mixed={"text":"A short film with a red square and a steady tone."}
        for value in files.values():
            mixed.update(value)
        report["assets"]=api("upsert",items=[dict(id=k,**v) for k,v in files.items()]+[dict(id="combined",**mixed)])
        fixtures=[dict(id=kind+"-alt",**sample(kind,alternate=True)) for kind in files]
        assert api("upsert",items=fixtures)["embedded"]==3
        report["paired_queries"]=[]
        for kind in files:
            labels = ("a steady high pitched electronic beep","static hiss white noise") if kind=="audio" else (
                      "a solid red square","a solid blue square")
            for n,caption in enumerate(labels):
                results=api("search",query=caption,hybrid=False,modalities=[kind])["hits"]
                choices=[r for r in results if r["id"] in (kind,kind+"-alt")]
                assert len(choices)==2
                report["paired_queries"].append(dict(query=caption,kind=kind,expected=kind+("-alt" if n else ""),
                    top=choices[0]["id"],score=choices[0]["cosine"],second=choices[1]["cosine"]))
        # Keep the initial labels untouched. Record precise bilingual captions and
        # two different signals separately, without changing the ranking.
        report["audio_diagnostics"]=[]
        for mode,queries in [
            ("en", ("a continuous 440 Hz sine wave", "one second of white noise")),
            ("zh", ("持续一秒的440赫兹正弦波", "持续一秒的白噪声")),
            ("wav", (sample("audio", variant=True), sample("audio", alternate=True, variant=True))),
        ]:
            for index,query in enumerate(queries):
                hits=api("search",query=query,hybrid=False,modalities=["audio"])["hits"]
                choices=[hit for hit in hits if hit["id"] in ("audio", "audio-alt")]
                assert len(choices)==2
                label=query if mode!="wav" else ("phase-shifted sine", "new noise seed")[index]
                report["audio_diagnostics"].append(dict(mode=mode,query=label,expected=("audio","audio-alt")[index],
                    top=choices[0]["id"],score=choices[0]["cosine"],second=choices[1]["cosine"]))
        report["retrieval"]={}
        for kind,value in files.items():
            caption="一段持续的电子音" if kind=="audio" else "a plain red square"
            forward=api("search",query=caption,hybrid=False,modalities=["image","audio","video"])
            reverse=api("search",query=value,hybrid=False,modalities=["text"])
            report["retrieval"][kind] = {k:[{"id":hit["id"],"score":hit["cosine"]} for hit in r["hits"]]
                                         for k,r in (("text_to_media",forward),("media_to_text",reverse))}
            assert any(h["id"]==kind for h in forward["hits"]) and len(reverse["hits"])>=3
        combo=api("search",query=mixed,limit=1,hybrid=False)["hits"][0]
        report["combo"]=dict(id=combo["id"],score=combo["cosine"])
        assert combo["id"]=="combined" and combo["cosine"]>.999
    report["deleted"]=api("delete",ids=["fox"])["deleted"]
    assert report["deleted"]==1 and not any(h["id"]=="fox" for h in api("search",query="fox")["hits"])
    report["stats"]=api("stats")
    report["passed"]=True
    return report


def profile(args):
    def load(name):
        return json.loads((ROOT/"gateway"/("config."+name+".example.json")).read_bytes())
    cfg=load("multimodal" if args.multimodal else "text-retrieval") if args.cpu_python else None
    if args.gemini:
        gemini=load("gemini")
        if cfg is None:
            cfg=gemini
        else:
            cfg["models"]["embed-gemini"]=gemini["models"]["embed-gemini"]
            cfg["projects"]["strata"].append("embed-gemini")
        if not os.environ.get("MIAO_PIEXIAN_KEY"):
            raise SystemExit("set MIAO_PIEXIAN_KEY for --gemini")
        os.environ.update(MIAO_GEMINI_MODEL="gemini-embedding-2",
            MIAO_GEMINI_URL="https://api.pie-xian.com/v1beta/models/gemini-embedding-2:batchEmbedContents")
    return cfg


def run(args):
    cfg=profile(args)
    with tempfile.TemporaryDirectory(prefix="miao-vector-") as tmp, (cpu(args) if args.cpu_python else nullcontext()):
        base=Path(tmp)
        if args.check:
            work,state=base/"work",base/"state"
            work.mkdir()
            owner=secrets.token_urlsafe(32)
            # The retrieval self-test does not need the chat credential.
            del cfg["models"]["qwen4"]
            cfg["projects"]["strata"].remove("qwen4")
            cfg["roles"]={op:v for op,v in cfg["roles"].items() if op in ("embedding","rerank")}
            gw,ag=port(),port()
            while ag==gw:
                ag=port()
        else:
            work,state=args.workspace.resolve(strict=True),args.state.resolve()
            if (not work.is_dir() or work.is_relative_to(state) or state.is_relative_to(work)
                    or ROOT.is_relative_to(work) or args.models and args.models.resolve().is_relative_to(work)):
                raise ValueError("workspace, models, application and state must be separate")
            owner=os.environ.get("MIAO_DAEMON_TOKEN","")
            if len(owner)<24:
                raise ValueError("set a private MIAO_DAEMON_TOKEN")
            gw,ag=args.gateway_port,args.port
        cfg["listen"]="127.0.0.1:"+str(gw)
        config=base/"local.json"
        config.write_text(json.dumps(cfg),encoding="utf-8")
        state.mkdir(parents=True,exist_ok=True)
        with single_owner(state), services(work,state,config,cfg,owner,port=ag,strata=not args.check):
            if args.check:
                def api(action,**values):
                    return fetch(f"http://127.0.0.1:{ag}/v1/vectors",owner,dict(action=action,**values),timeout=150)
                if args.gemini:
                    from gemini_check_b6 import exercise_cloud
                    report=exercise_cloud(api)
                else:
                    report=exercise(api,args.multimodal)
                with args.output.open("x",encoding="utf-8") as out:
                    json.dump(report,out,indent=2,ensure_ascii=False)
                print("PASS retrieval:",report["indexed"]["dimensions"],"dimensions")
            else:
                print(f"AgentFlow ready on 127.0.0.1:{ag}. Stop with Ctrl+C.",flush=True)
                try:
                    while True:
                        time.sleep(1)
                except KeyboardInterrupt:
                    pass


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpu-python",type=Path)
    parser.add_argument("--models",type=Path)
    parser.add_argument("--gemini",action="store_true",help="enable the pie-xian Gemini endpoint. --check sends synthetic samples there")
    parser.add_argument("--deps",type=Path)
    parser.add_argument("--multimodal",action="store_true")
    parser.add_argument("--check",action="store_true")
    parser.add_argument("--output",type=Path)
    parser.add_argument("--workspace",type=Path)
    parser.add_argument("--state",type=Path)
    parser.add_argument("--port",type=int,default=8722)
    parser.add_argument("--gateway-port",type=int,default=8721)
    opts=parser.parse_args()
    if bool(opts.cpu_python)!=bool(opts.models) or not opts.cpu_python and (not opts.gemini or opts.multimodal or opts.deps):
        parser.error("provide --cpu-python and --models for local inference or select --gemini")
    if opts.check:
        if not __debug__ or not opts.output or opts.output.exists():
            parser.error("check needs a fresh --output path and assertions enabled")
    elif not opts.workspace or not opts.state:
        parser.error("specify --workspace and --state or use --check")
    run(opts)
