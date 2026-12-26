"""Versioned HTTP/SSE client and private JSON-RPC child. No implicit retries."""
import asyncio
import json
import os
import shutil
import sys
from pathlib import Path

import httpx


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False)


def schema(name, description, required, optional=(), **field_docs):
    props = {k: {"type": "integer" if k in ("offset", "limit", "line", "column") else "string"}
             for k in (*required, *optional)}
    for key, detail in field_docs.items():
        props[key]["description"] = detail
    return {"name": name, "description": description,
            "parameters": {"type": "object", "properties": props,
                           "required": list(required), "additionalProperties": False}}


TOOLS = [
    schema("read_file", "读取相对路径 UTF-8 文本，offset 是从 0 开始的行号，limit 至多 200。",
           ["path"], ["offset", "limit"]),
    schema("glob", "按文件名列出相对路径，最多 30 项。", ["pattern"],
           pattern="文件路径通配符。*.py 只查根目录，**/*.py 递归查找。"),
    schema("grep", "搜索文件内容，至多 30 条。全工作区搜索时只传 query。", ["query"], ["pattern"],
           query="在文件内容中查找的字面文本。",
           pattern="可选的文件路径通配符，例如 **/*.py。未限定文件类型或目录时省略。"),
    schema("write_file", "仅创建新文件，父目录须已存在。", ["path", "content"]),
    schema("apply_patch", "将唯一匹配的 old 替换为 new，expected_sha256 来自 read_file。",
           ["path", "expected_sha256", "old", "new"]),
    schema("exec_shell", "仅用于查询 Python 版本。不能执行脚本、运行测试或验证代码修改。",
           ["profile"], profile="唯一可用值为 python_version。"),
    schema("bg_start", "应用户要求启动后台任务，返回 job_id。仅限以下预设。",
           ["profile"], profile="demo_count 短计数、demo_long 长等待、python_syntax 检查工作区根目录 Python 文件语法。"),
    schema("bg_status", "查询后台任务状态、退出码和输出尾部。", ["job_id"]),
    schema("bg_kill", "终止指定后台任务。", ["job_id"]),
]
EDIT = schema("edit_files", "一批修改多个文件，每个文件仅一条替换。全部预检后一起执行。", ["edits"])
EDIT["parameters"]["properties"]["edits"] = {
    "type": "array", "minItems": 1, "maxItems": 16,
    "items": schema("edit", "", ["path", "old", "new", "expected_sha256"],
                    old="原文中唯一匹配的完整片段。创建文件时填空串。",
                    new="替换后的完整片段或新文件内容。",
                    expected_sha256="已在本轮读取的文件填 read，由服务绑定读取版本。创建文件填 new。")["parameters"]}
DEV_TOOLS = [
    schema("git_status", "查看当前仓库分支、暂存、工作区和未跟踪文件。", []),
    schema("git_diff", "查看当前仓库已暂存和未暂存的文本差异。", []),
    EDIT,
    schema("rollback_changes", "按变更编号撤销本批修改，文件版本必须仍匹配。", ["change_id"]),
]
ALL_TOOLS = TOOLS + DEV_TOOLS
INDEX_TOOLS = [
    schema("symbol_lookup", "按名称查定义、引用、调用关系、文件依赖、三跳内上游调用者和相关测试。同名时用 path 限定定义文件。",
           ["query"], ["path"]),
    schema("project_context", "按任务关键词查找项目中相关代码及上下游片段。", ["query"]),
    schema("lsp_inspect", "查询源码位置的类型、定义、引用和文件诊断。行列从 1 开始，列按 Unicode 字符计。",
           ["path", "line", "column"]),
]
CODE_TOOLS = TOOLS[:3] + DEV_TOOLS[:3] + INDEX_TOOLS
READ_ONLY = {"read_file", "grep", "glob", "bg_status", "skill_load", "ssh_job_status", "git_status", "git_diff"}
READ_ONLY.update(t["name"] for t in INDEX_TOOLS)


def paired_call(call):
    """A valid envelope can receive an error even when the tool or arguments are wrong."""
    if not isinstance(call, dict) or set(call) != {"id", "name", "arguments"}:
        return False
    return (isinstance(call["id"], str) and 0 < len(call["id"]) <= 256
            and isinstance(call["name"], str) and 0 < len(call["name"]) <= 256
            and isinstance(call["arguments"], dict))


def known_call(call, profiles=()):
    if not paired_call(call):
        return False
    spec = next((s["parameters"] for s in ALL_TOOLS + INDEX_TOOLS if s["name"] == call["name"]), None)
    args = call["arguments"]
    if not spec or len(encode(args).encode()) > 65536:
        return False
    props = spec["properties"]
    if not set(spec["required"]) <= args.keys() <= props.keys():
        return False
    for k, v in args.items():
        if props[k]["type"] == "integer":
            if type(v) is not int or not (1 if k in ("line", "column") else 0) <= v <= 2147483647:
                return False
        elif props[k]["type"] == "array":
            keys = set(props[k]["items"]["required"])
            if not isinstance(v, list) or not 1 <= len(v) <= 16 or not all(
                    isinstance(e, dict) and e.keys() == keys and all(isinstance(x, str) for x in e.values()) for e in v):
                return False
        elif not isinstance(v, str):
            return False
    if call["name"] == "bg_start":
        return (args["profile"] in ("demo_count", "demo_long", "python_syntax", "python_unittest")
                or args["profile"] in profiles)
    return call["name"] != "exec_shell" or args.get("profile") == "python_version"


class GatewayFailure(ValueError):
    """Only safe diagnostic codes can enter the event log."""
    def __init__(self, reason, received_delta=False, http_status=None):
        super().__init__(reason)
        self.info = {"reason": reason, "received_delta": received_delta}
        if http_status is not None:
            self.info["http_status"] = http_status
        self.blocked = reason in {"not_connected", "http_rejected", "rejected", "invalid_reply"}


INFERENCE_TIMEOUT = httpx.Timeout(130, connect=5)  # Let the gateway's 120s cloud deadline finish first.
CLOUD_EMBED_MODEL = "embed-gemini"
CLOUD_EMBED_HOSTS = {CLOUD_EMBED_MODEL:"api.pie-xian.com","embed-google":"generativelanguage.googleapis.com"}
CLOUD_IMAGE_MODELS = ("gpt-image-2.6", "gpt-image-2.5", "grok-imagine-image-lite")


class Gateway:
    def __init__(self, url, token, project, tools=TOOLS):
        self.project = project
        self.tools = tools
        self.model_catalog = None
        self.http = httpx.AsyncClient(base_url=url, headers={"Authorization": "Bearer " + token},
                                      trust_env=False, timeout=httpx.Timeout(100, connect=5))

    async def status(self, request_id):
        response = await self.http.get("/v1/requests/" + request_id)
        response.raise_for_status()
        return response.json().get("state", "unknown")

    async def info(self, name):
        response = await self.http.get("/v1/" + name)
        response.raise_for_status()
        return response.json()

    async def catalog(self):
        if self.model_catalog is None:
            try:
                models = await self.info("models")
                self.model_catalog = {k:v for k,v in models.items() if v.get("operation","generation")=="generation"}
            except httpx.HTTPError as exc:
                raise GatewayFailure("not_connected") from exc
        return self.model_catalog

    async def image_models(self):
        # Capabilities are provided by the local gateway without querying any cloud provider.
        try:
            response = await self.http.get("/v1/capabilities", timeout=2)
            response.raise_for_status()
            spec = response.json()["operations"]["image_generation"]
            if not isinstance(spec, dict) or spec.get("available") is not True or not isinstance(spec.get("models"), dict):
                return []
            return [name for name in CLOUD_IMAGE_MODELS if name in spec["models"]]
        except (httpx.HTTPError, KeyError, TypeError, ValueError):
            return []

    async def generate_image(self, request_id, model, prompt, *, allow_cloud=False):
        if model not in CLOUD_IMAGE_MODELS or allow_cloud is not True:
            raise ValueError("explicit image model and permission required")
        payload = dict(request_id=request_id, project_id=self.project,
                       role_or_model="model:" + model, prompt=prompt)
        try:
            response = await self.http.post("/v1/images/generations", json=payload,
                                            headers={"X-Miao-Allow-Cloud":"1"},
                                            timeout=httpx.Timeout(315, connect=5))
            reply = response.json()
            if response.status_code != 200:
                rejected = response.status_code in (400,401,403,413,422,429) or (
                    response.status_code == 502 and isinstance(reply,dict) and reply.get("error") == "rejected")
                raise GatewayFailure("http_rejected" if rejected else "http_uncertain")
            if (not isinstance(reply,dict) or reply.get("model") != model
                    or reply.get("request_id") != request_id):
                raise GatewayFailure("invalid_reply")
            return reply
        except asyncio.CancelledError:
            try:
                await self.http.post("/v1/requests/" + request_id + "/cancel", timeout=2)
            except httpx.HTTPError:
                pass
            raise
        except GatewayFailure:
            raise
        except (httpx.ConnectError,httpx.ConnectTimeout) as exc:
            raise GatewayFailure("not_connected") from exc
        except (httpx.HTTPError,ValueError) as exc:
            raise GatewayFailure("http_uncertain") from exc

    async def _retrieve(self, endpoint, request_id, selector, payload, *, allow_cloud=False):
        # Permission is scoped to this one explicit selector and operation. Never
        # change the shared client headers or permit a role to pick an endpoint.
        cloud_target = endpoint == "embeddings" and selector in {"model:"+k for k in CLOUD_EMBED_HOSTS}
        if type(allow_cloud) is not bool or allow_cloud != cloud_target:
            raise ValueError("cloud embedding requires an explicit model and permission")
        guard = {"X-Miao-Allow-Cloud":"1"} if allow_cloud else {"X-Miao-Local-Only":"1"}
        data = dict(request_id=request_id,project_id=self.project,role_or_model=selector,**payload)
        try:
            response = await self.http.post("/v1/"+endpoint,json=data,timeout=INFERENCE_TIMEOUT,headers=guard)
            if response.status_code != 200:
                reason = "http_rejected" if response.status_code in (400,401,403,404,413,422,429) else "http_uncertain"
                raise GatewayFailure(reason,http_status=response.status_code)
            value=response.json()
            if (not isinstance(value,dict) or value.get("request_id")!=request_id or not value.get("model")
                    or selector.startswith("model:") and value["model"]!=selector[6:]):
                raise GatewayFailure("invalid_reply")
            return value
        except GatewayFailure:
            raise
        except (httpx.ConnectError,httpx.ConnectTimeout) as exc:
            raise GatewayFailure("not_connected") from exc
        except httpx.HTTPError as exc:
            raise GatewayFailure("http_uncertain") from exc
        except ValueError as exc:
            raise GatewayFailure("invalid_reply") from exc

    async def embed(self, request_id, selector, inputs, dimensions=None, *, allow_cloud=False):
        fields={"input":inputs}
        if dimensions is not None:
            fields["dimensions"]=dimensions
        return await self._retrieve("embeddings",request_id,selector,fields,allow_cloud=allow_cloud)

    async def rerank(self, request_id, selector, query, documents, top_n=None):
        fields={"query":query,"documents":documents}
        if top_n is not None:
            fields["top_n"]=top_n
        return await self._retrieve("rerank",request_id,selector,fields)

    def payload(self, request_id, selector, messages, tools):
        return {"request_id": request_id, "project_id": self.project,
                "role_or_model": selector, "messages": messages, "tools": tools, "max_output_tokens": 2048}

    async def measure(self, request_id, selector, messages, tools, *, local_only=False):
        data = self.payload(request_id, selector, messages, tools)
        try:
            response = await self.http.post("/v1/context", json=data,
                                            headers={"X-Miao-Local-Only":"1"} if local_only else {})
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise GatewayFailure("token_counter_unavailable") from exc

    async def generate(self, request_id, selector, messages, tools=None, on_text=None, priority="interactive", *, local_only=False):
        data = self.payload(request_id, selector, messages, self.tools if tools is None else tools)
        received_delta = False
        try:
            async with self.http.stream("POST", "/v1/inference", json=data, timeout=INFERENCE_TIMEOUT,
                                        headers={"X-Miao-Priority": priority, **({"X-Miao-Local-Only":"1"} if local_only else {})}) as response:
                if response.status_code in (400, 401, 403, 404, 413, 422, 429):
                    failure = GatewayFailure("http_rejected", http_status=response.status_code)
                    if response.status_code == 429:
                        await response.aread()
                        try:
                            code = response.json().get("error")
                            if code in ("budget_exceeded", "budget_unresolved", "busy", "queue_cancelled",
                                        "upstream_rate_limited"):
                                failure.info["reason"] = code
                        except (ValueError, AttributeError):
                            pass
                    raise failure
                if response.status_code != 200:
                    raise GatewayFailure("http_uncertain", http_status=response.status_code)
                kind, seq, model, usage = None, 0, None, None
                async for line in response.aiter_lines():
                    if line.startswith("event: "):
                        kind = line[7:]
                        continue
                    if not line.startswith("data: "):
                        continue
                    env = json.loads(line[6:])
                    seq += 1
                    if env["request_id"] != request_id or env["seq"] != seq:
                        raise GatewayFailure("bad_sequence", received_delta)
                    value = env["data"]
                    if seq == 1 and kind == "started":
                        model = value["model"]
                    elif kind == "error":
                        code = value if value in ("rejected", "interrupted", "cancel_requested") else "unknown"
                        raise GatewayFailure(code, received_delta)
                    elif not model:
                        raise GatewayFailure("missing_start", received_delta)
                    elif kind in ("text_delta", "tool_delta"):
                        received_delta = True
                        if kind == "text_delta" and on_text:
                            on_text(value)
                    elif kind == "usage":
                        usage = value
                    elif kind == "completed":
                        calls = value.get("tool_calls", [])
                        if (value.get("role") != "assistant" or not isinstance(value.get("content"), str)
                                or not isinstance(calls, list) or len(calls) > 16
                                or not all(paired_call(c) for c in calls)
                                or len(set(c["id"] for c in calls)) != len(calls)):
                            raise GatewayFailure("invalid_reply", received_delta)
                        return value, model, usage
                    else:
                        raise GatewayFailure("bad_event", received_delta)
                    kind = None
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            raise GatewayFailure("not_connected") from exc
        except httpx.TransportError as exc:
            raise GatewayFailure("transport_error", received_delta) from exc
        raise GatewayFailure("missing completed", received_delta)


class Runner:
    def __init__(self, binary: Path, root: Path, jobs_dir=None, profiles=None):
        self.binary, self.root = binary.resolve(), root.resolve()
        self.jobs_dir = jobs_dir
        self.config = {"jobs_dir": str(jobs_dir), "profiles": profiles or {},
                       "changes_dir": str(jobs_dir.parent / "changes")} if jobs_dir else {}
        if git := shutil.which("git", path=os.environ.get("PATH", "")):
            self.config["git_path"] = str(Path(git).resolve())
        self.lock, self.proc, self.seq = asyncio.Lock(), None, 0

    async def close(self):
        p, self.proc = self.proc, None
        if p is None:
            return
        if p.returncode is None:
            p.stdin.close()
            try:
                await asyncio.wait_for(p.wait(), 2)
            except asyncio.TimeoutError:
                p.kill()
                await p.wait()

    async def rpc(self, method, params):
        self.seq += 1
        obj = {"jsonrpc": "2.0", "method": method, "params": params, "id": self.seq}
        self.proc.stdin.write(encode(obj).encode() + b"\n")
        await self.proc.stdin.drain()
        reply = json.loads(await self.proc.stdout.readline())
        if reply.get("jsonrpc") != "2.0" or reply.get("id") != self.seq:
            raise ValueError("wrong runner response")
        return reply

    async def start(self):
        if self.proc and self.proc.returncode is None:
            return
        env = {k: v for k, v in os.environ.items()
               if k.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG"}}
        self.proc = await asyncio.create_subprocess_exec(
            str(self.binary), str(self.root), sys.executable,
            cwd=self.binary.parent, env=env, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, limit=1048576)
        reply = await self.rpc("initialize", self.config)
        if "error" in reply:
            raise ValueError(reply["error"]["message"])
        init = reply["result"]
        if init["protocol"] != "miao.tools.v1" or set(init["tools"]) != {x["name"] for x in ALL_TOOLS}:
            raise ValueError("incompatible tool contract")

    async def execute(self, op, call, approved):
        async with self.lock:
            try:
                async with asyncio.timeout(15):
                    await self.start()
                    data = {"operation_id": op, "name": call["name"], "arguments": call["arguments"]}
                    reply = await self.rpc("tools.prepare", data)
                    if "error" in reply:
                        return {"status": "failed", "error": reply["error"]["message"]}
                    prepared = reply["result"]
                    if prepared["requires_approval"] != (call["name"] not in READ_ONLY):
                        raise ValueError("policy mismatch")
                    reply = await self.rpc("tools.execute", {"operation_id": op,
                        "ticket": prepared["ticket"], "approved": approved})
                    if "error" in reply:
                        return {"status": "failed", "error": reply["error"]["message"]}
                    return {"status": "ok", "result": reply["result"]}
            except BaseException:
                await self.close()
                raise
