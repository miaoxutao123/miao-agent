"""Minimal LSP JSON-RPC peer. Only configuration and read-only requests."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import unquote, urlsplit


def uri_path(uri):
    parsed = urlsplit(uri)
    if parsed.scheme == "file" and not parsed.netloc:
        path = unquote(parsed.path)
        # VS Code URIs encode the drive colon (file:///c%3A/...), unlike Path.as_uri().
        return Path(path[1:] if os.name == "nt" and path[:1] == "/" and path[2:3] == ":" else path)


class ServerError(RuntimeError):
    pass


def environment(command, home):
    # PATH for child tools is curated independently of the owner's shell.
    env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR", "COMSPEC"}}
    system = Path(os.environ["SystemRoot"]) / "System32" if os.name == "nt" else Path("/usr/bin")
    env.update({k: str(home) for k in ("HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TMP", "TEMP",
                                       "TMPDIR", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "CARGO_HOME")})
    env.update(PATH=os.pathsep.join(map(str, (Path(command[0]).parent, Path(sys.executable).parent, system))),
               LANG="C.UTF-8", GOPROXY="off", GOSUMDB="off", GOTOOLCHAIN="local", GOTELEMETRY="off",
               GOENV="off", GOWORK="off", CGO_ENABLED="0", GOFLAGS="-mod=readonly",
               GOCACHE=str(home / "gocache"), GOPATH=str(home / "go"),
               PYTHONNOUSERSITE="1", PYTHONUTF8="1", PYTHONSAFEPATH="1", PYTHONDONTWRITEBYTECODE="1",
               CARGO_NET_OFFLINE="true", RUSTUP_AUTO_INSTALL="0")
    return env


class Peer:
    def __init__(self, root, config):
        self.folder = {"uri": root.as_uri(), "name": root.name}
        self.settings = config
        self.seq = 0
        self.pending = {}
        self.diagnostics = {}
        self.changed = asyncio.Event()
        self.ready = asyncio.Event()
        self.proc = None

    async def start(self, command, root, options):
        self.proc = await asyncio.create_subprocess_exec(
            *command, cwd=root, env=environment(command, root.parent),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.reader = asyncio.create_task(self._read(), name="lsp-jsonrpc")
        init = await self.call("initialize", {
            "processId": os.getpid(), "rootUri": root.as_uri(), "workspaceFolders": [self.folder],
            "clientInfo": {"name": "MiaoAgent"}, "initializationOptions": options,
            "capabilities": {"general": {"positionEncodings": ["utf-16"]},
                             "experimental": {"serverStatusNotification": True},
                             "workspace": {"configuration": True, "workspaceFolders": True},
                             "textDocument": {"hover": {"contentFormat": ["markdown", "plaintext"]},
                                              "publishDiagnostics": {"versionSupport": True}}}})
        self.capabilities = init["capabilities"]
        self.tell("initialized", {})
        self.tell("workspace/didChangeConfiguration", {"settings": self.settings})

    def _send(self, **message):
        data = json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False).encode()
        self.proc.stdin.write(f"Content-Length: {len(data)}\r\n\r\n".encode() + data)

    def tell(self, method, params):
        self._send(method=method, params=params)

    async def call(self, method, params):
        if self.reader.done():
            raise ServerError("language server disconnected")
        self.seq += 1
        ident = self.seq
        self.pending[ident] = reply = asyncio.get_running_loop().create_future()
        try:
            self._send(id=ident, method=method, params=params)
            await self.proc.stdin.drain()
            return await reply
        finally:
            self.pending.pop(ident, None)

    def _configuration(self, item):
        data = self.settings
        if item.get("section"):
            for key in item["section"].split("."):
                data = data.get(key, {})
        return data

    def _respond(self, request):
        method = request["method"]
        answer = None
        if method == "workspace/configuration":
            answer = [self._configuration(item) for item in request["params"]["items"]]
        elif method == "workspace/workspaceFolders":
            answer = [self.folder]
        elif method == "workspace/applyEdit":
            answer = {"applied": False}
        elif method not in ("client/registerCapability", "client/unregisterCapability", "window/workDoneProgress/create",
                            "window/showMessageRequest", "workspace/diagnostic/refresh"):
            self._send(id=request["id"], error={"code": -32601, "message": "unsupported client method"})
            return
        self._send(id=request["id"], result=answer)

    async def _read(self):
        stream = self.proc.stdout
        try:
            while True:
                headers = await stream.readuntil(b"\r\n\r\n")
                size = next((int(h.split(b":", 1)[1]) for h in headers.splitlines()
                             if h.lower().startswith(b"content-length:")), 0)
                if not 0 < size <= 16 << 20:
                    break
                frame = json.loads(await stream.readexactly(size))
                if frame.get("method") == "textDocument/publishDiagnostics":
                    item = frame["params"]
                    self.diagnostics[uri_path(item["uri"])] = item
                    self.changed.set()
                elif frame.get("method") == "experimental/serverStatus":
                    if frame["params"].get("quiescent"):
                        self.ready.set()
                elif "method" in frame:
                    if "id" in frame:
                        self._respond(frame)
                else:
                    future = self.pending.get(frame.get("id"))
                    if future and not future.done():
                        if "error" in frame:
                            future.set_exception(ServerError("language server request failed"))
                        else:
                            future.set_result(frame.get("result"))
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, OSError, ValueError):
            pass
        finally:
            for reply in self.pending.values():
                if not reply.done():
                    reply.set_exception(ServerError("language server disconnected"))
            self.changed.set()
            self.ready.set()

    async def close(self):
        if not self.proc:
            return
        try:
            async with asyncio.timeout(3):
                if self.proc.returncode is None:
                    await self.call("shutdown", None)
                    self.tell("exit", None)
                    self.proc.stdin.close()
                await self.proc.wait()
        except (TimeoutError, ServerError, OSError):
            if self.proc.returncode is None:
                self.proc.kill()
            await self.proc.wait()
        await self.reader
