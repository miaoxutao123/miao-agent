"""Miao Plugin SDK 1 preview. Explicit manifests and MCP stdio, with owner-selected visibility."""
from contextlib import redirect_stdout
from hashlib import sha256
import inspect
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

from jsonschema.validators import Draft202012Validator

from .clients import encode


FORMAT = "miao.plugin.v1"
NAME = re.compile(r"[a-zA-Z0-9_-]+")
SCHEMA = {"type":"object", "properties":{"text":{"type":"string", "maxLength":4096}},
          "required":["text"], "additionalProperties":False}
EXAMPLE = '''from miao.plugin_sdk import Plugin

plugin = Plugin()


@plugin.tool("stats")
def stats(text):
    return {"characters": len(text), "lines": len(text.splitlines())}


@plugin.tool("uppercase")
async def uppercase(text):
    return {"text": text.upper()}
'''


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("duplicate JSON key")
    return data


def _local_schema(value):
    if isinstance(value, dict):
        if {"$schema", "$ref", "$dynamicRef", "$recursiveRef", "$id"} & value.keys():
            raise ValueError("use an inline JSON Schema without references")
        for child in value.values():
            _local_schema(child)
    elif isinstance(value, list):
        for child in value:
            _local_schema(child)


def validate(manifest):
    """Check a manifest without importing the plugin or resolving remote resources."""
    if isinstance(manifest, dict) and "pages" in manifest:
        from .plugin_pages import pages
        pages(manifest)
    if not isinstance(manifest, dict) or set(manifest) - {"pages"} != {"schema", "name", "version", "tools"}:
        raise ValueError("expected schema, name, version and tools")
    name, version, tools = (manifest[k] for k in ("name", "version", "tools"))
    if manifest["schema"] != FORMAT or not isinstance(name, str) or not NAME.fullmatch(name):
        raise ValueError("unknown plugin schema or invalid name")
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("expected numeric major.minor.patch")
    if not isinstance(tools, list) or not tools:
        raise ValueError("declare at least one tool")
    seen = set()
    for item in tools:
        if not isinstance(item, dict) or set(item) != {"name","description","inputSchema"}:
            raise ValueError("expected tool name, description and inputSchema")
        key, description, schema = item["name"], item["description"], item["inputSchema"]
        if (not isinstance(key, str) or not NAME.fullmatch(key) or len(f"mcp__{name}__{key}") > 64
                or key in seen or not isinstance(description, str) or not description.strip()):
            raise ValueError("invalid or duplicate tool name, or empty description")
        seen.add(key)
        if (not isinstance(schema, dict) or schema.get("type") != "object"
                or not isinstance(schema.get("properties"), dict) or schema.get("additionalProperties") is not False):
            raise ValueError("declare object properties and additionalProperties=false")
        _local_schema(schema)
        Draft202012Validator.check_schema(schema)
        if not set(schema.get("required", ())) <= schema["properties"].keys():
            raise ValueError("required argument missing from properties")
    return manifest


def read_bundle(folder):
    """Read exactly the code to be executed and pin those bytes to the owner configuration."""
    data = (folder / "plugin.json").read_bytes()
    manifest = validate(json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique))
    code = (folder / "plugin.py").read_bytes()
    program = compile(code, str(folder / "plugin.py"), "exec", dont_inherit=True)
    return manifest, program, sha256(data + b"\0" + code).hexdigest()


def compare_inputs(previous, current):
    """Spot breaking changes to closed object inputs. Escalate arbitrary schema changes for review."""
    old, new = validate(previous), validate(current)
    if old["name"] != new["name"]:
        raise ValueError("baseline is for a different plugin")
    before, after = ({t["name"]:t["inputSchema"] for t in m["tools"]} for m in (old,new))
    removed = sorted(before.keys() - after.keys())
    added = sorted(after.keys() - before.keys())
    breaking, review, optional = [], [], []
    for tool in sorted(before.keys() & after.keys()):
        left, right = before[tool], after[tool]
        if json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True):
            continue
        a, b = left["properties"], right["properties"]
        required = set(right.get("required", [])) - set(left.get("required", []))
        if required or a.keys() - b.keys():
            breaking.append(dict(tool=tool, new_required=sorted(required), removed=sorted(a.keys()-b.keys())))
        elif (set(left) | set(right)) - {"type","properties","required","additionalProperties"} or any(
                json.dumps(a[key], sort_keys=True) != json.dumps(b[key], sort_keys=True) for key in a):
            review.append(tool)
        else:
            optional.append(tool)
    state = "breaking" if breaking or removed else "review" if review else "compatible"
    return dict(inputs=state, removed_tools=removed, added_tools=added, breaking=breaking,
                review=review, optional_changes=optional)


def rehearse(previous, current, cases):
    """Replay valid old argument sets against a new manifest without executing either plugin."""
    comparison = compare_inputs(previous, current)
    if not isinstance(cases, list) or not cases:
        raise ValueError("provide a nonempty list of examples")
    old, new = ({t["name"]:Draft202012Validator(t["inputSchema"]) for t in m["tools"]}
                for m in (previous, current))
    failures = []
    covered = set()
    for index, case in enumerate(cases, 1):
        if (not isinstance(case, dict) or set(case) != {"tool", "arguments"}
                or not isinstance(case["tool"], str) or case["tool"] not in old
                or not old[case["tool"]].is_valid(case["arguments"])):
            raise ValueError(f"example {index} is invalid for the previous manifest")
        name = case["tool"]
        covered.add(name)
        if name not in new:
            rule = "removed_tool"
        else:
            error = next(new[name].iter_errors(case["arguments"]), None)
            if error is None:
                continue
            rule = error.validator or "schema"
        failures.append(dict(example=index, tool=name, rule=rule))
    return dict(from_version=previous["version"], version=current["version"], comparison=comparison,
                examples=len(cases), rejected=failures, untested_tools=sorted(old.keys() - covered),
                passed=not failures and comparison["inputs"] != "breaking", tool_calls=0)


def configuration(folder, launcher, allow):
    manifest, _, digest = read_bundle(folder)
    if (not isinstance(allow, list) or not allow or len(set(allow)) != len(allow)
            or not set(allow) <= {t["name"] for t in manifest["tools"]}):
        raise ValueError("select distinct declared tools explicitly")
    args = ["-I", "-B", "-X", "utf8", str(launcher.resolve()), "serve", digest]
    return {"servers":{manifest["name"]:{"command":"{python}", "args":args, "tools":allow}}}


def write_config(folder, launcher, allow, *, replace=False):
    config = configuration(folder, launcher, allow)
    path = folder / "mcp.json"
    if path.is_symlink():
        raise ValueError("refuse to replace a linked configuration")
    text = json.dumps(config, ensure_ascii=False, indent=2)
    if replace:
        with TemporaryDirectory(dir=folder) as tmp:
            staged = Path(tmp) / "mcp.json"
            staged.write_text(text, encoding="utf8", newline="\n")
            staged.replace(path)
    else:
        with path.open("x", encoding="utf8", newline="\n") as stream:
            stream.write(text)


def scaffold(folder, launcher, name="words"):
    tools = [{"name":key, "description":desc, "inputSchema":SCHEMA} for key, desc in
             [("stats","Count characters and lines in text."), ("uppercase","Return uppercase text.")]]
    manifest = validate(dict(schema=FORMAT, name=name, version="0.1.0", tools=tools))
    folder.mkdir(parents=True)
    (folder / "plugin.json").write_text(json.dumps(manifest, indent=2), encoding="utf8", newline="\n")
    (folder / "plugin.py").write_text(EXAMPLE, encoding="utf8", newline="\n")
    examples = [dict(tool="stats", arguments={"text":"hello"}), dict(tool="uppercase", arguments={"text":"abc"})]
    (folder / "examples.json").write_text(json.dumps(examples, indent=2), encoding="utf8", newline="\n")
    write_config(folder, launcher, ["stats"])


MEMORY = "miao.memory.v1"


def memory(key, text):
    """Offer one fact. A reviewed digest authorizes a pending suggestion only."""
    from .recall_b8 import candidate
    key,text=candidate(key,text)
    body={"schema":MEMORY,"key":key,"text":text}
    return body | {"sha256":sha256(encode(body).encode("utf8")).hexdigest()}


def validate_memory(proposal, expected):
    if not isinstance(proposal,dict) or set(proposal)!={"schema","key","text","sha256"}:
        raise ValueError("invalid memory proposal")
    verified=memory(proposal["key"],proposal["text"])
    if verified!=proposal or verified["sha256"]!=expected:
        raise ValueError("memory proposal changed")
    return verified


def suggest_memory(proposal, *, sha256):
    """Prepare a local owner request. This never makes a connection or approves the suggestion."""
    return dict(action="propose_plugin",proposal=validate_memory(proposal,sha256),sha256=sha256)


LESSON = "miao.lesson.v1"


def lesson(key, text, *, outcome):
    """Propose an experience without selecting a run, address or permission."""
    from .recall_b8 import candidate
    key,text=candidate(key,text)
    if outcome not in ("success","correction"):
        raise ValueError("expected success or correction")
    body=dict(schema=LESSON,key=key,text=text,outcome=outcome)
    return body | {"sha256":sha256(encode(body).encode("utf8")).hexdigest()}


def suggest_lesson(proposal, *, sha256, run_id):
    """The host chooses the local run only after reviewing a closed proposal."""
    if (not isinstance(proposal,dict) or set(proposal)!={"schema","key","text","outcome","sha256"}
            or not isinstance(run_id,str) or not re.fullmatch("[a-f0-9]{32}",run_id)):
        raise ValueError("expected a lesson and a host-selected run")
    item=lesson(proposal["key"],proposal["text"],outcome=proposal["outcome"])
    if item!=proposal or item["sha256"]!=sha256:
        raise ValueError("lesson proposal changed")
    return dict(action="lesson",run_id=run_id,key=item["key"],text=item["text"],
                outcome=item["outcome"],plugin_sha256=sha256)


def inspect_transfer(proposal):
    """Check the complete local bundle without loading another project's database."""
    from .recall_rc import check
    return check(proposal)


def select_transfer(proposal, *, sha256, keys):
    """Build an owner request for selected suggestions only. No HTTP calls or approvals."""
    package=inspect_transfer(proposal)
    if (package["sha256"]!=sha256 or not isinstance(keys,list) or not keys
            or not all(isinstance(k,str) for k in keys) or len(set(keys))!=len(keys)
            or set(keys)-{row["key"] for row in package["items"]}):
        raise ValueError("expected reviewed transfer digest and distinct selected topics")
    return dict(action="import_selected",bundle=package,sha256=sha256,keys=keys)


KNOWLEDGE = "miao.knowledge.v1"


def knowledge(items):
    """Construct a data-only proposal. The SDK never opens files, assets or connections here."""
    from .vector_input import _text_and_metadata, check_id

    if not isinstance(items, list) or not 1 <= len(items) <= 8:
        raise ValueError("select one to eight candidates")
    clean, seen = [], set()
    for value in items:
        if not isinstance(value, dict) or value.keys() - {"id", "text", "asset_id", "metadata"}:
            raise ValueError("unexpected candidate fields")
        key = check_id(value.get("id"))
        if key in seen or not NAME.fullmatch(key) or len(key) > 64:
            raise ValueError("invalid or duplicate candidate id")
        seen.add(key)
        row = {"id":key}
        body = value.get("text", "")
        attrs = value.get("metadata", {})
        text, metadata = _text_and_metadata(body, attrs)
        if text != body.strip() or metadata != attrs:
            raise ValueError("remove sensitive or control content before proposing knowledge")
        if text:
            row["text"] = text
        if "asset_id" in value:
            asset = value["asset_id"]
            if not isinstance(asset, str) or not re.fullmatch("media_[0-9a-f]{64}", asset):
                raise ValueError("expected a content-addressed media reference")
            row["asset_id"] = asset
        elif not text:
            raise ValueError("candidate needs text or an asset")
        if metadata:
            row["metadata"] = metadata
        clean.append(row)
    body = {"schema":KNOWLEDGE, "items":clean}
    raw = encode(body).encode("utf8")
    if len(raw) > 12 * 1024:
        raise ValueError("proposal exceeds the MCP preview budget")
    return body | {"sha256":sha256(raw).hexdigest()}


def validate_knowledge(proposal):
    if not isinstance(proposal, dict) or set(proposal) != {"schema", "items", "sha256"}:
        raise ValueError("invalid knowledge proposal")
    checked = knowledge(proposal["items"])
    if encode(checked) != encode(proposal):
        raise ValueError("proposal changed or invalid digest")
    return checked


def select_knowledge(proposal, *, sha256, ids, assets=None):
    """Host-side conversion only. Require owner-selected candidates and exact media IDs."""
    verified = validate_knowledge(proposal)
    choices = {row["id"]:row for row in verified["items"]}
    if (sha256 != verified["sha256"] or not isinstance(ids, list) or not ids or
            any(not isinstance(k, str) or k not in choices for k in ids) or len(ids) != len(set(ids))):
        raise ValueError("review the digest and choose distinct candidates")
    assets = [] if assets is None else assets
    expected = {choices[k]["asset_id"] for k in ids if "asset_id" in choices[k]}
    if (not isinstance(assets, list) or any(not isinstance(a, str) for a in assets) or
            len(assets) != len(expected) or set(assets) != expected):
        raise ValueError("the owner must select the exact media ids")
    # Ignore candidate labels as storage IDs. They cannot replace existing user-defined rows.
    labels = list(choices)
    return dict(action="upsert", items=[choices[k] | {"id":f"plugin:{sha256}:{labels.index(k)}"}
                                        for k in ids])


class Plugin:
    """Register synchronous or asynchronous keyword handlers returning JSON objects."""
    def __init__(self):
        self.handlers = {}

    def tool(self, name):
        def register(fn):
            if name in self.handlers:
                raise ValueError("duplicate handler")
            self.handlers[name] = fn
            return fn
        return register

    def check(self, manifest):
        if set(self.handlers) != {t["name"] for t in manifest["tools"]}:
            raise ValueError("handlers do not match declared tools")
        for tool in manifest["tools"]:
            schema = tool["inputSchema"]
            signature = inspect.signature(self.handlers[tool["name"]])
            for keys in (schema.get("required", ()), schema["properties"]):
                signature.bind(**dict.fromkeys(keys))

    async def invoke(self, name, arguments):
        try:
            value = self.handlers[name](**arguments)
            if inspect.isawaitable(value):
                value = await value
            if not isinstance(value, dict):
                raise TypeError()
            encode(value)
            return value
        except Exception:
            # Do not send exception details, local paths or credentials to the model.
            raise RuntimeError("plugin handler failed") from None


async def serve(folder, expected):
    """Only invoked by the explicitly configured local stdio process."""
    from mcp import types
    from mcp.server import Server
    from mcp.server.stdio import stdio_server

    manifest, program, digest = read_bundle(folder)
    if digest != expected:
        raise ValueError("source or manifest changed; review and configure again")
    scope = {"__name__":"miao_plugin", "__file__":str(folder / "plugin.py")}
    with redirect_stdout(sys.stderr):
        exec(program, scope)
    plugin = scope.get("plugin")
    if not isinstance(plugin, Plugin):
        raise ValueError("export a Plugin instance named plugin")
    plugin.check(manifest)
    server = Server(manifest["name"], version=manifest["version"])

    @server.list_tools()
    async def list_tools():
        return [types.Tool(**item) for item in manifest["tools"]]

    @server.call_tool()
    async def call_tool(name, arguments):
        return await plugin.invoke(name, arguments)

    async with stdio_server() as streams:
        with redirect_stdout(sys.stderr):
            await server.run(*streams, server.create_initialization_options())
