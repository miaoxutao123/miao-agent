"""Optional Windows x64 CPython 3.14 SenseVoice installation. Explicit downloads only."""
import argparse
from hashlib import file_digest
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.request import ProxyHandler, Request, build_opener
from urllib.error import URLError
from http.client import IncompleteRead
from concurrent.futures import ThreadPoolExecutor

ROOT = Path(__file__).resolve().parents[1] / ".runtime/b8-voice"
MODEL_REPO = "csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
REVISION = "2365baeacb507f821a0c8120fcee3d484dba7a07"
MODEL = "model.int8.onnx"
TOKENS = "tokens.txt"
FILES = {MODEL: "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51",
         TOKENS: "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc"}
WHEELS = {
    "sherpa-onnx": ("sherpa_onnx-2.0.4-cp314-cp314-win_amd64.whl",
                    "750c9ebaddfb3de27e27dd78385d8a0dea9f8c333f4678e8aa05f959150983f5"),
    "sherpa-onnx-core": ("sherpa_onnx_core-2.0.4-py3-none-win_amd64.whl",
                         "c4ae7a06bedc35b52f1278c2dbddd5d33758ae0573a11357bcf87577c8502574"),
}


def verify(path, digest):
    with path.open("rb") as source:
        value = file_digest(source, "sha256").hexdigest()
    if value != digest:
        raise ValueError("unexpected file digest for " + path.name)


def verify_models(root):
    for name, digest in FILES.items():
        path = root/name
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("external model link")
        verify(path, digest)


def download_chunks(client, url, file, size):
    # Bounded range requests keep this usable on relays with short timeouts.
    step = 1 << 20
    def download(start):
        stop = min(size,start+step)-1
        request = Request(url,headers={"Range":f"bytes={start}-{stop}"})
        for attempt in range(3):
            try:
                with client.open(request,timeout=35) as response:
                    if response.headers.get("Content-Range")!=f"bytes {start}-{stop}/{size}":
                        raise ValueError("unexpected model range")
                    chunk=response.read(step)
                    if len(chunk)!=stop-start+1:
                        raise IncompleteRead(chunk)
                    return chunk
            except (URLError,TimeoutError,IncompleteRead):
                if attempt==2:
                    raise
    with ThreadPoolExecutor(max_workers=14) as pool:
        for chunk in pool.map(download,range(file.tell(),size,step),buffersize=32):
            file.write(chunk)
            if not file.tell()%(32*step):
                print("model bytes",file.tell(),flush=True)


def install(root, proxy):
    client = build_opener(ProxyHandler({"https":proxy} if proxy else {}))
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        def grab(url, name, digest):
            dest = root/name
            if not dest.exists():
                part = root/(name+".part") if name==MODEL else Path(tmp)/name
                if part.is_symlink():
                    raise ValueError("unexpected model staging link")
                with part.open("ab" if name==MODEL else "xb") as file:
                    if name == MODEL or name.startswith('sherpa_onnx_core-'):
                        download_chunks(client,url,file,239233841 if name==MODEL else 18346926)
                    else:
                        with client.open(url, timeout=120) as response:
                            shutil.copyfileobj(response,file,length=1<<20)
                verify(part, digest)
                part.rename(dest)
            verify(dest, digest)
            print("verified",name,flush=True)
            return dest
        for name,digest in FILES.items():
            grab(f"https://huggingface.co/{MODEL_REPO}/resolve/{REVISION}/{name}",name,digest)
        wheels = []
        for repo,(name,digest) in WHEELS.items():
            with client.open(f"https://pypi.org/pypi/{repo}/2.0.4/json",timeout=30) as response:
                info = json.load(response)
            url = next(row["url"] for row in info["urls"] if row["filename"]==name)
            wheels.append(grab(url,name,digest))
        if not (root/"deps").exists():
            dest=Path(tmp)/"deps"
            subprocess.run([sys.executable,"-m","pip","--isolated","--disable-pip-version-check","install",
                            "--target",dest,"--no-index","--no-cache-dir","--no-deps","--no-compile",*wheels],check=True)
            dest.rename(root/"deps")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=ROOT)
    parser.add_argument("--download",action="store_true")
    parser.add_argument("--proxy",choices=["http://127.0.0.1:10808"])
    args=parser.parse_args()
    if args.download:
        install(args.root,args.proxy)
    verify_models(args.root)
    sys.path.insert(0,str((args.root/"deps").resolve()))
    import sherpa_onnx
    print("Verified SenseVoice files and imported sherpa-onnx",sherpa_onnx.__version__)
