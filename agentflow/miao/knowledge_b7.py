"""Document chunking and source references for the owner-only vector index."""
from hashlib import sha256
import re

from .clients import encode
from .vector_input import check_id, sanitize

MAX_DOCUMENT = 256 * 1024
MAX_CHUNKS = 1024
CHARS = 384
BOUNDARIES = (re.compile(r"\n+"), re.compile(r"[。！？；.!?;]"), re.compile(r"\s+"))


def source_id(value):
    if not isinstance(value, str):
        raise ValueError("invalid source id")
    prefix, _, key = value.partition(":")
    if prefix not in {"doc", "asset", "lib", "item"}:
        raise ValueError("unknown source type")
    check_id(key)
    return value


def _cuts(page):
    start = 0
    while start < len(page):
        end = min(len(page), start + CHARS)
        if end < len(page):
            for pattern in BOUNDARIES:
                cuts = list(pattern.finditer(page, start + CHARS // 2, end))
                if cuts:
                    end = cuts[-1].end()
                    break
        raw = page[start:end]
        body = raw.strip()
        if body:
            pos = start + len(raw) - len(raw.lstrip())
            yield pos, pos + len(body), body
        start = end


def document_items(data):
    key = check_id(data.get("id"))
    title = data.get("title", key)
    if not isinstance(title, str) or not 1 <= len(title) <= 200 or ("text" in data) == ("pages" in data):
        raise ValueError("specify document title and text or pages")
    pages = data["pages"] if "pages" in data else [data["text"]]
    if (not isinstance(pages, list) or not 1 <= len(pages) <= MAX_CHUNKS or
            any(not isinstance(t, str) or "\0" in t for t in pages) or
            sum(map(len, pages)) > MAX_DOCUMENT):
        raise ValueError("invalid document")
    (title, *pages), metadata = sanitize([title, *pages], data.get("metadata", {}))
    sid = "doc:" + key
    prefix = "kb7:" + sha256(sid.encode()).hexdigest() + ":"
    items = []
    for page, content in enumerate(pages, start=1):
        for start, end, text in _cuts(content):
            index = len(items) + 1
            if index > MAX_CHUNKS:
                raise ValueError("too many document chunks")
            source = dict(kind="document", source_id=sid, title=title or key,
                          page=page, index=index, start=start, end=end)
            items.append(dict(id=prefix + f"{index:04}", source=source, metadata=metadata,
                              modalities=["text"], text=text, payload=text, size=0,
                              digest=sha256(encode(text).encode()).hexdigest()))
    if not items:
        raise ValueError("empty document")
    return items
