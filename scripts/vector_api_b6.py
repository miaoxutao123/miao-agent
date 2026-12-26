"""向当前项目的本机 AgentFlow 提交一条向量库请求。只读取明确指定的文件。"""
import argparse
from base64 import b64encode
import json
import os
from pathlib import Path
import re
import stat
import sys

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agentflow"))
from miao.clients import CLOUD_EMBED_HOSTS
from miao.knowledge_b7 import MAX_DOCUMENT, document_items, source_id
from miao.vector_input import KINDS, MAX_MEDIA, _inline, _text_and_metadata, check_id


TEXT = {".txt", ".md", ".rst", ".json", ".jsonl", ".csv"}
MEDIA = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
         ".wav": "audio/wav", ".mp3": "audio/mp3", ".mp4": "video/mp4", ".webm": "video/webm"}


class InputError(Exception):
    """Safe public message without user-supplied paths, arguments or token values."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise InputError("参数有误。请使用 --help 查看用法。")


def parse(argv):
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--port", type=int, default=os.getenv("MIAO_PORT", "8722"),
                        help="本机 AgentFlow 端口，默认为环境变量 MIAO_PORT 或 8722")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("stats", help="统计来源、向量及空间")
    add = sub.add_parser("add", help="按 ID 写入或替换一项", allow_abbrev=False)
    add.add_argument("id")
    doc = sub.add_parser("document", help="按页拆分并更新一份长文", allow_abbrev=False)
    doc.add_argument("id")
    doc.add_argument("--title", help="标题，仅在本地保存")
    doc.add_argument("--file", required=True, help="本机 UTF-8 文本，支持换页符")
    assets = sub.add_parser("assets", help="批量索引媒体工作台中的素材", allow_abbrev=False)
    assets.add_argument("asset_ids", nargs="+", help="选定的媒体 ID，每次 1 至 8 个")
    plugin = sub.add_parser("plugin", help="将标准输入中已核验的候选写入本机索引", allow_abbrev=False)
    plugin.add_argument("--sha256", required=True, help="宿主独立核对过的摘要")
    plugin.add_argument("--pick", action="append", required=True, help="选择候选 ID，可重复")
    plugin.add_argument("--allow-asset", action="append", default=[], help="允许索引的媒体资产 ID，可重复")
    sources = sub.add_parser("sources", help="按来源查看索引")
    read = sub.add_parser("read", help="查看来源片段")
    forget = sub.add_parser("delete-source", help="移除来源索引，保留原文件和会话", allow_abbrev=False)
    for cmd in (read, forget):
        cmd.add_argument("source_id", help="sources 返回的 source_id")
    for cmd in (read, sources):
        cmd.add_argument("--offset", type=int, default=0)
        cmd.add_argument("--limit", type=int, default=10 if cmd is read else 100)
    search = sub.add_parser("search", help="查询近似内容", allow_abbrev=False)
    search.add_argument("--modality", choices=KINDS, action="append", default=[], help="结果模态，可重复，任一匹配")
    search.add_argument("--limit", type=int, default=10, help="返回条数，1 至 50")
    search.add_argument("--source-id", help="只检索指定来源")
    for cmd in (add, doc, assets, search):
        cmd.add_argument("--meta", action="append", default=[], metavar="KEY=VALUE",
                         help="文字元数据，可重复。检索时要求所有字段匹配")
    search.add_argument("--vector-only", action="store_true", help="关闭关键词加权")
    search.add_argument("--rerank", action="store_true", help="用本机重排模型调整含文字的候选")
    search.add_argument("--rerank-model", help="指定重排模型别名并启用重排")
    delete = sub.add_parser("delete", help="删除指定 ID 的索引，默认覆盖其所有模型和版本", allow_abbrev=False)
    delete.add_argument("ids", nargs="+")
    library = sub.add_parser("library", help="索引已经导入的会话片段", allow_abbrev=False)
    library.add_argument("doc", help="文档 ID")
    library.add_argument("branch", help="分支 ID")
    library.add_argument("indices", type=int, nargs="+", help="片段编号，从 1 开始，最多 8 项")
    for cmd in (add, search, library, doc, assets):
        cmd.add_argument("--allow-cloud", action="store_true",
                         help="仅在指定 embed-google 或 embed-gemini 时，授权向选定服务提交本次内容")
    for cmd in (add, search):
        cmd.add_argument("--text", help="短文本或附加说明")
        cmd.add_argument("--file", action="append", default=[], metavar="PATH",
                         help="UTF-8 文本、PNG/JPEG/WebP、WAV/MP3 或 MP4/WebM，每种模态至多一个")
        cmd.add_argument("--asset-id", help="已有媒体工作台资产 ID")
    for cmd in (add, search, delete, library, doc, assets, read, sources, forget):
        cmd.add_argument("--model", help="嵌入模型别名")
        cmd.add_argument("--version", help="模型版本")
        cmd.add_argument("--space", help="嵌入空间")
        cmd.add_argument("--dimensions", type=int, help="向量维度")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        raise InputError("端口应在 1 到 65535 之间。")
    return args


def _read_local(name, limit):
    # Reject UNC/device names and URLs before any filesystem probe. Do not resolve
    # symlinks, expand globs or follow Windows junctions into other locations.
    if name.startswith(("\\\\", "//")) or "://" in name or any(c in name for c in "*?"):
        raise InputError("只支持明确指定的本机普通文件。")
    path = Path(name).absolute()
    if os.name == "nt":
        import ctypes
        if (path.drive.startswith("\\\\") or ":" in str(path)[len(path.drive):]
                or ctypes.windll.kernel32.GetDriveTypeW(path.anchor) == 4):
            raise InputError("请使用本机磁盘上的文件。")
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise InputError("请直接选择真实文件，路径不得包含链接或重解析点。")
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
        raise InputError("请选择非空普通文件，并检查文件大小限制。")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) != info.st_size:
        raise InputError("读取期间文件大小发生变化。")
    return data


def _content(args):
    item = {}
    fields = []
    if args.text:
        fields.append(args.text)
    if args.asset_id:
        if not re.fullmatch(r"media_[0-9a-f]{64}", args.asset_id):
            raise InputError("媒体资产 ID 格式有误。")
        item["asset_id"] = args.asset_id
    remaining = MAX_MEDIA
    seen = set()
    for name in args.file:
        ext = Path(name).suffix.lower()
        mime = MEDIA.get(ext)
        if not mime and ext not in TEXT:
            raise InputError("文件扩展名不支持。文本请用 txt、md、rst、csv、json 或 jsonl。")
        kind = mime.split("/")[0] if mime else "text"
        if kind in seen:
            raise InputError("每种模态只能选一个文件。多个独立条目请分别使用 add。")
        seen.add(kind)
        raw = _read_local(name, remaining if mime else 8192 * 4 + 3)
        if mime:
            remaining -= len(raw)
            value = "data:" + mime + ";base64," + b64encode(raw).decode("ascii")
            try:
                _inline(value, kind)
            except ValueError as exc:
                raise InputError("文件内容与媒体格式不匹配。") from exc
            item[kind + "_url"] = value
        else:
            try:
                fields.append(raw.decode("utf-8-sig"))
            except UnicodeDecodeError as exc:
                raise InputError("文本文件应为 UTF-8 编码。") from exc
    metadata = _meta(args) if args.command == "add" else {}
    text = "\n".join(fields)
    if "\0" in text or len(text) > 8192:
        raise InputError("文本合计最多 8192 字符，不能包含空字节。")
    text, metadata = _text_and_metadata(text, metadata)
    if text:
        item["text"] = text
    if not item:
        raise InputError("请指定 --text、--file 或 --asset-id。")
    if metadata:
        item["metadata"] = metadata
    return item


def _meta(args):
    metadata = {}
    for pair in args.meta:
        key, sep, value = pair.partition("=")
        if not sep or not key or key in metadata:
            raise InputError("元数据须为不重复的 KEY=VALUE。")
        metadata[key] = value
    return metadata


def payload(args):
    if args.command == "stats":
        return {"action": "stats"}
    if args.command == "plugin":
        from miao import plugin_sdk
        raw = sys.stdin.buffer.read(65537)
        if len(raw) > 65536:
            raise InputError("插件候选 JSON 超过 64 KiB。")
        proposal = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=plugin_sdk._unique)
        values = dict(proposal=proposal, sha256=args.sha256, ids=args.pick, assets=args.allow_asset)
        plugin_sdk.select_knowledge(**values)
        return dict(action="index_plugin", **values)
    opts = {k: v for k in ("model", "version", "space", "dimensions") if (v := getattr(args, k)) is not None}
    if args.command in ("sources", "read"):
        if not 1 <= args.limit <= 100 or args.offset < 0:
            raise InputError("每页 1 至 100 项，偏移量从 0 开始。")
        if args.command == "read":
            opts["source_id"] = source_id(args.source_id)
        return dict(action="sources" if args.command == "sources" else "read_source",
                    limit=args.limit, offset=args.offset, **opts)
    if args.command == "delete-source":
        return dict(action="delete_source", source_id=source_id(args.source_id), **opts)
    if args.command == "delete":
        if len(args.ids) > 128:
            raise InputError("最多指定 128 个 ID。")
        return dict(action="delete", ids=[check_id(k) for k in args.ids], **opts)
    if (args.allow_cloud != (args.model in CLOUD_EMBED_HOSTS)
            or args.model in {"model:"+m for m in CLOUD_EMBED_HOSTS}):
        raise InputError("请选择 embed-google 或 embed-gemini 并指定 --allow-cloud。")
    if args.allow_cloud:
        opts["allow_cloud"] = True
    if args.command == "document":
        if Path(args.file).suffix.lower() not in TEXT:
            raise InputError("长文请用 txt、md、rst、csv、json 或 jsonl 文件。")
        text = _read_local(args.file, MAX_DOCUMENT * 4 + 3).decode("utf-8-sig")
        item = dict(action="index_document", id=args.id, title=args.title or args.id,
                    pages=text.split("\f"), metadata=_meta(args), **opts)
        document_items(item)  # Check before posting the document to the local daemon.
        return item
    if args.command == "assets":
        ids = args.asset_ids
        if not 1 <= len(ids) <= 8 or len(set(ids)) != len(ids) or any(
                not re.fullmatch(r"media_[0-9a-f]{64}", key) for key in ids):
            raise InputError("请指定 1 至 8 个不同的媒体资产 ID。")
        _, metadata = _text_and_metadata("", _meta(args))
        return dict(action="index_assets", asset_ids=ids, metadata=metadata, **opts)
    if args.command == "library":
        if not 1 <= len(args.indices) <= 8 or min(args.indices) < 1:
            raise InputError("请选择 1 至 8 个片段，编号从 1 开始。")
        picks = [dict(id=args.doc, branch=args.branch, index=i) for i in args.indices]
        return dict(action="index_library", picks=picks, **opts)
    if args.command == "add":
        return dict(action="upsert", items=[dict(id=check_id(args.id), **_content(args))], **opts)
    if not 1 <= args.limit <= 50:
        raise InputError("返回条数应在 1 到 50 之间。")
    if args.source_id:
        opts["source_id"] = source_id(args.source_id)
    if args.meta:
        _, opts["metadata"] = _text_and_metadata("", _meta(args))
    if args.rerank_model:
        opts["rerank_model"] = args.rerank_model
    return dict(action="search", query=_content(args), limit=args.limit, modalities=args.modality,
                hybrid=not args.vector_only, rerank=bool(args.rerank or args.rerank_model), **opts)


def run(argv):
    args = parse(argv)
    token = os.environ.get("MIAO_DAEMON_TOKEN", "")
    if not re.fullmatch(r"[!-~]{24,}", token):
        raise InputError("请设置与当前 AgentFlow 一致的 MIAO_DAEMON_TOKEN。")
    body = payload(args)
    if token in json.dumps(body, ensure_ascii=False):
        raise InputError("请求内容包含服务令牌，已取消提交。")
    with httpx.Client(trust_env=False, follow_redirects=False, timeout=httpx.Timeout(300, connect=5)) as client:
        response = client.post(f"http://127.0.0.1:{args.port}/v1/vectors",
                               headers={"Authorization": "Bearer " + token}, json=body)
    if response.status_code != 200:
        code = {400: "invalid_input_or_model", 401: "unauthorized", 413: "input_too_large",
                502: "retrieval_unavailable" if body.get("allow_cloud") else "local_retrieval_unavailable"}.get(response.status_code, "owner_api_error")
        return 1, dict(error=code, status=response.status_code)
    try:
        data = response.json()
        if not isinstance(data, dict) or token in json.dumps(data, ensure_ascii=False, allow_nan=False):
            raise ValueError()
    except ValueError:
        return 1, {"error":"invalid_owner_reply"}
    return 0, data


def main(argv=None):
    try:
        status, result = run(argv)
    except InputError as exc:
        status, result = 2, dict(error="invalid_input", message=str(exc))
    except (OSError, ValueError):
        status, result = 2, dict(error="invalid_input", message="请检查本机文件、条目 ID 或元数据。")
    except httpx.HTTPError:
        status, result = 1, dict(error="owner_transport_error", message="请求未获确认。请核查本机服务和索引状态。")
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return status


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
