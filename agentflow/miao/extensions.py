"""Owner-configured SSH profiles and allowlisted MCP tools."""
import asyncio
from copy import deepcopy
from contextlib import AsyncExitStack
import json
import os
import re
import sys
from urllib.parse import urlsplit

from . import anysearch
from .clients import READ_ONLY, TOOLS, encode, schema
from .skills import discover
from .store import fingerprint, uid


async def managed_streams(stack, server, source, workspace, cwd):
    """Open one approved transport without ambient authorization or proxy credentials."""
    from .extensions_config import resolve
    fields, hidden = resolve(server, source)
    if "command" in server:
        from mcp import StdioServerParameters
        from mcp.client.stdio import stdio_client

        cmd = server["command"]
        args = [str(workspace) if a == "{workspace}" else a for a in server["args"]]
        params = StdioServerParameters(command=sys.executable if cmd == "{python}" else cmd,
                                       args=args, cwd=cwd, env={"PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1", **fields})
        sink = stack.enter_context(open(os.devnull, "w"))
        return await stack.enter_async_context(stdio_client(params, errlog=sink)), hidden
    if server["url"] == anysearch.URL:
        cfg = {"url": anysearch.URL}
        key = None
        if "Authorization" in fields:
            cfg["headers"] = {"Authorization": anysearch.AUTH}
            key = fields["Authorization"].removeprefix("Bearer ")
        return await anysearch.connect(stack, cfg, key=key), hidden

    import httpx
    from mcp.client.streamable_http import streamable_http_client
    client = await stack.enter_async_context(httpx.AsyncClient(
        headers=fields, trust_env=False, follow_redirects=False, timeout=httpx.Timeout(35, connect=8)))
    reader, writer, _ = await stack.enter_async_context(streamable_http_client(server["url"], http_client=client))
    return (reader, writer), hidden


async def discover_tools(name, server, work):
    """Only invoked by the owner's explicit connection test. Never invoke a tool."""
    from mcp import ClientSession
    from .extensions_config import NAME

    async with asyncio.timeout(20), AsyncExitStack() as stack:
        streams, hidden = await managed_streams(stack, server, os.environ, work, work)
        session = await stack.enter_async_context(ClientSession(*streams))
        await session.initialize()
        names, cursor = [], None
        while True:
            page = await session.list_tools(cursor=cursor)
            for item in page.tools:
                if not NAME.fullmatch(f"mcp__{name}__{item.name}") or any(s in item.name for s in hidden):
                    continue
                if server.get("url") == anysearch.URL:
                    if item.name != "search":
                        continue
                    anysearch.search_spec("search", item.inputSchema)
                names.append(item.name)
            cursor = page.nextCursor
            if not cursor:
                return sorted(set(names))


class MCPPool:
    """Keep SDK context managers in their originating task across HTTP requests."""
    def __init__(self, path, workspace=None):
        self.path = path
        self.workspace = workspace
        self.entries = {}
        self.hidden = {}
        self.inflight = set()
        self.ready = asyncio.get_running_loop().create_future()
        self.stop = asyncio.Event()
        self.task = asyncio.create_task(self.serve())

    async def serve(self):
        try:
            async with AsyncExitStack() as stack:
                config = json.loads(self.path.read_text(encoding="utf-8-sig"))
                if ("servers" in config) == ("mcpServers" in config):
                    raise ValueError("use one MCP server map")
                for alias, server in config.get("servers", config.get("mcpServers")).items():
                    if "mcpServers" in config and "url" not in server:
                        raise ValueError("use servers for trusted stdio commands")
                    async with asyncio.timeout(15):
                        await self.connect(stack, alias, server)
                if "managed_mcp" in config:
                    from .extensions_config import runtime_servers
                    for alias, server in runtime_servers(config).items():
                        # A missing optional server must not lock the owner out of settings.
                        try:
                            async with asyncio.timeout(20), AsyncExitStack() as opening:
                                await self.connect(opening, alias, server, managed=True)
                                stack.push_async_callback(opening.pop_all().aclose)
                        except Exception:
                            print(f"MCP {alias} 未连接，请在扩展设置中重新测试。", file=sys.stderr)
                self.ready.set_result(None)
                await self.stop.wait()
        except Exception as exc:
            if not self.ready.done():
                self.ready.set_exception(ValueError("MCP discovery failed"))
                return
            if not self.stop.is_set():
                raise RuntimeError("MCP session lost") from exc

    async def connect(self, stack, alias, server, *, managed=False):
        from jsonschema.validators import validator_for
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        from referencing import Registry

        if not re.fullmatch(r"[a-zA-Z0-9_-]+", alias):
            raise ValueError("invalid server alias")
        remote = "url" in server
        search = remote and (not managed or server["url"] == anysearch.URL)
        hidden = set()
        if managed:
            source = json.loads(os.getenv("MIAO_EXT_REFS", "{}"))
            streams, hidden = await managed_streams(stack, server, source, self.workspace, self.path.parent)
        elif remote:
            streams = await anysearch.connect(stack, server)
        else:
            cmd = server["command"]
            args = [str(self.workspace) if a == "{workspace}" else a for a in server.get("args", [])]
            params = StdioServerParameters(command=sys.executable if cmd == "{python}" else cmd,
                                           args=args, cwd=self.path.parent,
                                           env={"PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"})
            streams = await stack.enter_async_context(stdio_client(params))
        session = await stack.enter_async_context(ClientSession(*streams))
        info = (await session.initialize()).serverInfo
        if (remote and anysearch.contains_credential(info.version)) or any(s in info.version for s in hidden):
            raise ValueError("unexpected credential in server version")
        pending = {"search"} if search else set(server["tools"])
        entries = {}
        cursor = None
        while pending:
            page = await session.list_tools(cursor=cursor)
            for item in page.tools:
                if item.name not in pending:
                    continue
                name = f"mcp__{alias}__{item.name}"
                if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", name) or name in self.entries:
                    raise ValueError("invalid or duplicate tool name")
                spec = {"name": name, "description": item.description or item.name,
                        "parameters": item.inputSchema}
                if search:
                    spec = anysearch.search_spec(name, item.inputSchema)
                if any(s in encode(spec) for s in hidden):
                    raise ValueError("credential in MCP metadata")
                schema = spec["parameters"]
                validator = validator_for(schema)
                validator.check_schema(schema)
                binding = {"server": alias, "version": info.version, "tool": item.name,
                           "schema_sha256": fingerprint(spec), "connection": uid()}
                if search:
                    binding.update(anysearch.BINDING, upstream_sha256=fingerprint(item.inputSchema))
                else:
                    binding["configuration_sha256"] = fingerprint(server)
                    if remote:
                        endpoint = urlsplit(server["url"])
                        binding.update(origin=f"{endpoint.scheme}://{endpoint.netloc}", transport="streamable_http")
                    if (not managed and len(args) >= 3 and args[-2]=="serve" and re.fullmatch("[0-9a-f]{64}",args[-1])
                            and str(args[-3]).endswith("plugin_sdk.py")):
                        binding["plugin"] = True
                entries[name] = (spec, binding, validator(schema, registry=Registry()), session)
                pending.remove(item.name)
            cursor = page.nextCursor
            if not cursor:
                break
        if pending:
            raise ValueError("configured tool was not advertised")
        self.entries.update(entries)
        self.hidden.update(dict.fromkeys(entries, hidden))

    async def call(self, name, args):
        _, binding, _, session = self.entries[name]
        task = asyncio.create_task(asyncio.wait_for(
            session.call_tool(binding["tool"], arguments=args), 30))
        self.inflight.add(task)
        try:
            return await task
        finally:
            self.inflight.discard(task)

    async def close(self):
        # The new pool is already visible. Drain calls dispatched to the old session.
        if self.inflight:
            await asyncio.gather(*self.inflight, return_exceptions=True)
        self.stop.set()
        await self.task


class Extensions:
    def __init__(self, ssh=None, mcp=None, *, root=None, jobs=None, skills=None):
        self.mcp_path = mcp
        self.root = root
        self.pool = None
        self.ssh = None
        self.base = deepcopy(TOOLS)
        self.lock = asyncio.Lock()
        self.skills, self.profiles = discover(skills) if skills else ({}, {})
        if self.skills:
            index = {k: v[0]["description"] for k, v in self.skills.items()}
            self.base.append(schema("skill_load", "按名称加载技能说明，读取不会执行脚本。可用技能为 "
                                    + encode(index), ["name"]))
        if jobs:
            profiles = json.loads(jobs.read_text(encoding="utf-8-sig"))["profiles"]
            if profiles.keys() & self.profiles.keys():
                raise ValueError("profile name conflicts with a skill")
            self.profiles.update(profiles)
        if self.profiles:
            spec = next(item for item in self.base if item["name"] == "bg_start")
            field = spec["parameters"]["properties"]["profile"]
            field["description"] += " 其他可选预设为 " + "、".join(self.profiles)
        if ssh:
            from .ssh import SSHExecutor
            self.ssh = SSHExecutor(ssh)
            self.base.append(schema("ssh_exec", "在指定 SSH 目标执行固定预设。可用目标与预设为 "
                                    + encode(self.ssh.catalog()), ["target", "profile"]))
            if targets := self.ssh.job_catalog():
                self.base.extend([
                    schema("ssh_job_start", "提交远程后台作业。目标和预设为 " + encode(targets),
                           ["target", "profile"]),
                    schema("ssh_job_status", "查询远程作业状态和日志尾部。", ["target", "job_id"]),
                    schema("ssh_job_kill", "请求终止远程后台作业。", ["target", "job_id"])])
        self.external = {item["name"] for item in self.base[len(TOOLS):]}
        self.tools = self.base.copy()

    async def reload(self):
        if self.mcp_path:
            async with self.lock:
                pool = MCPPool(self.mcp_path, self.root)
                try:
                    await pool.ready
                except BaseException:
                    await pool.close()
                    raise
                old, self.pool = self.pool, pool
                self.tools[:] = self.base + [entry[0] for entry in pool.entries.values()]
                if old:
                    await old.close()
        return self.tools

    async def close(self):
        if self.pool:
            await self.pool.close()

    def searches(self):
        if not self.pool:
            return []
        return [spec for spec, binding, _, _ in self.pool.entries.values()
                if binding.get("origin") == anysearch.ORIGIN and binding["tool"] == "search"]

    def has(self, name):
        return bool(name in self.external or (self.pool and name in self.pool.entries))

    def binding(self, call, pool):
        name, args = call["name"], call["arguments"]
        if len(encode(args).encode()) > 65536:
            return None
        if name == "bg_start" and isinstance(args.get("profile"), str):
            if profile := self.profiles.get(args["profile"]):
                return {"command": profile["command"], "args": profile.get("args", []),
                        "timeout_ms": profile["timeout_ms"]}
        elif name == "skill_load" and args.keys() == {"name"} and isinstance(args["name"], str):
            if skill := self.skills.get(args["name"]):
                return skill[0]
        elif name in self.external and name.startswith("ssh_job_"):
            return self.ssh.describe_job(name, args)
        elif self.ssh and name == "ssh_exec":
            if args.keys() == {"target", "profile"} and all(isinstance(x, str) for x in args.values()):
                return self.ssh.describe(**args)
        elif pool and name in pool.entries:
            from referencing.exceptions import Unresolvable
            _, binding, validator, _ = pool.entries[name]
            payload = encode(args)
            if ("origin" in binding and anysearch.contains_credential(payload)) or any(
                    secret in payload for secret in pool.hidden.get(name, ())):
                return None
            try:
                if validator.is_valid(args):
                    return binding
            except Unresolvable:
                return None

    async def execute(self, op, call, approved):
        if not approved and call["name"] not in READ_ONLY:
            return {"status": "denied"}
        name, args = call["name"], call["arguments"]
        if name == "skill_load":
            meta, instructions = self.skills[args["name"]]
            return {"status": "ok", "result": meta | {"instructions": instructions}}
        if name.startswith("ssh_job_"):
            return await self.ssh.execute_job(op, name, args, approved)
        if name == "ssh_exec":
            return await self.ssh.execute(**args, approved=True)
        pool = self.pool
        binding = pool.entries[name][1]
        reply = await pool.call(name, args)
        result = reply.structuredContent
        if result is None:
            result = [c.text for c in reply.content if c.type == "text"]
        rendered = encode(result)
        if ("origin" in binding and anysearch.contains_credential(rendered)) or any(
                secret in rendered for secret in pool.hidden.get(name, ())):
            return {"status":"failed", "error":"credential_in_response"}
        if len(rendered.encode()) > 16384:
            result = {"truncated": True, "preview": rendered[:4096]}
        outcome = {"status": "failed" if reply.isError else "ok", "result": result}
        if "origin" in binding:
            outcome["mcp"] = {k:binding[k] for k in ("server", "tool", "origin", "transport")}
        return outcome
