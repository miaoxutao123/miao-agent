"""Opt-in local ASR. No external requests are made by this context manager."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import subprocess
import time

from demo import fetch, port, stop
from voice_models_b8 import ROOT


def flags(parser):
    parser.add_argument("--voice-python",type=Path,help="external CPU Python for local SenseVoice")
    parser.add_argument("--voice-root",type=Path,default=ROOT,help="verified offline voice model directory")


@contextmanager
def configure(cfg,args):
    if not getattr(args,"voice_python",None):
        yield
        return
    root=args.voice_root.resolve(strict=True)
    token=secrets.token_urlsafe(32)
    address=port()
    base=f"http://127.0.0.1:{address}"
    env={k:v for k,v in os.environ.items() if k.upper() in {
        "PATH","SYSTEMROOT","WINDIR","TEMP","TMP","HOME","USERPROFILE","LOCALAPPDATA","PROGRAMFILES"}}
    env.update(MIAO_SENSEVOICE_TOKEN=token,OMP_NUM_THREADS="2",OPENBLAS_NUM_THREADS="1")
    script=Path(__file__).with_name("voice_cpu_b8.py").resolve(strict=True)
    command=[str(args.voice_python.resolve(strict=True)),"-B","-X","utf8",str(script),
             "--root",str(root),"--port",str(address)]
    proc=subprocess.Popen(command,env=env,cwd=script.parent,stdin=subprocess.DEVNULL,
                          creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    settings=dict(MIAO_SENSEVOICE_URL=base,MIAO_SENSEVOICE_TOKEN=token)
    previous={k:os.environ.get(k) for k in settings}
    try:
        deadline=time.monotonic()+45
        while True:
            if proc.poll() is not None or time.monotonic()>=deadline:
                raise RuntimeError("SenseVoice unavailable. Check local CPU environment and model hashes.")
            try:
                if fetch(base+"/healthz",token,timeout=.8).get("ready"):
                    break
            except OSError:
                time.sleep(.1)
        cfg["sensevoice"]=True
        os.environ.update(settings)
        try:
            yield
        finally:
            for k,v in previous.items():
                if v is None:
                    os.environ.pop(k,None)
                else:
                    os.environ[k]=v
    finally:
        stop(proc)
