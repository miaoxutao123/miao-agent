"""Optional CPU inference service. It only accepts authenticated requests on loopback."""
import argparse
from hashlib import file_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
from threading import Lock

from cpu_text_b6 import TextBackend

GEMMA_PIN = "f9972ac22e696a105c482202646979e33e4b5a1e"
PINNED = {
    "config.json": "b8f1e9931b57fbc054acdb445c41765d55b0074c58d145fa82839941ad1b5bb3",
    "tokenizer_config.json": "17bd5d6e9364ca49a534e1502076593317c298d4a663623091ed45388f004874",
    "tokenizer.json": "4d777ef5bdc1aa36227abdfb77c3e49e7b9c892d16e1b6bda41c393504828be4",
    "tokenizer.model": "e594c8a90eb08d8bda498ff4747977dc827ae0c3c56b5c0d41a605a22d02ef03",
    "processor_config.json": "168f6a08522f3ce5dea596d94d003af2fd691742d4f41fe1f9d8cce76bfbf69c",
    "preprocessor_config.json": "ea2ae257e901064abdd98dceb19f2b0da06af600bed15e0f99f5c85c37ee9d78",
    "model.safetensors": "197a32965d4b1105faf060417baa899e193fb73cd401f42ec9295234d5553d79",
}
TEXT, MULTI, RANK = "bge-small-zh-v1.5", "embeddinggemma-2", "mmarco-mMiniLMv2-L12-H384-v1"


class Multimodal:
    dim = 768

    def __init__(self, folder):
        for name, digest in PINNED.items():
            path = folder/name
            with path.open("rb") as f:
                if not path.resolve().is_relative_to(folder.resolve()) or file_digest(f, "sha256").hexdigest() != digest:
                    raise ValueError("wrong checkpoint file: " + name)
        import torch
        from transformers import AutoProcessor, EmbeddingGemma2Model
        from cpu_media_b6 import preprocess
        self.torch = torch
        self.preprocess = preprocess
        self.processor = AutoProcessor.from_pretrained(folder, local_files_only=True, trust_remote_code=False)
        self.model = EmbeddingGemma2Model.from_pretrained(
            folder, local_files_only=True, use_safetensors=True, dtype=torch.float32).eval()

    def embed(self, batch):
        output, tokens = [], 0
        with self.torch.inference_mode():
            for item in batch:
                inputs = self.preprocess(self.processor, item)
                mask = inputs["attention_mask"]
                if mask.shape[-1] > 4096:
                    raise ValueError("input exceeds the CPU context budget")
                features = self.model(**inputs).last_hidden_state
                pooled = (features * mask.unsqueeze(-1)).sum(1)/mask.sum(1,keepdim=True)
                vector = self.torch.nn.functional.normalize(pooled, dim=-1)[0]
                if vector.numel()!=self.dim or not self.torch.isfinite(vector).all() or vector.norm()<0.99:
                    raise ValueError("invalid pooled output")
                output.append(vector.tolist())
                tokens += int(mask.sum())
        return output,tokens


class Backend:
    def __init__(self, root, multimodal):
        self.lock=Lock()
        self.text=TextBackend(root)
        self.mm=Multimodal(root/"gemma") if multimodal else None

    def request(self, path, body):
        with self.lock:
            if path == "/v1/embeddings":
                inputs=body["input"]
                if not isinstance(inputs,list) or not 1<=len(inputs)<=128:
                    raise ValueError("bad input")
                if body["model"]==MULTI and self.mm:
                    vectors,total=self.mm.embed(inputs)
                elif body["model"]==TEXT:
                    vectors=self.text.embed(inputs)
                    total=sum(len(self.text._embed_tokenizer.encode(s).ids) for s in inputs)
                else:
                    raise ValueError("unknown embedding model")
                if body.get("dimensions",len(vectors[0]))!=len(vectors[0]):
                    raise ValueError("wrong dimensions")
                return {"data":[{"index":i,"embedding":v} for i,v in enumerate(vectors)],
                        "usage":{"prompt_tokens":total}}
            if path == "/v1/rerank" and body["model"]==RANK:
                query,documents=body["query"],body["documents"]
                scores=self.text.rerank(query,documents)
                n=body.get("top_n",len(scores))
                if type(n) is not int or not 1<=n<=len(scores):
                    raise ValueError("bad result count")
                order=sorted(range(len(scores)),key=lambda i:-scores[i])[:n]
                total=sum(len(self.text._rank_tokenizer.encode(query,doc).ids) for doc in documents)
                return {"results":[{"index":i,"relevance_score":scores[i]} for i in order],
                        "usage":{"input_tokens":total}}
            raise ValueError("unsupported endpoint")


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def respond(self,status,data):
        raw=json.dumps(data,allow_nan=False,separators=(",",":")).encode()
        self.send_response(status)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(raw)))
        self.send_header("Cache-Control","no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path=="/healthz":
            return self.respond(200,{"ready":True})
        return self.respond(404,{"error":"not_found"})

    def do_POST(self):
        auth=self.headers.get("Authorization","").encode()
        if "Origin" in self.headers or not secrets.compare_digest(auth,self.server.token):
            return self.respond(401,{"error":"unauthorized"})
        try:
            size=int(self.headers.get("Content-Length","0"))
            if not 0<size<=12*1024*1024:
                return self.respond(413,{"error":"size_limit"})
            self.connection.settimeout(30)
            body=json.loads(self.rfile.read(size))
            if not isinstance(body,dict):
                raise ValueError()
            result=self.server.backend.request(self.path,body)
        except (KeyError, TypeError, ValueError, OSError, IndexError, OverflowError):
            return self.respond(400,{"error":"unsupported_input"})
        except Exception as exc:
            print("inference error",type(exc).__name__,flush=True)
            return self.respond(500,{"error":"model_failed"})
        self.respond(200,result)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models",type=Path,required=True)
    parser.add_argument("--multimodal",action="store_true")
    parser.add_argument("--port",type=int,default=8730)
    args=parser.parse_args()
    token=os.environ.pop("MIAO_RETRIEVAL_KEY","")
    if len(token)<24 or not token.isascii() or not token.isprintable():
        parser.error("set an independent MIAO_RETRIEVAL_KEY")
    os.environ.update(CUDA_VISIBLE_DEVICES="",HF_HUB_OFFLINE="1",HF_HUB_DISABLE_TELEMETRY="1",
                      HF_HUB_DISABLE_PROGRESS_BARS="1",TOKENIZERS_PARALLELISM="false")
    backend=Backend(args.models.resolve(strict=True),args.multimodal)
    with ThreadingHTTPServer(("127.0.0.1",args.port),Handler) as server:
        server.backend=backend
        server.token=("Bearer "+token).encode()
        print("Local CPU retrieval ready on",server.server_port,flush=True)
        server.serve_forever()


if __name__=="__main__":
    main()
