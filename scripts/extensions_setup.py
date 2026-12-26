"""Local owner-only MCP and skill configuration. Requests enter through standard input."""
import argparse
import asyncio
import base64
from contextlib import contextmanager
import json
import logging
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "agentflow") not in sys.path:
    sys.path.insert(0, str(ROOT / "agentflow"))

from miao import anysearch, skills
from miao.extensions_config import (SetupError, pack, refs, runtime_servers, server_spec, unpack,
                                    validate_tools, validate_url)


def load(path):
    if not path.exists():
        return {"mcp": {}, "skills": {}}
    return unpack(path.read_bytes())


def store(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = pack(state)
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        f.write(data)
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def mcp_rows(raw):
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        raise SetupError("MCP JSON 格式不正确，请检查引号和逗号。") from None
    if not isinstance(value, dict) or ("servers" in value) == ("mcpServers" in value):
        raise SetupError("请粘贴包含 mcpServers 的 JSON 对象。")
    servers = value.get("mcpServers", value.get("servers"))
    if not isinstance(servers, dict) or not servers:
        raise SetupError("mcpServers 中至少需要一个具名服务。")
    rows = {}
    for name, source in servers.items():
        server = server_spec(name, source)
        if server.get("url") == anysearch.URL and "tools" not in source:
            server["tools"] = ["search"]
        else:
            server["tools"] = validate_tools(name, source.get("tools", []))
        rows[name] = {"server": server, "enabled": False}
    return rows


def skill_rows(raw):
    if not isinstance(raw, str) or not raw.strip():
        raise SetupError("请选择技能文件夹或包含多个技能的父目录。")
    directory = Path(raw).expanduser().resolve(strict=True)
    if not directory.is_dir():
        raise SetupError("请选择文件夹。")
    path = directory / "SKILL.md"
    files = [path] if path.is_file() else sorted(directory.glob("*/SKILL.md"))
    if not files:
        raise SetupError("在所选文件夹或它的直接子目录中找不到 SKILL.md。")
    rows = {}
    for path in files:
        if path.resolve() != path:
            raise SetupError("请直接选择技能原目录。")
        try:
            catalog, _ = skills.discover_files([path])
        except Exception:
            raise SetupError("检查 SKILL.md 的 YAML 头、正文及与目录一致的英文小写技能名。") from None
        meta, _ = next(iter(catalog.values()))
        rows[meta["name"]] = {"path": str(path.parent), "description": meta["description"][:512], "enabled": False}
    return rows


def public(rows):
    result = []
    for name, item in rows.items():
        if "server" not in item:
            result.append(dict(name=name, **item))
            continue
        server = item["server"]
        if "url" in server:
            url = validate_url(server["url"])
            target = f"{url.scheme}://{url.netloc}"
        else:
            target = server["command"]
        result.append(dict(name=name, type=server["type"], target=target, tools=server["tools"],
                           enabled=item["enabled"]))
    return result


def handle(path, request):
    state = load(path)
    action = request["action"]
    kind = request.get("kind")
    reply = {"message": ""}
    if action != "list":
        if kind not in ("skill", "mcp"):
            raise SetupError("请选择 MCP 或技能。")
        is_mcp = kind == "mcp"
        group = state["mcp" if is_mcp else "skills"]
        incoming = request.get("json" if is_mcp else "path")
        rows = (mcp_rows(incoming) if is_mcp else skill_rows(incoming)) if incoming else {}
        name = request.get("name") or (next(iter(rows)) if len(rows) == 1 else None)
        if action == "preview" and rows:
            reply["preview"] = public(rows)
            reply["message"] = "仅预览，未连接或执行。"
        elif action in ("test", "save", "toggle", "delete"):
            item = (rows if rows and action in ("save", "test") else group).get(name)
            if not item:
                raise SetupError("请选择一项已预览或保存的配置。")
            if action == "test":
                if not is_mcp:
                    raise SetupError("技能不执行连接测试。")
                from miao.extensions import discover_tools
                with TemporaryDirectory() as tmp:
                    reply["tools"] = asyncio.run(discover_tools(name, item["server"], Path(tmp)))
                reply["message"] = "已连接，仅发现工具，未调用任何工具。"
            else:
                if action == "delete":
                    del group[name]
                else:
                    enabled = request.get("enabled", False)
                    if type(enabled) is not bool:
                        raise SetupError("请明确选择启用状态。")
                    if is_mcp:
                        server = item["server"]
                        server["tools"] = validate_tools(name, request.get("tools", server["tools"]))
                        if enabled and not server["tools"]:
                            raise SetupError("请先选择允许使用的工具。")
                        if server.get("url") == anysearch.URL and server["tools"] not in ([], ["search"]):
                            raise SetupError("AnySearch 只允许 search 工具。")
                    item["enabled"] = enabled
                    group[name] = item
                store(path, state)
                reply["message"] = "已更新，重启后生效。"
        else:
            raise SetupError("请选择预览内容或有效操作。")
    return dict(ok=True, mcp=public(state["mcp"]), skills=public(state["skills"]), **reply)


def runtime_env(mcp):
    config = json.loads(mcp.read_text(encoding="utf-8-sig"))
    keys = {k for s in runtime_servers(config).values() for k in refs(s)}
    if not keys:
        return {}
    return {"MIAO_EXT_REFS": json.dumps({k: os.environ[k] for k in keys if k in os.environ})}


@contextmanager
def configured(args, work, profile_file):
    """Explicit CLI paths take precedence. Publish only the enabled subset for this session."""
    original = args.mcp, args.skills
    if not profile_file.exists() or all(original):
        yield
        return
    state = load(profile_file)
    root = work.resolve()
    with TemporaryDirectory(prefix="miao-ext-") as tmp:
        try:
            enabled = {k: v["server"] for k, v in state["mcp"].items() if v["enabled"]}
            if not args.mcp and enabled:
                data = base64.b64encode(pack(enabled)).decode()
                args.mcp = Path(tmp) / "mcp.json"
                args.mcp.write_text(json.dumps({"servers": {}, "managed_mcp": data}), encoding="utf8")
            if not args.skills:
                selected = []
                for row in state["skills"].values():
                    if not row["enabled"]:
                        continue
                    folder = Path(row["path"])
                    if (folder.resolve() != folder or root.is_relative_to(folder) or folder.is_relative_to(root)
                            or not (folder / "SKILL.md").is_file()):
                        print("已忽略不可用或位于工作区内的技能目录。", file=sys.stderr)
                        continue
                    selected.append(str(folder))
                if selected:
                    args.skills = Path(tmp) / "skills.json"
                    args.skills.write_text(json.dumps({"skill_paths": selected}), encoding="utf8")
            yield
        finally:
            args.mcp, args.skills = original


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", required=True, type=Path)
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    try:
        request = json.loads(sys.stdin.buffer.read())
        reply = handle(args.file, request)
    except SetupError as exc:
        reply = {"ok": False, "message": str(exc)}
    except Exception:
        reply = {"ok": False, "message": "扩展配置或连接失败，请检查输入、服务地址、命令和本机权限。"}
    sys.stdout.buffer.write(json.dumps(reply, ensure_ascii=False).encode() + b"\n")


if __name__ == "__main__":
    main()
