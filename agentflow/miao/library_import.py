"""Parse owner-selected bytes in memory. No archive paths or original objects reach storage."""
import base64
from hashlib import sha256
from io import BytesIO
import json
import re
import stat
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED, ZIP_STORED
import zlib

from .clients import encode
from .library_bridge import MAX_TEXT, clean, is_control, scoped_scrub
from .variables import scrub


MIB = 1024 * 1024
MAX_INPUT = 32 * MIB
MAX_JSON = 64 * MIB
MAX_STORED = 96 * MIB
TEXT_TYPES = (".txt", ".md", ".csv", ".log", ".json")
PREVIEW_BYTES, PREVIEW_CHARS = 65536, 2048
MAX_REFERENCES = 250000
MAX_ATTACHMENTS = 128


def digest(*values):
    return sha256(encode(values).encode()).hexdigest()[:16]


def _safe_member(name):
    return (isinstance(name, str) and 0 < len(name) <= 1024 and name.isprintable()
            and "\\" not in name and ":" not in name and all(p not in ("", ".", "..") for p in name.split("/")))


def _array(raw):
    data = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(data, list) or len(data) > 32768:
        raise ValueError("expected a bounded array")
    return data


def _datasets(filename, data):
    if (not _safe_member(filename) or "/" in filename or not filename.lower().endswith((".zip", ".json"))
            or not isinstance(data, str) or not 1 <= len(data) <= (MAX_INPUT + 2) // 3 * 4):
        raise ValueError("expected a selected export")
    raw = base64.b64decode(data, validate=True)
    if not 1 <= len(raw) <= MAX_INPUT:
        raise ValueError("export size")
    if filename.lower().endswith(".json"):
        yield _array(raw), None
        return
    with ZipFile(BytesIO(raw)) as archive:
        manifests, files = [], {}
        if len(archive.infolist()) > 8192:
            raise ValueError("too many archive members")
        for member in archive.infolist():
            if member.is_dir():
                continue
            name = member.orig_filename
            if (not _safe_member(name) or name in files or member.flag_bits & 1
                    or stat.S_ISLNK(member.external_attr >> 16)):
                raise ValueError("unsafe archive member")
            files[name] = member
            if re.fullmatch(r"conversations(?:-\d+)?\.json", name.split("/")[-1], re.I):
                manifests.append(member)
        if not manifests or sum(m.file_size for m in manifests) > MAX_JSON:
            raise ValueError("missing or oversized conversations")
        remaining = 4 * MIB
        previews = {}

        def read(member):
            if member.compress_type not in (ZIP_STORED, ZIP_DEFLATED):
                raise ValueError("unsupported ZIP compression")
            return archive.read(member)

        for manifest in manifests:
            prefix = manifest.filename.rpartition("/")[0]
            prefix = prefix + "/" if prefix else ""

            def lookup(name):
                nonlocal remaining
                if not _safe_member(name):
                    return None, None
                key = prefix + name
                member = files.get(key)
                if not member or member in manifests:
                    return None, None
                if (not key.lower().endswith(TEXT_TYPES) or member.file_size > PREVIEW_BYTES
                        or member.file_size > remaining and key not in previews):
                    return member.file_size, None
                if key not in previews:
                    remaining -= member.file_size
                    try:
                        previews[key] = read(member).decode("utf-8-sig")
                    except UnicodeDecodeError:
                        previews[key] = None
                return member.file_size, previews[key]

            yield _array(read(manifest)), lookup


def _attachment(part, lookup):
    if not isinstance(part, dict):
        return
    name = part.get("file_name") or part.get("filename") or part.get("name")
    if not isinstance(name, str) or not name:
        return
    path = part.get("path", name)
    size, text = lookup(path) if lookup else (None, None)
    file_id = part.get("id")
    if (lookup and size is None and path == name and _safe_member(name)
            and isinstance(file_id, str) and re.fullmatch("file-[a-zA-Z0-9_-]{1,128}", file_id)):
        size, text = lookup(file_id + "-" + name)
    if size is None:
        size = part.get("file_size", part.get("size"))
        size = size if type(size) is int and 0 <= size <= 2**53 - 1 else None
    if name.lower().endswith(TEXT_TYPES) and _safe_member(name) and _safe_member(path):
        inline = part.get("extracted_content")
        if text is None and isinstance(inline, str) and len(inline.encode()) <= PREVIEW_BYTES:
            text = inline
    else:
        text = None
    if text and "\0" in text:
        text = None
    # Only display the base name. No path, handle or external link survives import.
    return name.replace("\\", "/").split("/")[-1], size, text or ""


def _message(msg, source, lookup):
    if (not isinstance(msg, dict) or msg.get("recipient") not in (None, "all")
            or msg.get("channel") not in (None, "final") or msg.get("tool_calls") or msg.get("function_call")):
        return None
    meta = msg.get("metadata") or {}
    if not isinstance(meta, dict) or meta.get("is_visually_hidden_from_conversation"):
        return None
    content = msg.get("content")
    if source == "claude":
        role = msg.get("sender")
        role = "user" if role == "human" else role
        if isinstance(content, list) and content:
            parts = [p.get("text") for p in content if isinstance(p, dict) and p.get("type") == "text"]
        else:
            parts = [msg.get("text")]
    else:
        author = msg.get("author")
        role = author.get("role") if isinstance(author, dict) else None
        if not isinstance(content, dict) or content.get("content_type") not in (None, "text", "multimodal_text"):
            return None
        parts = content.get("parts", [])
    if role not in ("user", "assistant") or not isinstance(parts, list):
        return None
    text = "\n".join(p for p in parts if isinstance(p, str))
    files = []
    for collection in (meta.get("attachments"), msg.get("attachments"), msg.get("files")):
        if isinstance(collection, list):
            files.extend(f for part in collection if (f := _attachment(part, lookup)))
    if source == "chatgpt" and not files:
        # Unnamed multimodal objects have no safe, portable file path. Show their
        # presence and byte count only, without storing a URL or an asset pointer.
        labels = {"image_asset_pointer": "图片", "audio_asset_pointer": "音频", "video_asset_pointer": "视频"}
        for part in parts:
            if isinstance(part, dict) and (label := labels.get(part.get("content_type"))):
                size = part.get("size_bytes")
                files.append((label, size if type(size) is int and 0 <= size <= 2**53 - 1 else None, ""))
    if len(files) > MAX_ATTACHMENTS or len(text) > 2 * MIB:
        raise ValueError("message too large")
    return role, text, files


def _graph(item, source):
    """Use parent links only. A leaf is an alternate branch, not an owner instruction."""
    graph = {}
    if source == "chatgpt":
        mapping, current = item.get("mapping"), item.get("current_node")
        if not isinstance(mapping, dict):
            raise ValueError("missing mapping")
        for key, node in mapping.items():
            if not isinstance(node, dict) or "parent" not in node:
                raise ValueError("invalid node")
            graph[key] = node["parent"], node.get("message")
    else:
        rows, current = item.get("chat_messages"), None
        if not isinstance(rows, list):
            raise ValueError("missing chat_messages")
        for i, msg in enumerate(rows):
            if not isinstance(msg, dict):
                raise ValueError("invalid message")
            key = msg.get("uuid") or f"#{i}"
            parent = msg.get("parent_message_uuid", current)
            if parent == "00000000-0000-0000-0000-000000000000":
                parent = None
            if not isinstance(key, str) or key in graph:
                raise ValueError("duplicate node")
            graph[key] = parent, msg
            current = key
        current = item.get("current_leaf_message_uuid") or current
    if not graph:
        return {}, []
    if len(graph) > 50000 or not isinstance(current, str) or current not in graph:
        raise ValueError("invalid current branch")
    seen, parents = set(), set()
    for key, (parent, _) in graph.items():
        if not key or parent is not None and (not isinstance(parent, str) or parent not in graph):
            raise ValueError("broken branch")
        parents.add(parent)
        path = set()
        node = key
        while node is not None and node not in seen:
            if node in path or not isinstance(node, str) or node not in graph:
                raise ValueError("cycle or broken branch")
            path.add(node)
            node = graph[node][0]
        seen.update(path)
    return graph, [current] + [key for key in graph if key not in parents and key != current]


def _normalize(message, redact):
    if message is None:
        return [], []
    role, raw, files = message
    text = clean(raw, redact)
    quotes, attachments = [], []
    if text and not is_control(text):
        for start in range(0, len(text), MAX_TEXT):
            if piece := text[start:start + MAX_TEXT].strip():
                quotes.append({"role": role, "text": piece})
    for name, size, value in files:
        name = clean(name, redact)
        if not name or is_control(name):
            continue
        preview = clean(value, redact)
        if is_control(preview):
            preview = ""
        attachments.append(dict(name=name[:180], size=size, preview=bool(preview),
                                text=preview[:PREVIEW_CHARS], truncated=len(preview) > PREVIEW_CHARS))
    return quotes, attachments


def _document(item, lookup, remaining):
    if not isinstance(item, dict):
        raise ValueError("invalid conversation")
    if "uuid" in item:
        source, uid, title = "claude", item["uuid"], item.get("name")
    else:
        source, uid, title = "chatgpt", item.get("id") or item.get("conversation_id"), item.get("title")
    if not isinstance(uid, str) or not uid or len(uid) > 1024:
        raise ValueError("missing identity")
    title = title if isinstance(title, str) else ""
    graph, tips = _graph(item, source)
    messages = {k: _message(msg, source, lookup) for k, (_, msg) in graph.items()}
    fields = [title]
    for msg in messages.values():
        if msg:
            fields.append(msg[1])
            for name, _, text in msg[2]:
                fields.extend([name, text])
    if sum(map(len, fields)) > MAX_JSON:
        raise ValueError("oversized conversation")
    redact = scoped_scrub(fields, scrub)
    title = clean(title, redact)
    title = "无标题" if not title or is_control(title) else " ".join(title.split())[:240]
    doc = dict(id=digest(source, uid), title=title, source=source, branches=[])
    nodes = {k: _normalize(msg, redact) for k, msg in messages.items()}
    branches, references = set(), 0
    for key in tips:
        path = []
        while key is not None:
            references += 1
            if references > MAX_REFERENCES:
                raise ValueError("too many branch references")
            path.append(nodes[key])
            key = graph[key][0]
        quotes = [q for group, _ in reversed(path) for q in group]
        files = [f for _, group in reversed(path) for f in group]
        if not quotes and not files:
            continue
        if len(files) > MAX_ATTACHMENTS or len(doc["branches"]) >= 512:
            raise ValueError("too many attachments or branches")
        payload = encode({"quotes": quotes, "files": files})
        remaining -= len(payload.encode())
        if remaining < 0:
            raise ValueError("expanded export too large")
        branch = digest(doc["id"], payload)
        if branch not in branches:
            branches.add(branch)
            doc["branches"].append(dict(id=branch, quotes=quotes, files=files))
    return doc, remaining


def parse_export(filename, data):
    """Validate the whole selection before the owner database is opened."""
    docs, skipped, remaining = {}, 0, MAX_STORED
    try:
        for items, lookup in _datasets(filename, data):
            for item in items:
                doc, remaining = _document(item, lookup, remaining)
                if not doc["branches"]:
                    skipped += 1
                    continue
                if doc["id"] in docs:
                    raise ValueError("duplicate conversation id")
                docs[doc["id"]] = doc
    except (BadZipFile, UnicodeError, TypeError, KeyError, ValueError, RuntimeError, EOFError, OSError,
            OverflowError, zlib.error) as exc:
        raise ValueError("invalid or oversized export") from exc
    return list(docs.values()), skipped
