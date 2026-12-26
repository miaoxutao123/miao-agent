"""Per-workspace, read-only language servers over the index's filtered source set."""
import asyncio
import os
from pathlib import Path
import re
import sys
import tempfile

from .lsp_transport import Peer, ServerError, uri_path
from .lsp_projects import project_files
from .project_index import family
from .store import Conflict

HOME = Path(__file__).resolve().parents[2] / "lsp"
MODULES = HOME / "node_modules"
SERVERS = {"py": "pyright", "js": "typescript-language-server", "go": "gopls", "rs": "rust-analyzer"}
LANGS = {"py": "python", "js": "javascript", "ts": "typescript", "tsx": "typescriptreact",
         "go": "go", "rs": "rust"}
CONFIG = {"py": {"python": {"pythonPath": sys.executable, "analysis": {
    "typeCheckingMode": "basic", "diagnosticMode": "openFilesOnly", "useLibraryCodeForTypes": False}}},
    "rs": {"rust-analyzer": {"cargo": {"buildScripts": {"enable": False}},
                             "procMacro": {"enable": False}, "checkOnSave": False}}}
LIMIT = 48


def _commands():
    result = {}
    name = "node.exe" if os.name == "nt" else "node"
    node = next((folder / name for folder in [HOME, *map(Path, os.get_exec_path())]
                 if folder.is_absolute() and (folder / name).is_file()), None)
    for group, cli in (("py", "pyright/langserver.index.js"), ("js", "typescript-language-server/lib/cli.mjs")):
        if group == "js" and not (MODULES / "typescript/lib/tsserver.js").is_file():
            continue
        if node and (MODULES / cli).is_file():
            result[group] = [str(node), str(MODULES / cli), "--stdio"]
    for group, name in (("go", "MIAO_GOPLS"), ("rs", "MIAO_RUST_ANALYZER")):
        exe = Path(os.getenv(name, ""))
        if exe.is_absolute() and exe.is_file():
            result[group] = [str(exe)]
    return result


def _point(src, pos):
    line = min(pos["line"], len(src.lines) - 1)
    encoded = src.lines[line].encode("utf-16-le")[:pos["character"] * 2]
    return line + 1, len(encoded.decode("utf-16-le", "ignore")) + 1


def _location(src, span):
    line, column = _point(src, span["start"])
    end_line, end_column = _point(src, span["end"])
    return dict(path=src.path, line=line, column=column, end_line=end_line, end_column=end_column)


def _text(contents):
    if isinstance(contents, list):
        return "\n".join(map(_text, contents))
    return contents.get("value", "") if isinstance(contents, dict) else contents or ""


def _fallback(index, result, docs):
    src = docs[result["path"]]
    text, column = src.lines[result["line"] - 1], result["column"] - 1
    name = next((m[0] for m in re.finditer(r"\w+", text) if m.start() <= column < m.end()), "")
    if not name:
        return result
    records = index.lookup(name, limit=LIMIT)
    for field in ("definitions", "references"):
        for row in records[field]:
            if row["path"] not in docs:
                continue
            snippet = row["snippet"].split("\n")[0]
            start = max(0, snippet.find(name)) + 1
            result[field].append(dict(path=row["path"], line=row["line"], column=start,
                                      end_line=row["line"], end_column=start + len(name), snippet=snippet))
    result["truncated"] = records["truncated"]
    return result


class Session:
    def __init__(self, group, project):
        self.temp = tempfile.TemporaryDirectory(prefix="miao-lsp-")
        self.root = Path(self.temp.name).resolve() / "work"
        self.root.mkdir()
        self.group = group
        self.project = project
        self.peer = Peer(self.root, CONFIG.get(group, {}))
        self.files = {}
        self.versions = {}

    async def close(self):
        try:
            await self.peer.close()
        finally:
            await asyncio.to_thread(self.temp.cleanup)

    def _mirror(self, docs):
        changes = []
        if not self.peer.proc:
            for name, content in self.project.items():
                (self.root / name).write_text(content, encoding="utf-8", newline="\n")
        for path in self.files.keys() - docs.keys():
            file = self.root / path
            file.unlink()
            changes.append({"uri": file.as_uri(), "type": 3})
        for path, src in docs.items():
            if self.files.get(path) is src:
                continue
            file = self.root / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("\n".join(src.lines), encoding="utf-8", newline="\n")
            changes.append({"uri": file.as_uri(), "type": 2 if path in self.files else 1})
        return changes

    async def sync(self, command, docs, paths):
        # Cancellation must not delete a temp tree that a worker is still writing.
        task = asyncio.create_task(asyncio.to_thread(self._mirror, docs))
        try:
            changes = await asyncio.shield(task)
        finally:
            await task
        if not self.peer.proc:
            options = {}
            if self.group == "js":
                options = {"disableAutomaticTypingAcquisition": True,
                           "tsserver": {"path": str(MODULES / "typescript/lib/tsserver.js"), "useSyntaxServer": "never"}}
            if self.group == "rs":
                options = CONFIG["rs"]["rust-analyzer"]
            await self.peer.start(command, self.root, options)
        elif changes:
            for path in self.versions.keys() - docs.keys():
                self.peer.tell("textDocument/didClose", {"textDocument": {"uri": (self.root / path).as_uri()}})
                del self.versions[path]
            self.peer.diagnostics.clear()
            self.peer.tell("workspace/didChangeWatchedFiles", {"changes": changes})
        # Refresh open buffers even when only an imported module changed.
        active = set(self.versions) | set(paths) if changes else set(paths) - self.versions.keys()
        if self.group == "rs" and changes and self.files:
            # Publish changed modules in the same batch as their open callers.
            active.update(p for p in docs if self.files.get(p) is not docs[p])
        for path in sorted(active):
            src = docs[path]
            version = self.versions.get(path, 0) + 1
            self.versions[path] = version
            doc = {"uri": (self.root / path).as_uri(), "version": version}
            text = "\n".join(src.lines)
            if version == 1:
                lang = "javascriptreact" if path.endswith(".jsx") else LANGS[src.lang]
                self.peer.tell("textDocument/didOpen", {"textDocument": {**doc, "languageId": lang, "text": text}})
            else:
                self.peer.tell("textDocument/didChange", {"textDocument": doc, "contentChanges": [{"text": text}]})
        self.files = docs
        await self.peer.proc.stdin.drain()
        if self.group == "rs":
            # rust-analyzer accepts queries before its module graph is ready.
            await self.peer.ready.wait()

    def locations(self, items):
        out = []
        for item in ([items] if isinstance(items, dict) else items or []):
            file = uri_path(item.get("targetUri") or item["uri"])
            if not file or not file.is_relative_to(self.root):
                continue
            src = self.files.get(file.relative_to(self.root).as_posix())
            if src:
                row = _location(src, item.get("targetSelectionRange") or item["range"])
                row["snippet"] = src.lines[row["line"] - 1][:240]
                out.append(row)
                if len(out) > LIMIT:
                    break
        return out

    async def inspect(self, path, pos, result):
        params = {"textDocument": {"uri": (self.root / path).as_uri()}, "position": pos}
        for method in ("definition", "hover", "references"):
            if self.peer.capabilities.get(method + "Provider") in (None, False):
                continue
            if method == "references":
                params["context"] = {"includeDeclaration": False}
            response = await self.peer.call("textDocument/" + method, params)
            if method == "hover":
                hover = _text((response or {}).get("contents"))
                result["hover"] = hover[:2500]
                result["truncated"] |= len(hover) > 2500
            else:
                items = self.locations(response)
                result[method if method == "references" else "definitions"] = items[:LIMIT]
                result["truncated"] |= len(items) > LIMIT

    async def _typescript(self, path):
        # tsserver may publish partial syntax results first, or suppress a
        # second clean result. Explicitly await both checks for this version.
        def position(loc):
            return {"line": loc["line"] - 1, "character": loc["offset"] - 1}

        args = {"file": (self.root / path).as_uri(), "includeLinePosition": True}
        rows = []
        for check in ("syntacticDiagnosticsSync", "semanticDiagnosticsSync"):
            response = await self.peer.call("workspace/executeCommand", {
                "command": "typescript.tsserverRequest", "arguments": [check, args]})
            if not response or not response.get("success"):
                raise ServerError("tsserver check failed")
            for item in response["body"]:
                span = {"start": position(item["startLocation"]), "end": position(item["endLocation"])}
                rows.append({**_location(self.files[path], span), "message": item["message"][:1000],
                             "severity": item["category"], "source": "typescript", "code": item["code"]})
        return rows

    async def diagnostics(self, path):
        file = self.root / path
        if self.group == "js":
            return await self._typescript(path)
        if "diagnosticProvider" in self.peer.capabilities:
            reply = await self.peer.call("textDocument/diagnostic", {"textDocument": {"uri": file.as_uri()}})
            items = reply["items"]
        else:
            while True:
                self.peer.changed.clear()
                current = self.peer.diagnostics.get(file)
                if current and current.get("version") in (None, self.versions[path]):
                    items = current["diagnostics"]
                    break
                if self.peer.reader.done():
                    raise ServerError("disconnected")
                await self.peer.changed.wait()
        severity = {1: "error", 2: "warning", 3: "information", 4: "hint"}
        return [{**_location(self.files[path], item["range"]), "message": item["message"][:1000],
                 "severity": severity.get(item.get("severity"), "error"),
                 "code": item.get("code"), "source": item.get("source", SERVERS[self.group])}
                for item in items]


class LanguageServices:
    """One lazy client per workspace and language, with bounded idle process count."""
    def __init__(self, commands=None):
        self.commands = _commands() if commands is None else commands
        self.sessions = {}
        self.lock = asyncio.Lock()

    def status(self):
        return [dict(language=LANGS[k], server=SERVERS[g], available=g in self.commands)
                for k, g in (("py", "py"), ("ts", "js"), ("js", "js"), ("go", "go"), ("rs", "rs"))]

    async def close(self, root=None):
        async with self.lock:
            for key in list(self.sessions):
                if root is None or key[0] == Path(root).absolute():
                    await self.sessions.pop(key).close()

    async def _run(self, index, docs, paths, manifests, result=None, pos=None, checked=None):
        group = family(docs[paths[0]])
        if group not in self.commands:
            return []
        key = index.root, group
        project = project_files(group, docs, manifests)
        session = self.sessions.pop(key, None)
        if session and session.project != project:
            await session.close()
            session = None
        if not session:
            if len(self.sessions) >= 4:
                await self.sessions.pop(next(iter(self.sessions))).close()
            session = Session(group, project)
        self.sessions[key] = session
        rows = []
        try:
            async with asyncio.timeout(20):
                await session.sync(self.commands[group], docs, paths)
                if result is not None:
                    await session.inspect(paths[0], pos, result)
                    result.update(available=True, reason=None)
                try:
                    # Quick symbol lookups may return before diagnostics. A batch review
                    # needs both baseline and candidate evidence, including cold starts.
                    async with asyncio.timeout(5 if result is not None else None):
                        for path in paths:
                            rows.extend(await session.diagnostics(path))
                            if checked is not None:
                                checked.append(path)
                except TimeoutError:
                    return rows
                if result is not None:
                    result["diagnostics_ready"] = True
                return rows
        except (OSError, TimeoutError, ServerError, asyncio.CancelledError) as exc:
            await self.sessions.pop(key).close()
            if isinstance(exc, asyncio.CancelledError):
                raise
            if result is not None:
                result.update(available=False, reason="语言服务超时或连接失败", definitions=[], references=[], hover="")
            return rows

    async def query(self, index, path, line=1, column=1):
        path = path.replace("\\", "/")
        async with self.lock:
            manifests = {}
            groups = await asyncio.to_thread(index.documents, [path], manifests=manifests)
            if not groups:
                raise Conflict("file not in project index")
            docs = next(iter(groups.values()))
            src = docs[path]
            if not (1 <= line <= len(src.lines) and 1 <= column <= len(src.lines[line - 1]) + 1):
                raise Conflict("position outside document")
            prefix = src.lines[line - 1][:column - 1]
            pos = {"line": line - 1, "character": len(prefix.encode("utf-16-le")) // 2}
            result = dict(path=path, line=line, column=column, language=LANGS[src.lang],
                          server=SERVERS[family(src)], available=False, reason="未安装语言服务",
                          definitions=[], references=[], hover="", diagnostics=[],
                          diagnostics_ready=False, truncated=False)
            rows = await self._run(index, docs, [path], manifests, result, pos)
            if not result["available"]:
                return await asyncio.to_thread(_fallback, index, result, docs)
            result["diagnostics"] = rows[:LIMIT]
            result["truncated"] |= len(rows) > LIMIT
            return result

    async def diagnostics(self, index, paths, *, checked=None):
        async with self.lock:
            names = dict.fromkeys(path.replace("\\", "/") for path in paths)
            if not names:
                return []
            manifests = {}
            groups = await asyncio.to_thread(index.documents, names, manifests=manifests)
            rows = []
            for docs in groups.values():
                batch = [p for p in names if p in docs]
                rows.extend(await self._run(index, docs, batch, manifests, checked=checked))
            return rows
