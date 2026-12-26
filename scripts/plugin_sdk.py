"""Create an MCP stdio plugin, validate it without executing it, or run a trusted handshake."""
import argparse
import asyncio
from contextlib import closing
import json
from pathlib import Path
import sys
import tempfile

LAUNCHER = Path(__file__).resolve()
sys.path.insert(0, str(LAUNCHER.parents[1] / "agentflow"))

from jsonschema.exceptions import SchemaError
from miao import plugin_sdk as sdk


def summary(folder, previous=None):
    manifest, _, digest = sdk.read_bundle(folder)
    info = dict(schema=manifest["schema"], name=manifest["name"], version=manifest["version"],
                declared=[t["name"] for t in manifest["tools"]], bundle_sha256=digest)
    if previous is not None:
        info["comparison"] = sdk.compare_inputs(previous, manifest) | {"from_version":previous["version"]}
    return info


def require(condition, message):
    if not condition:
        raise ValueError(message)


async def probe(folder, previous=None):
    """Trusted handshakes can start plugin code. This command never dispatches a tool."""
    from miao.extensions import Extensions

    config = folder / "mcp.json"
    info = summary(folder, previous)
    saved = json.loads(config.read_text(encoding="utf8"), object_pairs_hook=sdk._unique)
    allow = saved["servers"][info["name"]]["tools"]
    require(saved == sdk.configuration(folder, LAUNCHER, allow) and
            saved["servers"][info["name"]]["args"][-1] == info["bundle_sha256"], "review and regenerate mcp.json")
    ext = Extensions(mcp=config)
    try:
        await ext.reload()
        versions = {binding["version"] for _, binding, _, _ in ext.pool.entries.values()}
        expected = {f"mcp__{info['name']}__{name}" for name in allow}
        require(set(ext.pool.entries) == expected and versions == {info["version"]}, "MCP handshake mismatch")
        return info | dict(published=sorted(expected), handshake=True, tool_calls=0)
    finally:
        await ext.close()


def candidate_example():
    return sdk.knowledge([
        {"id":"guide", "text":"The amber lamp indicates a pending calibration.",
         "metadata":{"topic":"calibration"}},
        {"id":"panel", "text":"Calibration panel", "asset_id":"media_" + "1"*64},
    ])


def candidate_check():
    proposal = candidate_example()
    expected = proposal["sha256"]
    selected = sdk.select_knowledge(proposal, sha256=expected, ids=["guide"])
    require(len(selected["items"])==1 and selected["items"][0]["text"]==proposal["items"][0]["text"]
            and "asset_id" not in selected["items"][0], "unselected candidate leaked")
    for label, digest in (("panel", expected), ("guide", "0"*64)):
        try:
            sdk.select_knowledge(proposal, sha256=digest, ids=[label])
        except ValueError:
            pass
        else:
            raise ValueError("candidate pin or asset permission not enforced")
    return dict(schema=proposal["schema"], selected=1, unapproved_media_rejected=True,
                stale_digest_rejected=True, indexed=0)


async def exercise():
    """Real host and approval state, scripted proposals, only a freshly generated fixed fixture."""
    from miao.engine import Engine
    from miao.extensions import Extensions
    from miao.store import Conflict, Store

    call = {"id":"call", "name":"mcp__words__stats", "arguments":{"text":"猫\ncat"}}

    class Fixture:
        project = "demo"

        async def generate(self, request, selector, messages, **options):
            reply = {"role":"assistant", "content":""}
            if messages[-1]["role"] == "user":
                reply["tool_calls"] = [call]
            return reply, "fixture", None

    with tempfile.TemporaryDirectory(prefix="Miao SDK ") as tmp:
        root = Path(tmp).resolve()
        plugin, workspace = root / "示例 plugin", root / "workspace"
        sdk.scaffold(plugin, LAUNCHER)
        workspace.mkdir()
        report = await probe(plugin)
        ext = Extensions(mcp=plugin / "mcp.json", root=workspace)
        try:
            await ext.reload()
            require(not ext.has("mcp__words__uppercase"), "unselected tool exposed")
            require(ext.binding(call | {"arguments":{"text":10}}, ext.pool) is None, "bad input accepted")
            store = Store(":memory:", workspace, "demo")
            with closing(store.db):
                engine = Engine(store, Fixture(), None, extensions=ext)
                for action in ("deny", "reload", "allow"):
                    run = await engine.submit(action, "one", "inspect fixture")
                    op, rid = run["pending"], run["id"]
                    require(run["state"] == "waiting" and op["body"]["name"] == call["name"], "approval missing")
                    try:
                        await engine.approve(rid, op["id"], "wrong", True)
                    except Conflict:
                        pass
                    else:
                        raise ValueError("wrong fingerprint accepted")
                    if action == "reload":
                        await ext.reload()
                    done = await engine.approve(rid, op["id"], op["fingerprint"], action != "deny")
                    events = store.events(rid)
                    dispatches = sum(e["kind"] == "dispatched" for e in events)
                    require(done["state"] == "completed" and dispatches == int(action == "allow"),
                            "approval dispatch mismatch")
                    tools = [e["body"] for e in events if e["kind"] == "message" and e["body"]["role"] == "tool"]
                    outcome = json.loads(tools[-1]["content"])
                    if action == "deny":
                        require(outcome["status"] == "denied", "denial lost")
                    elif action == "reload":
                        require(outcome["error"] == "tool_changed", "stale connection accepted")
                    else:
                        require(outcome == {"status":"ok", "result":{"characters":5, "lines":2}}, "bad tool result")
                        report.update(result=outcome["result"], tool_calls=dispatches)
                report.update(allowlist=True, invalid_arguments_rejected=True, wrong_fingerprint_rejected=True,
                              denied_without_dispatch=True, stale_approval_rejected=True, model_calls=0)
        finally:
            await ext.close()
        previous, _, _ = sdk.read_bundle(plugin)
        changed = json.loads((plugin / "plugin.json").read_bytes())
        changed["version"] = "0.2.0"
        changed["tools"][0]["inputSchema"]["properties"]["trim"] = {"type":"boolean"}
        (plugin / "plugin.json").write_text(json.dumps(changed, indent=2), encoding="utf8", newline="\n")
        (plugin / "plugin.py").write_text(sdk.EXAMPLE.replace("def stats(text):",
            "def stats(text, trim=False):\n    if trim:\n        text = text.strip()"), encoding="utf8", newline="\n")
        try:
            await probe(plugin)
        except ValueError as exc:
            require("regenerate mcp.json" in str(exc), "unexpected change error")
        else:
            raise ValueError("stale plugin pin accepted")
        sdk.write_config(plugin, LAUNCHER, ["stats"], replace=True)
        upgrade = await probe(plugin, previous)
        require(upgrade["comparison"]["optional_changes"] == ["stats"] and
                upgrade["published"] == report["published"], "upgrade changed plugin contract")
        examples = json.loads((plugin / "examples.json").read_bytes())
        accepted = sdk.rehearse(previous, changed, examples)
        changed["version"] = "0.3.0"
        changed["tools"][0]["inputSchema"]["properties"]["text"]["maxLength"] = 3
        refused = sdk.rehearse(previous, changed, examples)
        require(accepted["passed"] and not refused["passed"] and
                refused["rejected"] == [dict(example=1, tool="stats", rule="maxLength")],
                "upgrade rehearsal missed a constraint regression")
        report.update(upgrade=upgrade | {"stale_config_rejected":True}, passed=True, knowledge=candidate_check(),
                      rehearsal={"compatible":accepted, "negative_control":refused})
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="cmd", required=True)
    for action in ("init", "validate", "configure", "probe", "rehearse"):
        sub = commands.add_parser(action)
        sub.add_argument("folder", type=Path)
        if action in ("validate", "probe", "rehearse"):
            sub.add_argument("--against", type=Path, required=action=="rehearse",
                             help="compare inputs with a previous plugin.json")
        if action == "rehearse":
            sub.add_argument("--cases", type=Path, required=True, help="old argument examples in JSON")
        if action == "init":
            sub.add_argument("--name", default="words")
        elif action == "configure":
            sub.add_argument("--allow", action="append", required=True, help="explicitly publish this tool; repeatable")
            sub.add_argument("--replace", action="store_true", help="replace existing mcp.json")
        elif action == "probe":
            sub.add_argument("--trust", action="store_true", required=True, help="start this reviewed local program")
    commands.add_parser("page-demo", help="emit a declarative page example")
    commands.add_parser("page-check", help="validate a page or plugin manifest from stdin")
    commands.add_parser("memory-demo", help="emit a synthetic memory proposal")
    commands.add_parser("transfer-demo",help="emit a synthetic portable memory bundle")
    commands.add_parser("transfer-check",help="verify a local bundle on stdin without submitting it")
    transfer=commands.add_parser("transfer-select",allow_abbrev=False,
                                 help="prepare selected pending suggestions only")
    transfer.add_argument("--sha256",required=True)
    transfer.add_argument("--pick",action="append",required=True)
    memory = commands.add_parser("memory-select", help="prepare a reviewed pending suggestion without sending it",
                                 allow_abbrev=False)
    memory.add_argument("--sha256", required=True)
    commands.add_parser("lesson-demo", help="emit a synthetic experience suggestion")
    lesson = commands.add_parser("lesson-select", help="bind an owner-reviewed suggestion to a local run",
                                 allow_abbrev=False)
    lesson.add_argument("--sha256",required=True)
    lesson.add_argument("--run-id",required=True)
    commands.add_parser("knowledge-demo", help="emit a synthetic offline proposal")
    commands.add_parser("knowledge-check", help="validate and preview a proposal on stdin")
    select = commands.add_parser("knowledge-select", help="prepare a local request on stdout without submitting it",
                                 allow_abbrev=False)
    select.add_argument("--sha256", required=True)
    select.add_argument("--pick", action="append", required=True)
    select.add_argument("--allow-asset", action="append", default=[])
    commands.add_parser("selftest", help="fixed offline fixture only").add_argument("--output", type=Path)
    commands.add_parser("serve", help="internal MCP stdio entry point").add_argument("digest")
    args = cli.parse_args()
    try:
        if args.cmd == "serve":
            asyncio.run(sdk.serve(Path.cwd(), args.digest))
            return
        if args.cmd in ("page-demo","page-check"):
            from miao.plugin_pages import EXAMPLE, pages
            result = EXAMPLE if args.cmd=="page-demo" else {"pages":pages(json.loads(sys.stdin.buffer.read(512*1024)))}
        elif args.cmd == "memory-demo":
            result = sdk.memory("deployment", "Deploy the demo to the violet test cluster.")
        elif args.cmd == "transfer-demo":
            from miao.recall_rc import bundle
            result=bundle("a"*32,[dict(key="Drawing",text="Use millimetres.",revision=4),
                                  dict(key="Report",text="Check the project header.",revision=9)])
        elif args.cmd == "lesson-demo":
            result = sdk.lesson("Offline export","Check page count before publishing the demo.",outcome="correction")
        elif args.cmd == "knowledge-demo":
            result = candidate_example()
        elif args.cmd in ("memory-select","lesson-select","knowledge-check","knowledge-select",
                          "transfer-check","transfer-select"):
            raw = sys.stdin.buffer.read(65537)
            require(len(raw) <= 65536, "proposal JSON exceeds 64 KiB")
            proposal = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=sdk._unique)
            if args.cmd == "memory-select":
                result = sdk.suggest_memory(proposal, sha256=args.sha256)
            elif args.cmd == "transfer-check":
                result = sdk.inspect_transfer(proposal)
            elif args.cmd == "transfer-select":
                result = sdk.select_transfer(proposal,sha256=args.sha256,keys=args.pick)
            elif args.cmd == "lesson-select":
                result = sdk.suggest_lesson(proposal,sha256=args.sha256,run_id=args.run_id)
            elif args.cmd == "knowledge-check":
                result = sdk.validate_knowledge(proposal)
            else:
                result = sdk.select_knowledge(proposal, sha256=args.sha256, ids=args.pick, assets=args.allow_asset)
        elif args.cmd == "selftest":
            result = asyncio.run(exercise())
            if args.output:
                with args.output.open("x", encoding="utf8") as stream:
                    json.dump(result, stream, indent=2)
        else:
            folder = args.folder.resolve()
            if args.cmd == "init":
                sdk.scaffold(folder, LAUNCHER, args.name)
            elif args.cmd == "configure":
                sdk.write_config(folder, LAUNCHER, args.allow, replace=args.replace)
            previous = None
            if getattr(args, "against", None):
                previous = sdk.validate(json.loads(args.against.read_text(encoding="utf-8-sig"),
                                                   object_pairs_hook=sdk._unique))
            if args.cmd == "rehearse":
                cases = json.loads(args.cases.read_text(encoding="utf-8-sig"), object_pairs_hook=sdk._unique)
                current, _, digest = sdk.read_bundle(folder)
                result = sdk.rehearse(previous, current, cases) | {"bundle_sha256":digest}
            else:
                result = asyncio.run(probe(folder, previous)) if args.cmd == "probe" else summary(folder, previous)
    except (OSError, KeyError, ValueError, TypeError, SyntaxError, SchemaError) as exc:
        cli.error(str(exc))
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if args.cmd == "rehearse" and not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
