"""Explicit, optional installation of the fixed CPU checkpoints. No downloads during search."""
import argparse
from hashlib import file_digest
from pathlib import Path

from cpu_text_b6 import FILES
from retrieval_cpu_b6 import GEMMA_PIN, PINNED

SOURCES = {
    "bge": ("BAAI/bge-small-zh-v1.5", "7999e1d3359715c523056ef9478215996d62a620"),
    "rerank": ("cross-encoder/mmarco-mMiniLMv2-L12-H384-v1", "1427fd652930e4ba29e8149678df786c240d8825"),
    "gemma": ("google/embeddinggemma-2", GEMMA_PIN),
}


def valid(path, digest):
    with path.open("rb") as source:
        return file_digest(source,"sha256").hexdigest()==digest


def setup(root, multimodal, download):
    files=FILES.copy()
    if multimodal:
        files.update({"gemma/"+name:expected for name,expected in PINNED.items()})
    for name,digest in files.items():
        local=root/name
        group,filename=name.split("/",1)
        if local.exists():
            if not local.resolve().is_relative_to(root.resolve()) or not valid(local,digest):
                raise ValueError("unexpected local file, refusing replacement: "+name)
        else:
            if not download:
                raise ValueError("missing "+name+"; use --download after reviewing the model terms")
            import shutil
            from huggingface_hub import hf_hub_download
            repo,pin=SOURCES[group]
            source=Path(hf_hub_download(repo,filename=filename,revision=pin,token=False))
            if not valid(source,digest):
                raise ValueError("checksum mismatch: "+name)
            local.parent.mkdir(parents=True,exist_ok=True)
            if not local.parent.resolve().is_relative_to(root.resolve()):
                raise ValueError("model directory outside root")
            with source.open("rb") as src,local.open("xb") as dest:
                shutil.copyfileobj(src,dest)
        print("verified",name)


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--models",type=Path,required=True)
    ap.add_argument("--multimodal",action="store_true")
    ap.add_argument("--download",action="store_true",help="fetch missing open model files with huggingface_hub")
    options=ap.parse_args()
    setup(options.models, options.multimodal, options.download)
