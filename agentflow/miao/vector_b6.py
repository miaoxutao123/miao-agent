"""Owner-only, project-scoped vector service. All inference goes through the local gateway."""
import asyncio
from contextlib import nullcontext
from uuid import uuid4

from .clients import CLOUD_EMBED_HOSTS, GatewayFailure
from .knowledge_b7 import document_items, source_id
from .orchestration import alias
from .vector_input import check_id, KINDS, MAX_MEDIA, MAX_PARTS, prepare, _text_and_metadata
from .vector_store import unit_vector, VectorStore


OPTIONS = {"model", "version", "space", "dimensions"}
DOCUMENT = {"id", "title", "text", "pages", "metadata"}
SEARCH = {"query", "limit", "hybrid", "modalities", "rerank", "rerank_model", "source_id", "metadata"}
ACTIONS = {
    "stats": set(), "sources": {"limit", "offset"}, "read_source": {"source_id", "limit", "offset"},
    "delete_source": {"source_id"}, "delete": {"ids"},
    "upsert": {"items", "allow_cloud"}, "index_library": {"picks", "allow_cloud"},
    "index_plugin": {"proposal", "sha256", "ids", "assets"},
    "index_document": DOCUMENT | {"allow_cloud"}, "index_assets": {"asset_ids", "metadata", "allow_cloud"},
    "search": SEARCH | {"allow_cloud"},
}


def _validate(data):
    if not isinstance(data, dict) or not isinstance(data.get("action"), str):
        raise ValueError("expected vector request")
    action = data["action"]
    if (action not in ACTIONS or data.keys() - {"action"} - ACTIONS[action] - OPTIONS
            or action == "stats" and data.keys() != {"action"}
            or action == "index_plugin" and data.keys() & OPTIONS):
        raise ValueError("unexpected vector request")
    if "dimensions" in data and (type(data["dimensions"]) is not int or not 1 <= data["dimensions"] <= 16384):
        raise ValueError("invalid dimensions")
    for key in ("version", "space"):
        if key in data:
            check_id(data[key])
    opts = {key: data[key] for key in OPTIONS if key in data}
    if "model" in opts:
        opts["model"] = check_id(alias(opts["model"]))
    if "allow_cloud" in ACTIONS[action]:
        allow = data.get("allow_cloud", False)
        if (type(allow) is not bool or allow != (opts.get("model") in CLOUD_EMBED_HOSTS)
                or allow and data.get("model") != opts.get("model")):
            raise ValueError("explicit cloud model and permission required")
    return action, opts


def _model(catalog, name, operation, *, allow_cloud=False):
    spec = catalog.get(name) if isinstance(catalog, dict) else None
    if (not isinstance(spec, dict) or spec.get("operation") != operation
            or spec.get("via_proxy")
            or not isinstance(spec.get("input_modalities"), list)):
        raise ValueError("unsupported model")
    if allow_cloud:
        if (name not in CLOUD_EMBED_HOSTS or operation != "embedding" or spec.get("local_endpoint") is not False
                or spec.get("embedding_space") != "gemini-embedding-2"):
            raise ValueError("unexpected external model")
    elif spec.get("local_endpoint") is not True or name in CLOUD_EMBED_HOSTS:
        raise ValueError("local model required")
    return spec


def _supports(spec, items):
    if any(k not in spec["input_modalities"] for item in items for k in item["modalities"]):
        raise ValueError("model does not support these modalities")


def _response(reply, rid, name, key, count):
    if (not isinstance(reply, dict) or reply.get("request_id") != rid or reply.get("model") != name
            or not isinstance(reply.get(key), list) or len(reply[key]) != count):
        raise GatewayFailure("invalid_reply")
    rows = [None] * count
    for row in reply[key]:
        index = row.get("index") if isinstance(row, dict) else None
        if type(index) is not int or not 0 <= index < count or rows[index] is not None:
            raise GatewayFailure("invalid_reply")
        rows[index] = row
    return rows


async def _embed(gateway, identity, items, requested, expected, *, allow_cloud):
    name, version, space = identity
    rid = "emb-" + uuid4().hex
    permission = {"allow_cloud": True} if allow_cloud else {}
    reply = await gateway.embed(rid, "model:" + name, [i["payload"] for i in items], requested, **permission)
    rows = _response(reply, rid, name, "data", len(items))
    dims = reply.get("dimensions")
    if (type(dims) is not int or not 1 <= dims <= 16384 or expected and dims != expected
            or reply.get("embedding_space") != space or reply.get("model_version") != version):
        raise GatewayFailure("invalid_reply")
    try:
        return dims, {item["digest"]: unit_vector(row.get("embedding"), dims)
                      for item, row in zip(items, rows)}
    except ValueError as exc:
        raise GatewayFailure("invalid_reply") from exc


async def _rerank(gateway, name, query, hits):
    slots = [i for i, hit in enumerate(hits) if hit["text"]]
    if not slots:
        return 0
    docs = [hits[i]["text"] for i in slots]
    rid = "rank-" + uuid4().hex
    result = await gateway.rerank(rid, "model:" + name, query["payload"], docs, len(docs))
    rows = _response(result, rid, name, "results", len(docs))
    subset = []
    for index, row in zip(slots, rows):
        score = row.get("relevance_score")
        if type(score) not in (int, float) or not -1e100 < score < 1e100:
            raise GatewayFailure("invalid_reply")
        subset.append(hits[index] | {"rerank_score": score})
    for i, hit in zip(slots, sorted(subset, key=lambda item: -item["rerank_score"])):
        hits[i] = hit
    return len(slots)


async def _write(method, *args):
    # Keep the source lock until a transaction has actually finished on the worker.
    task = asyncio.create_task(asyncio.to_thread(method, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise


class VectorService:
    def __init__(self, path, project, library=None, media=None):
        self.store = VectorStore(path, project)
        self.library = library
        self.media = media
        if library:
            library.prune_vectors = self.store.prune_library
        self.lock = asyncio.Lock()
        self.reconciled = False

    async def _items(self, data):
        if data["action"] == "index_plugin":
            from .plugin_sdk import select_knowledge
            selected = select_knowledge(data.get("proposal"), sha256=data.get("sha256"),
                                        ids=data.get("ids"), assets=data.get("assets"))
            items = await self._items(selected)
            for item, label in zip(items, data["ids"]):
                item["source"].update(kind="plugin", title=label, proposal_sha256=data["sha256"])
            return items
        if data["action"] == "index_document":
            return await asyncio.to_thread(document_items, data)
        if data["action"] == "index_assets":
            keys = data.get("asset_ids")
            if (not isinstance(keys, list) or not 1 <= len(keys) <= MAX_PARTS
                    or any(not isinstance(k, str) for k in keys) or len(keys) != len(set(keys))):
                raise ValueError("select 1 to 8 distinct assets")
            items, total = [], 0
            for key in keys:
                item = await prepare(dict(id=key, asset_id=key, metadata=data.get("metadata", {})), self.media)
                total += item["size"]
                if total > MAX_MEDIA:
                    raise ValueError("oversize asset selection")
                item["id"] = "kb7:" + key
                item["source"]["source_id"] = "asset:" + key
                items.append(item)
            return items
        if data["action"] == "index_library":
            if self.library is None:
                raise ValueError("library unavailable")
            picks = data.get("picks")
            quotes = await asyncio.to_thread(self.library._select, picks)
            items = []
            for pick, quote in zip(picks, quotes):
                item = await prepare(quote["text"], None, query=True)
                item["id"] = "lib:" + pick["branch"] + ":" + str(pick["index"])
                item["source"] = dict(kind="library", doc=pick["id"], branch=pick["branch"],
                                      index=pick["index"], role=quote["role"], origin=quote["source"])
                items.append(item)
            return items
        values = data.get("items")
        if not isinstance(values, list) or not 1 <= len(values) <= 64:
            raise ValueError("expected 1 to 64 items")
        items, seen = [], set()
        total = parts = 0
        for value in values:
            item = await prepare(value, self.media)
            total += item["size"]
            parts += len(item["source"].get("media", []))
            if total > MAX_MEDIA or parts > MAX_PARTS or item["id"] in seen:
                raise ValueError("duplicate id or oversize media")
            items.append(item)
            seen.add(item["id"])
        return items

    async def _index(self, gateway, data, spec, identity, expected):
        items = await self._items(data)
        _supports(spec, items)
        unique = {item["digest"]: item for item in items}
        cached = await asyncio.to_thread(self.store.cached, (*identity,expected), unique) if expected else set()
        missing = [item for digest, item in unique.items() if digest not in cached]
        vectors = {}
        dims = expected
        replace = items[0]["source"]["source_id"] if data["action"] == "index_document" else None
        batch = 32 if replace else 64
        for start in range(0, len(missing), batch):
            dims, added = await _embed(gateway, identity, missing[start:start+batch], data.get("dimensions"), dims,
                                       allow_cloud=data.get("allow_cloud", False))
            vectors.update(added)
        await _write(self.store.upsert, (*identity,dims), "dimensions" not in data, items, vectors, replace)
        result = dict(dimensions=dims, indexed=len(items), embedded=len(vectors),
                      reused=len(items)-len(vectors), ids=[i["id"] for i in items])
        if replace:
            result["source_id"] = replace
        if data["action"] == "index_assets":
            result["source_ids"] = [i["source"]["source_id"] for i in items]
        return result

    async def _search(self, gateway, data, spec, identity, expected, catalog):
        limit = data.get("limit", 10)
        hybrid, rerank = data.get("hybrid", True), data.get("rerank", False)
        kinds = data.get("modalities", [])
        if (type(limit) is not int or not 1 <= limit <= 50 or type(hybrid) is not bool
                or type(rerank) is not bool or not rerank and "rerank_model" in data
                or not isinstance(kinds, list) or any(k not in KINDS for k in kinds)):
            raise ValueError("invalid vector search")
        key = source_id(data["source_id"]) if "source_id" in data else None
        _, metadata = _text_and_metadata("", data.get("metadata", {}))
        query = await prepare(data.get("query"), self.media, query=True)
        if query["size"] > MAX_MEDIA:
            raise ValueError("oversize media")
        _supports(spec, [query])
        if rerank:
            name = check_id(alias(data.get("rerank_model", "rerank-local")))
            ranker = _model(catalog, name, "rerank")
            _supports(ranker, [query, {"modalities": ["text"]}])
        dims, vectors = await _embed(gateway, identity, [query], data.get("dimensions"), expected,
                                     allow_cloud=data.get("allow_cloud", False))
        pool = min(64, max(12, limit * 3)) if rerank else limit
        hits = await asyncio.to_thread(self.store.search, (*identity,dims), vectors[query["digest"]],
                                       query["text"], set(kinds), pool, hybrid, key, metadata)
        ranked = await _rerank(gateway, name, query, hits) if rerank else 0
        return dict(dimensions=dims, hits=hits[:limit], reranked=ranked)

    async def handle(self, data, engine):
        action, opts = _validate(data)
        async with self.lock:
            if not self.reconciled:
                async with self.library.lock if self.library else nullcontext():
                    await _write(self.store.reconcile, self.library)
                self.reconciled = True
            if action == "stats":
                return await asyncio.to_thread(self.store.stats)
            if action in ("sources", "read_source"):
                key = source_id(data.get("source_id")) if action == "read_source" else None
                limit, offset = data.get("limit", 10 if key else 100), data.get("offset", 0)
                if (type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int
                        or not 0 <= offset <= 2**31-1):
                    raise ValueError("invalid source page")
                return await asyncio.to_thread(self.store.browse, opts, key, offset, limit)
            if action == "delete_source":
                return await _write(self.store.delete_source, source_id(data.get("source_id")), opts)
            if action == "delete":
                ids = data.get("ids")
                if not isinstance(ids, list) or not 1 <= len(ids) <= 128:
                    raise ValueError("expected ids")
                return await _write(self.store.delete, [check_id(i) for i in ids], opts)
            gateway = engine.gateway
            if gateway.project != self.store.project:
                raise ValueError("project mismatch")
            catalog = await gateway.info("models")
            model = opts.get("model", "embed-local")
            spec = _model(catalog, model, "embedding", allow_cloud=data.get("allow_cloud", False))
            version, space = check_id(spec.get("model_version")), check_id(spec.get("embedding_space"))
            if opts.get("version", version) != version or opts.get("space", space) != space:
                raise ValueError("embedding space mismatch")
            if spec.get("dimensions") and opts.get("dimensions", spec["dimensions"]) != spec["dimensions"]:
                raise ValueError("model dimension mismatch")
            identity = model, version, space
            expected = opts.get("dimensions") or spec.get("dimensions")
            if not expected:
                expected = await asyncio.to_thread(self.store.native_dimensions, identity)
            source_lock = self.library.lock if self.library and action in ("search", "index_library") else nullcontext()
            async with engine.generation_lock, source_lock:
                if action == "search":
                    result = await self._search(gateway, data, spec, identity, expected, catalog)
                else:
                    result = await self._index(gateway, data, spec, identity, expected)
            return dict(model=model, version=version, space=space, **result)
