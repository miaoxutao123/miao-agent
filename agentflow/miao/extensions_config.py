"""Owner-selected MCP connections, kept separate from the legacy --mcp format."""
import base64
from ipaddress import ip_address
import json
import os
import re
from urllib.parse import urlsplit

from . import anysearch
from .secret_store import protected


class SetupError(ValueError):
    """Only these messages may be shown by the local editor."""


REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")


def pack(value):
    raw = json.dumps(value, ensure_ascii=False).encode()
    return protected(raw, save=True) if os.name == "nt" else raw


def unpack(data):
    return json.loads(protected(data, save=False) if os.name == "nt" else data)


def runtime_servers(config):
    data = config.get("managed_mcp")
    return unpack(base64.b64decode(data)) if data else {}


def refs(server):
    return {key for field in ("headers", "env") for value in server.get(field, {}).values()
            for key in REF.findall(value)}


def validate_tools(name, tools):
    if (not isinstance(tools, list) or not all(isinstance(t, str) and t and NAME.fullmatch(f"mcp__{name}__{t}")
                                              for t in tools) or len(set(tools)) != len(tools)):
        raise SetupError("工具名或长度无效，请从测试返回的工具列表中选择。")
    return tools


def validate_url(url):
    if not isinstance(url, str) or not url.isascii() or re.search(r"[\s\\?#@]", url):
        raise SetupError("请输入不含账号、查询和片段的完整 MCP 地址。")
    target = urlsplit(url)
    if not target.hostname or target.port == 0:
        raise SetupError("MCP 地址或端口无效。")
    try:
        local = ip_address(target.hostname).is_loopback
    except ValueError:
        local = target.hostname == "localhost"
    if target.scheme != "https" and not (local and target.scheme == "http"):
        raise SetupError("远程 MCP 只允许 HTTPS，本机回环地址可用 HTTP。")
    if target.hostname == "api.anysearch.com" and url != anysearch.URL:
        raise SetupError("请使用标准 AnySearch MCP 地址。")
    return target


def server_spec(name, data):
    if not NAME.fullmatch(name) or not isinstance(data, dict):
        raise SetupError("MCP 名称只允许字母、数字、下划线和短横线。")
    remote = "url" in data
    field = "headers" if remote else "env"
    fields = data.get(field, {})
    if not isinstance(fields, dict):
        raise SetupError("headers 和 env 应为字符串映射。")
    if remote:
        if data.get("type", "http") not in ("http", "streamable-http", "streamable_http") or "command" in data:
            raise SetupError("请选择 Streamable HTTP 或 stdio，请勿混用。")
        validate_url(data["url"])
        server = {"url": data["url"], "type": "http", field: fields}
    else:
        cmd, args = data.get("command"), data.get("args", [])
        if (data.get("type", "stdio") != "stdio" or not isinstance(cmd, str) or not cmd.strip()
                or not isinstance(args, list) or not all(isinstance(a, str) for a in args)):
            raise SetupError("stdio 需要可执行文件 command 和字符串数组 args。")
        if any(re.search(r"(?i)^\s*--?(?:api[-_]?key|token|secret|password|authorization)\b|sk-[\w-]{12}|\$\{", a)
               for a in [cmd, *args]):
            raise SetupError("请勿在命令或参数中放置凭据，请使用 env。")
        server = {"command": cmd.strip(), "args": args, "type": "stdio", field: fields}
    for key, value in fields.items():
        if (not re.fullmatch(r"[A-Za-z0-9_-]+", key) or not isinstance(value, str)
                or any(c in value for c in "\0\r\n") or "${" in REF.sub("", value)):
            raise SetupError("检查 headers 和 env 的名称、单行值及变量引用格式。")
        if remote and key.lower() in {"host", "content-length", "transfer-encoding", "proxy-authorization"}:
            raise SetupError("不支持覆盖连接控制头。")
        if (os.name != "nt" and not re.fullmatch(r"(?:Bearer |Basic )?\$\{[A-Za-z_][A-Za-z0-9_]*\}", value)
                and (key, value) != (anysearch.CLIENT_HEADER, "mcp/1.0.0")):
            raise SetupError("当前平台请使用环境变量引用，例如 ${MY_MCP_KEY} 或 Bearer ${MY_MCP_KEY}。")
    for key in refs(server):
        reserved = key.upper()
        if (reserved.startswith(("MIAO_", "OPENAI_", "ANTHROPIC_"))
                or (reserved == "ANYSEARCH_API_KEY" and server.get("url") != anysearch.URL)):
            raise SetupError("请为此服务设置独立的 MCP 环境变量，不能引用应用凭据。")
    if server.get("url") == anysearch.URL:
        if set(fields) - {"Authorization", anysearch.CLIENT_HEADER} or fields.get(anysearch.CLIENT_HEADER, "mcp/1.0.0") != "mcp/1.0.0":
            raise SetupError("请使用标准 AnySearch 请求头。")
        if "Authorization" in fields and not fields["Authorization"].startswith("Bearer "):
            raise SetupError("AnySearch 的 Authorization 需要 Bearer 前缀。")
    return server


def resolve(server, source):
    """Only the selected connection receives its referenced values."""
    hidden = set()

    def expand(match):
        key = match[1]
        value = source.get(key)
        if not value:
            raise SetupError(f"未设置环境变量 {key}，请先为当前用户设置并重启应用。")
        hidden.add(value)
        return value

    fields = {}
    remote = "url" in server
    for name, value in server.get("headers" if remote else "env", {}).items():
        text = REF.sub(expand, value)
        fields[name] = text
        if text and (remote or len(text) >= 8 or re.search("KEY|TOKEN|AUTH|SECRET|PASS", name, re.I)):
            hidden.add(text)
            if text.startswith(("Bearer ", "Basic ")):
                hidden.add(text.split(" ", 1)[1])
    hidden.discard("")
    return fields, hidden
