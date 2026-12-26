"""Opt-in project profiles shared by Studio and isolated verification."""
from contextlib import nullcontext
import getpass
import json
import os
from pathlib import Path

from demo import ROOT


def flags(cli):
    cli.add_argument("--google",action="store_true",help="opt into direct Google embeddings, speech and transcription")
    cli.add_argument("--pie",action="store_true",help="enable explicitly authorized pie-xian images and Gemini vectors")
    cli.add_argument("--cpu-python",type=Path,help="external Python for CPU embeddings and text rerank")
    cli.add_argument("--models",type=Path,default=ROOT/".runtime/b6-models")
    cli.add_argument("--deps",type=Path)
    cli.add_argument("--multimodal",action="store_true",help="use multimodal CPU model instead of Chinese BGE")


def pie_config():
    if not os.environ.get("MIAO_PIEXIAN_KEY"):
        os.environ["MIAO_PIEXIAN_KEY"]=getpass.getpass("pie-xian key (hidden, for this launch only): ").strip()
        if not os.environ["MIAO_PIEXIAN_KEY"]:
            raise SystemExit("missing MIAO_PIEXIAN_KEY")
    os.environ.update(MIAO_GEMINI_URL="https://api.pie-xian.com/v1beta/models/gemini-embedding-2:batchEmbedContents",
        MIAO_GEMINI_MODEL="gemini-embedding-2",MIAO_IMAGE_URL="https://api.pie-xian.com/v1/images/generations",
        MIAO_IMAGE_MODEL_26="gpt-image-2.6",MIAO_IMAGE_MODEL_25="gpt-image-2.5",MIAO_IMAGE_MODEL_LITE="grok-imagine-image-lite")


def configure(cfg,args):
    if not args.cpu_python and (args.multimodal or args.deps):
        raise SystemExit("--multimodal and --deps require --cpu-python")
    google=getattr(args,'google',False)
    if (args.cpu_python or args.pie or google) and (args.config or args.offline or args.cloud):
        raise SystemExit("use the Strata profile for --pie, --google and --cpu-python. Metered --cloud keeps a separate budget.")
    if not args.config and not args.offline and os.name=="nt":
        cfg["windows_speech"]=True
    def append(name):
        other=json.loads((ROOT/"gateway"/("config."+name+".example.json")).read_bytes())
        for key,model in other["models"].items():
            if key!="qwen4":
                cfg["models"][key]=model
                cfg["projects"]["strata"].append(key)
        cfg["max_inflight"]=max(cfg["max_inflight"],other["max_inflight"])
        cfg["deadline_seconds"]=max(cfg["deadline_seconds"],other["deadline_seconds"])
    if google:
        append("google")
        cfg["gemini_speech"]=True
    if args.pie:
        pie_config()
        append("image")
        append("gemini")
    if args.cpu_python:
        from vector_runtime_b6 import cpu
        append("multimodal" if args.multimodal else "text-retrieval")
        return cpu(args)
    return nullcontext()
