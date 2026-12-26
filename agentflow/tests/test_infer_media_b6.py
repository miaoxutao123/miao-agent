import base64
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import infer_media_b6 as cli


class LocalMediaCLI(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.files = []
        self.token = "synthetic-gateway-test-token"
        self.args = ["infer_media_b6.py", "--project", "private", "--model", "local", "--question", "test"]
        for name, data in (("a.png", b"synthetic-image"), ("b.wav", b"RIFF0000WAVE"), ("c.mp4", b"0000ftypisom")):
            path = Path(folder.name) / name
            path.write_bytes(data)
            self.files.append(path)
            self.args.extend(["--media", str(path)])
        self.spec = dict(operation="generation", local_endpoint=True, via_proxy=False,
                         input_modalities=["text", "image", "audio", "video"])
        self.calls = []
        self.quote = {"model": "local", "input_tokens": 312, "max_output_tokens": 2048, "window_tokens": 2360}

    def handle(self, request):
        self.calls.append(request.url.path)
        self.assertEqual(request.headers["Authorization"], "Bearer " + self.token)
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"local": self.spec})
        self.assertEqual(request.headers["X-Miao-Local-Only"], "1")
        payload = json.loads(request.content)
        self.assertEqual(payload["tools"], [])
        self.assertEqual(payload["role_or_model"], "model:local")
        if request.url.path == "/v1/context":
            self.measured = payload
            return httpx.Response(200, json=self.quote)
        self.assertEqual(payload, self.measured)
        parts = payload["messages"][0]["content"]
        self.assertEqual([p["type"] for p in parts], ["text", "image_url", "input_audio", "video_url"])
        echoed = parts[2]["input_audio"]["data"]
        self.assertEqual(base64.b64decode(echoed), b"RIFF0000WAVE")
        events = [("started", {"model": "local"}),
                  ("completed", {"role": "assistant", "content": f"ok {self.token} {echoed}"})]
        body = "".join("event: " + name + "\ndata: " + json.dumps(
            dict(request_id=payload["request_id"], seq=i, data=value)) + "\n\n"
            for i, (name, value) in enumerate(events, 1))
        return httpx.Response(200, text=body)

    def invoke(self):
        client = httpx.AsyncClient
        output = StringIO()
        with patch.dict(os.environ, MIAO_GATEWAY_TOKEN=self.token), patch.object(sys, "argv", self.args), \
                patch.object(httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(self.handle), **kw)), \
                redirect_stdout(output):
            cli.main()
        return json.loads(output.getvalue())

    def test_mix_local_only_no_tools_or_echo(self):
        result = self.invoke()
        self.assertEqual(self.calls, ["/v1/models", "/v1/context", "/v1/inference"])
        self.assertEqual(result["answer"], "ok [redacted] [media]")
        self.assertEqual(result["request_id"], self.measured["request_id"])

    def test_no_fallback_or_remote_submission(self):
        for update in (dict(input_modalities=["text"]), dict(local_endpoint=False), dict(via_proxy=True)):
            with patch.dict(self.spec, update), self.assertRaisesRegex(SystemExit, "local_model_incompatible"):
                self.invoke()
        self.assertEqual(self.calls, ["/v1/models"] * 3)

    def test_oversize_preflight_never_generates(self):
        self.quote["window_tokens"] -= 1
        with self.assertRaisesRegex(SystemExit, "input_too_large"):
            self.invoke()
        self.assertEqual(self.calls, ["/v1/models", "/v1/context"])

    def test_reject_unsafe_sources_and_limits(self):
        for url in ("https://example.invalid:443", "http://user@127.0.0.1:9", "http://127.0.0.1:9/path"):
            with self.assertRaises(ValueError):
                cli.local_url(url)
        for paths in ([], [Path("file.txt")], self.files * 3):
            with self.assertRaises(ValueError):
                cli.content("test", paths)
