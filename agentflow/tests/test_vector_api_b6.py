"""Run the CLI against an in-process owner transport. Never contact real services."""
import asyncio
from contextlib import redirect_stdout
import importlib.util
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import wave

import httpx

from miao.clients import Gateway
from miao.media import png_rgb
from miao.vector_b6 import VectorService


script = Path(__file__).resolve().parents[2] / "scripts" / "vector_api_b6.py"
spec = importlib.util.spec_from_file_location("vector_api_b6", script)
cli = importlib.util.module_from_spec(spec)
with patch.object(sys, "path", list(sys.path)):
    spec.loader.exec_module(cli)


class LocalEncoder:
    project = "cli-project"

    async def info(self, name):
        assert name == "models"
        return {"embed-local": dict(operation="embedding", local_endpoint=True, model_version="v1",
                                    input_modalities=["text","image","video","audio"],
                                    embedding_space="synthetic", dimensions=2)}

    async def embed(self, rid, selector, inputs, dimensions):
        return dict(request_id=rid, model="embed-local", dimensions=2, model_version="v1",
                    embedding_space="synthetic",
                    data=[dict(index=i, embedding=[1,0]) for i, _ in enumerate(inputs)])


class LocalRequestGuard(unittest.IsolatedAsyncioTestCase):
    async def test_embed_and_rerank_require_local_gateway_admission(self):
        routes = []

        def reply(request):
            routes.append(request.url.path)
            self.assertEqual(request.headers.get("X-Miao-Local-Only"), "1")
            body = json.loads(request.content)
            self.assertEqual(body["project_id"], "test")
            return httpx.Response(200, json=dict(request_id=body["request_id"],
                                                 model=body["role_or_model"][6:]))

        gw = Gateway("http://127.0.0.1:8721", "synthetic-gateway-token-only", "test")
        await gw.http.aclose()
        async with httpx.AsyncClient(base_url="http://fixture", transport=httpx.MockTransport(reply)) as transport:
            gw.http = transport
            await gw.embed("emb", "model:embed-local", ["red"])
            await gw.rerank("rank", "model:rerank-local", "red", ["red square"])
        self.assertEqual(routes, ["/v1/embeddings", "/v1/rerank"])


class OwnerCLI(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.token = "synthetic-owner-token-only-1234567890"
        self.enterContext(patch.dict(os.environ, {"MIAO_DAEMON_TOKEN": self.token, "MIAO_PORT":"8722"}))
        self.requests = []
        self.reply = None
        self.runner = self.enterContext(asyncio.Runner())
        self.engine = SimpleNamespace(gateway=LocalEncoder(), generation_lock=asyncio.Lock())
        self.vectors = VectorService(self.folder / "vectors.db", "cli-project")

        def route(req):
            self.requests.append(req)
            self.assertEqual(req.method, "POST")
            self.assertEqual(req.url.host, "127.0.0.1")
            self.assertEqual(req.url.path, "/v1/vectors")
            self.assertEqual(req.headers["authorization"], "Bearer " + self.token)
            self.assertNotIn(self.token.encode(), req.content)
            if isinstance(self.reply, Exception):
                raise self.reply
            if self.reply is not None:
                return self.reply
            value = self.runner.run(self.vectors.handle(json.loads(req.content), self.engine))
            return httpx.Response(200, json=value)

        client = httpx.Client

        def factory(**kwargs):
            self.assertIs(kwargs.get("trust_env"), False)
            self.assertIs(kwargs.get("follow_redirects"), False)
            return client(transport=httpx.MockTransport(route), **kwargs)

        self.enterContext(patch.object(cli.httpx, "Client", side_effect=factory))

    def invoke(self, *args, status=0):
        output = StringIO()
        with redirect_stdout(output):
            code = cli.main(list(args))
        self.assertNotIn(self.token, output.getvalue())
        self.assertEqual(code, status, output.getvalue())
        return json.loads(output.getvalue())

    def file(self, name, data):
        path = self.folder / name
        path.write_bytes(data)
        return str(path)

    def test_plugin_selection_checks_before_owner_request(self):
        from miao.plugin_sdk import knowledge
        plan = knowledge([dict(id="sample",text="allowed"),dict(id="omit",text="unselected")])
        raw = json.dumps(plan).encode("utf8")
        with patch.object(cli.sys,"stdin",SimpleNamespace(buffer=BytesIO(raw))):
            self.invoke("plugin","--sha256","0"*64,"--pick","sample",status=2)
        self.assertFalse(self.requests)
        with patch.object(cli.sys,"stdin",SimpleNamespace(buffer=BytesIO(raw))):
            reply = self.invoke("plugin","--sha256",plan["sha256"],"--pick","sample")
        self.assertEqual(reply["indexed"],1)
        self.assertEqual(json.loads(self.requests[0].content)["action"],"index_plugin")
        hit, = self.invoke("search","--text","allowed")["hits"]
        self.assertEqual((hit["source"]["kind"],hit["text"]),("plugin","allowed"))

    def test_long_document_and_source_management(self):
        file = self.file("notes.md",("文本"*200+"\f第二页").encode("utf8"))
        reply = self.invoke("document","d","--file",file,"--title","短文","--meta","topic=note")
        self.assertEqual(reply["indexed"],3)
        self.assertNotIn(b"notes.md",self.requests[0].content)
        source, = self.invoke("sources")["sources"]
        self.assertEqual((source["title"],source["entries"]),("短文",3))
        key=source["source_id"]
        page=self.invoke("read",key,"--offset","2","--limit","1")
        self.assertEqual(page["items"][0]["source"]["page"],2)
        self.assertEqual(self.invoke("search","--source-id",key,"--text","文","--meta","topic=wrong")["hits"],[])
        self.assertEqual(self.invoke("delete-source",key)["deleted"],3)
        self.assertEqual(self.invoke("sources")["total"],0)
        self.invoke("document","d","--file",file,"--model","embed-gemini",status=2)
        self.invoke("assets","bad-id",status=2)

    def test_add_four_modalities_and_cross_query(self):
        pcm = BytesIO()
        with wave.open(pcm, "wb") as dst:
            dst.setparams((1,2,16000,32,"NONE","uncompressed"))
            dst.writeframes(bytes(64))
        text = self.file("selected.txt", "天空".encode("utf-8-sig"))
        image = self.file("selected.PNG", png_rgb(1, 1, b"\0\xff\0\0"))
        audio = self.file("selected.wav", pcm.getvalue())
        video = self.file("selected.mp4", b"\0\0\0\x14ftypisom" + bytes(24))
        self.file("not-selected.md", b"never-submit")
        flags = ["--text","傍晚", "--file", text, "--file", image, "--file", audio, "--file", video]
        value = self.invoke("add", "combo", *flags, "--meta", "location=outdoors")
        self.assertEqual(value["indexed"], 1)
        self.assertNotIn(b"selected", self.requests[0].content)
        self.assertNotIn(b"never-submit", self.requests[0].content)
        self.assertEqual(self.invoke("add", "combo", *flags)["embedded"], 0)
        self.assertEqual(self.invoke("add","music","--file",audio)["embedded"],1)
        hit, = self.invoke("search","--text","晚霞","--modality","image","--modality","video")["hits"]
        self.assertEqual(hit["id"], "combo")
        self.assertEqual(hit["text"], "傍晚\n天空")
        self.assertEqual(hit["modalities"], ["text","image","audio","video"])
        self.assertEqual(len(self.invoke("search","--file",image,"--modality","audio")["hits"]), 2)
        self.assertEqual(self.invoke("stats")["entries"], 2)
        self.assertEqual(self.invoke("delete", "music", "combo", "--model", "embed-local")["deleted"], 2)
        self.assertEqual(self.invoke("stats")["vectors"], 0)

    def test_text_redaction_and_port(self):
        path = self.file("private.md", b"password=MARKER-FAKE-12345")
        os.environ["MIAO_PORT"] = "18872"
        self.invoke("add","memo","--file",path,"--meta","note=MARKER-FAKE-12345")
        self.assertNotIn(b"MARKER-FAKE", self.requests[0].content)
        self.assertEqual(self.requests[0].url.port, 18872)
        self.invoke("--port","18873","search","--text","memo","--vector-only")
        self.assertEqual(self.requests[1].url.port,18873)
        self.assertIs(json.loads(self.requests[1].content)["hybrid"], False)
        del os.environ["MIAO_PORT"]
        self.invoke("stats")
        self.assertEqual(self.requests[-1].url.port,8722)

    def test_local_validation_precedes_http(self):
        directory = self.folder / "dir.txt"
        directory.mkdir()
        for path in (str(directory), "https://example.invalid/not-local.wav", r"\\remote.invalid\share\img.jpg",
                     self.file("wrong.jpg", b"bad"), self.file("large.txt", b"A"*8193),
                     self.file("invalid.txt", b"\xff"), self.file("private.env", b"NOT_A_CREDENTIAL")):
            self.invoke("search", "--file", path, status=2)
        for args in [("add","empty"), ("search","--text",self.token), ("--port","-1","stats"),
                     ("search","--text","abc","--limit","0"), ("delete","../bad"),
                     ("library","a","b","0"), ("--server","https://example.invalid","stats")]:
            self.invoke(*args, status=2)
        del os.environ["MIAO_DAEMON_TOKEN"]
        self.invoke("stats", status=2)
        self.assertEqual(self.requests, [])

    def test_no_replay_or_response_echo(self):
        replies = [httpx.ReadTimeout("unknown"), httpx.Response(302, headers={"Location": "https://example.invalid"}),
                   httpx.Response(401, text=self.token), httpx.Response(502, text=self.token),
                   httpx.Response(200, text="bad"), httpx.Response(200, json={"unknown":self.token})]
        for index, reply in enumerate(replies):
            self.reply = reply
            self.assertIn("error", self.invoke("add","fixture","--text","sample",status=1))
            self.assertEqual(len(self.requests), index + 1)

    def test_explicit_library_picks_and_rerank_flags(self):
        self.reply = httpx.Response(200, json={"ok":True})
        self.invoke("library","0123456789abcdef","fedcba9876543210","1","3")
        picks = json.loads(self.requests[-1].content)["picks"]
        self.assertEqual([p["index"] for p in picks], [1,3])
        asset = "media_" + "1"*64
        self.invoke("search", "--asset-id", asset, "--rerank-model", "rank-local", "--dimensions", "64")
        data = json.loads(self.requests[-1].content)
        self.assertEqual(data["query"], {"asset_id":asset})
        self.assertTrue(data["rerank"])
        self.assertEqual((data["rerank_model"], data["dimensions"]), ("rank-local",64))

    def test_cloud_flag_only_for_the_explicit_alias_on_this_command(self):
        self.reply = httpx.Response(200, json={"ok":True})
        opt = ("--model","embed-gemini","--allow-cloud")
        with patch.object(cli, "_read_local") as read:
            for flags in [opt[:2], ("--allow-cloud",), ("--model","embed-local","--allow-cloud"),
                          ("--model","model:embed-gemini","--allow-cloud"),
                          ("--model","role:embed","--allow-cloud")]:
                self.invoke("add","test","--file","fixture.txt",*flags,status=2)
            read.assert_not_called()
        self.invoke("search","--text","query","--model","embed-gemini",status=2)
        self.invoke("delete","fixture",*opt,status=2)
        self.invoke("stats","--allow-cloud",status=2)
        self.assertEqual(self.requests, [])
        self.invoke("add","test","--text","input",*opt)
        self.invoke("search","--text","query",*opt)
        self.invoke("library","0123456789abcdef","fedcba9876543210","1",*opt)
        for req in self.requests:
            body = json.loads(req.content)
            self.assertIs(body["allow_cloud"],True)
            self.assertEqual(body["model"],"embed-gemini")
        self.invoke("search","--text","next")
        self.invoke("delete","fixture","--model","embed-gemini")
        for req in self.requests[-2:]:
            self.assertNotIn("allow_cloud",json.loads(req.content))
