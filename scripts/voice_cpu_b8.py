"""Authenticated loopback-only SenseVoice worker. PCM supplied in memory, no device IO."""
import argparse
import base64
import io
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import secrets
import sys
import wave

from voice_models_b8 import MODEL, TOKENS, verify_models


def pcm(encoded):
    import numpy as np

    if not isinstance(encoded,str):
        raise ValueError("WAV required")
    raw=base64.b64decode(encoded,validate=True)
    with wave.open(io.BytesIO(raw),"rb") as wf:
        rate,n=wf.getframerate(),wf.getnframes()
        channels=wf.getnchannels()
        if not (8000<=rate<=48000 and channels in (1,2) and wf.getsampwidth()==2 and 0<n<=rate*30):
            raise ValueError("invalid PCM")
        samples=np.frombuffer(wf.readframes(n),dtype="<i2")
        if samples.size!=n*channels:
            raise ValueError("short read")
        samples=samples.astype("float32")/32768.0
        if channels==2:
            samples=samples.reshape(-1,2).mean(axis=1)
    return rate,samples


class Decoder:
    def __init__(self, root):
        verify_models(root)
        sys.path.insert(0,str((root/"deps").resolve()))
        import sherpa_onnx
        self.model=sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(root/MODEL), tokens=str(root/TOKENS), num_threads=3,
            use_itn=True, language="auto", provider="cpu")

    def recognize(self, data):
        import numpy as np

        if (not isinstance(data,dict) or set(data)!={"language","wav"}
                or data["language"] not in ("zh-CN","en-US")):
            raise ValueError("invalid request")
        rate,samples=pcm(data["wav"])
        duration=max(1,round(1000*len(samples)/rate))
        if duration<120 or np.max(np.abs(samples))<.001:
            return {"text":"","duration_ms":duration}
        stream=self.model.create_stream()
        stream.accept_waveform(rate,samples)
        self.model.decode_stream(stream)
        return {"text":stream.result.text.strip(),"duration_ms":duration}


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(6)

    def reply(self,code,body):
        payload=json.dumps(body,separators=(",",":")).encode()
        try:
            self.send_response(code)
            self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",str(len(payload)))
            self.send_header("Cache-Control","no-store")
            self.end_headers()
            self.wfile.write(payload)
        except OSError:
            pass

    def auth(self):
        return ("Origin" not in self.headers and
                secrets.compare_digest(self.headers.get("Authorization","").encode(),self.server.auth))

    def do_GET(self):
        if not self.auth():
            return self.reply(401,{})
        return self.reply(200,{"ready":True}) if self.path=="/healthz" else self.reply(404,{})

    def do_POST(self):
        if not self.auth():
            return self.reply(401,{})
        if self.path!="/v1/audio/transcriptions":
            return self.reply(404,{})
        try:
            size=int(self.headers.get("Content-Length",0))
            if not 0<size<=6<<20:
                return self.reply(413,{})
            result=self.server.decoder.recognize(json.loads(self.rfile.read(size)))
        except (ValueError,TypeError,EOFError,wave.Error):
            return self.reply(400,{})
        except RuntimeError:
            return self.reply(502,{})
        self.reply(200,result)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,required=True)
    p.add_argument("--port",type=int,required=True)
    args=p.parse_args()
    token=os.environ.pop("MIAO_SENSEVOICE_TOKEN","")
    if len(token)<24:
        p.error("use the project launcher")
    with HTTPServer(("127.0.0.1",args.port),Handler) as server:
        server.auth=("Bearer "+token).encode()
        server.decoder=Decoder(args.root.resolve(strict=True))
        server.serve_forever()
