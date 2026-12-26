import argparse
import json
import os
from uuid import uuid4
from pathlib import Path

import httpx


def main():
    parser = argparse.ArgumentParser(description="Local AgentFlow client")
    parser.add_argument("--port", type=int, default=int(os.getenv("MIAO_PORT", 8722)))
    sub = parser.add_subparsers(dest="command", required=True)
    quality = sub.add_parser("quality")
    quality.add_argument("--history", action="store_true")
    quality.add_argument("--compare-run", nargs="+", metavar="RUN_ID")
    quality.add_argument("--limit", type=int, default=30)
    quality.add_argument("--model")
    quality.add_argument("--test-profile")
    sub.add_parser("checkpoints").add_argument("run", nargs="?")
    joint = sub.add_parser("joint", help="Verify a pinned upstream and its consumer in private copies")
    joint.add_argument("operation", choices=("plan", "run", "verify"))
    joint.add_argument("id", nargs="?")
    joint.add_argument("--upstream", help="fixed upstream test profile")
    joint.add_argument("--downstream", help="fixed downstream test profile")
    joint.add_argument("--confirm", action="store_true")
    batch = sub.add_parser("parallel")
    batch.add_argument("operation", choices=("list", "plan", "route", "start", "revise", "repair", "retry", "decompose", "show", "diff", "integrate", "resume", "cancel",
                                              "watch", "discard"), default="list", nargs="?")
    batch.add_argument("group", nargs="?")
    batch.add_argument("--file", type=Path, help="JSON goal, graph, retry or conflict resolutions")
    batch.add_argument("--confirm", action="store_true")
    send = sub.add_parser("send")
    send.add_argument("session")
    send.add_argument("text")
    send.add_argument("--id", default=None)
    send.add_argument("--model")
    send.add_argument("--planner", help="team planner alias")
    send.add_argument("--review-model", help="isolated reviewer alias")
    send.add_argument("--audit-model", help="second independent reviewer alias")
    send.add_argument("--worker", action="append", help="team worker alias, repeat for round-robin")
    modes = send.add_mutually_exclusive_group()
    for mode in ("team", "code", "isolated"):
        modes.add_argument("--" + mode, action="store_const", dest="mode", const=mode)
    send.set_defaults(mode="single")
    send.add_argument("--test-profile")
    send.add_argument("--python-repair", action="store_true", help="Local Qwen4 numbered edits in --isolated mode")
    send.add_argument("--self-manage", action="store_true", help="Enable session controls for one local Qwen4 turn")
    send.add_argument("--depends-on")
    send.add_argument("--max-reworks", type=int, choices=(0, 1, 2))
    for method in ("cancel", "pause", "isolation", "publish", "discard", "recovery"):
        cmd = sub.add_parser(method)
        cmd.add_argument("run")
        if method == "discard":
            cmd.add_argument("--confirm", required=True, action="store_true")
        if method == "pause":
            flags = cmd.add_mutually_exclusive_group()
            flags.add_argument("--after-step", action="store_true", default=None)
            flags.add_argument("--clear-after-step", dest="after_step", action="store_false", default=None)
    lsp = sub.add_parser("lsp")
    lsp.add_argument("path")
    lsp.add_argument("line", type=int)
    lsp.add_argument("column", type=int)
    lsp.add_argument("--run")
    src = sub.add_parser("file")
    src.add_argument("path")
    src.add_argument("--line", type=int, default=1)
    src.add_argument("--run")
    for route in ("index", "tree", "symbols", "context"):
        cmd = sub.add_parser(route)
        cmd.add_argument("--run")
        if route not in ("index", "tree"):
            cmd.add_argument("query")
        if route == "symbols":
            cmd.add_argument("--path")
    sub.add_parser("tests").add_argument("--profile", default="python_unittest")
    sub.add_parser("rollback").add_argument("change")
    for name in ("test-profiles", "changes", "git-status", "git-diff", "usage", "models"):
        sub.add_parser(name)
    export = sub.add_parser("export")
    export.add_argument("session")
    export.add_argument("output", type=Path)
    export.add_argument("--jsonl", action="store_true")
    for method in ["show", "events", "resume", "watch"]:
        cmd = sub.add_parser(method)
        cmd.add_argument("run")
        if method in ("events", "watch"):
            cmd.add_argument("--after", type=int, default=0)
        elif method == "resume":
            resume = cmd
            cmd.add_argument("--checkpoint-seq", type=int)
            cmd.add_argument("--verify-receipt", action="store_true")
    for method in ["jobs", "tools", "skills", "mcp-reload", "workspace", "sessions"]:
        sub.add_parser(method)
    sub.add_parser("history").add_argument("session")
    sub.add_parser("job").add_argument("job_id")
    logs = sub.add_parser("job-logs")
    logs.add_argument("job_id")
    logs.add_argument("--stream", choices=["stdout", "stderr"], default="stdout")
    logs.add_argument("--offset", type=int, default=0)
    sub.add_parser("compact").add_argument("session")
    close = sub.add_parser("close")
    close.add_argument("run")
    close.add_argument("note")
    vote = sub.add_parser("decide")
    vote.add_argument("run")
    vote.add_argument("operation")
    vote.add_argument("fingerprint")
    vote.add_argument("vote", choices=["allow", "deny"])
    for cmd in (send, resume, vote):
        cmd.add_argument("--async", dest="background", action="store_true")
    args = parser.parse_args()
    with httpx.Client(base_url=f"http://127.0.0.1:{args.port}/v1/",
                      headers={"Authorization": "Bearer " + os.environ["MIAO_DAEMON_TOKEN"]},
                      timeout=900, trust_env=False) as cli:
        suffix = "?async=1" if getattr(args, "background", False) else ""
        if args.command == "quality" and args.compare_run:
            response = cli.post("quality/contest", json={"runs": args.compare_run})
        elif args.command == "quality":
            params = {"limit": args.limit, "model": args.model, "test_profile": args.test_profile}
            response = (cli.get("quality/history", params={k: v for k, v in params.items() if v is not None})
                        if args.history or args.model or args.test_profile else cli.get("quality"))
        elif args.command == "checkpoints":
            response = cli.get(f"runs/{args.run}/checkpoints" if args.run else "checkpoints")
        elif args.command == "joint":
            if args.operation == "plan":
                if not args.upstream or not args.downstream or args.id or args.confirm:
                    parser.error("joint plan requires --upstream and --downstream")
                data = dict(action="plan", upstream=args.upstream, downstream=args.downstream)
            else:
                if not args.id or args.upstream or args.downstream or args.confirm != (args.operation == "run"):
                    parser.error("use joint run ID --confirm or joint verify ID")
                data = dict(action=args.operation, id=args.id, confirm=args.confirm)
            response = cli.post("workspace/joint", json=data)
        elif args.command == "parallel":
            op = args.operation
            if op in ("repair", "revise", "retry", "decompose") and not args.file:
                parser.error(op + " requires --file")
            if op in ("cancel", "discard") and not args.confirm:
                parser.error("cancel/discard requires --confirm")
            if op == "list":
                response = cli.get("parallel")
            elif op in ("start", "plan", "route"):
                if not args.file:
                    parser.error(op + " requires --file")
                route = "parallel" if op == "start" else "parallel/" + op
                response = cli.post(route, json=json.loads(args.file.read_text(encoding="utf-8-sig")))
            elif not args.group:
                parser.error("missing group id")
            elif op == "watch":
                route = f"parallel/{args.group}/watch"
                if args.file and not args.confirm:
                    parser.error("starting or stopping a watch requires --confirm")
                response = cli.post(route, json=json.loads(args.file.read_text(encoding="utf-8-sig"))) if args.file else cli.get(route)
            elif op in ("show", "diff"):
                response = cli.get("parallel/" + args.group + ("/diff" if op == "diff" else ""))
            else:
                payload = json.loads(args.file.read_text(encoding="utf-8-sig")) if args.file else {}
                response = cli.post(f"parallel/{args.group}/{op}", json=payload)
        elif args.command == "send":
            routing = {}
            if args.planner:
                routing["planner"] = args.planner
            if args.worker:
                routing["workers"] = args.worker
            if routing and args.mode != "team":
                parser.error("--planner and --worker require --team")
            reviews = {k: v for k in ("review_model", "audit_model") if (v := getattr(args, k))}
            if reviews and args.mode != "isolated":
                parser.error("--review-model and --audit-model require --isolated")
            if args.audit_model and args.review_model in (None, args.audit_model):
                parser.error("--audit-model requires a distinct --review-model")
            if args.python_repair and args.mode!="isolated":
                parser.error("--python-repair requires --isolated")
            if args.self_manage and (args.mode != "single" or args.model not in (None, "model:qwen4") or args.depends_on):
                parser.error("--self-manage requires an independent single turn on local Qwen4")
            if args.test_profile and args.mode not in ("code", "isolated"):
                parser.error("--test-profile requires --code or --isolated")
            mid = args.id or uuid4().hex
            print("message_id", mid, flush=True)
            response = cli.post(f"sessions/{args.session}/messages" + suffix,
                                json={"text": args.text, "message_id": mid, "mode": args.mode,
                                      "depends_on": args.depends_on, "max_reworks": args.max_reworks,
                                      **({"team_models": routing} if routing else {}),
                                      **({"python_repair": True} if args.python_repair else {}),
                                      **({"self_manage": True} if args.self_manage else {}),
                                      **reviews,
                                      **({"test_profile": args.test_profile} if args.test_profile else {}),
                                      **({"role_or_model": args.model} if args.model else {})})
        elif args.command in ("index", "tree", "file", "symbols", "context", "lsp"):
            params = {"run_id": args.run, "path": getattr(args, "path", None), "q": getattr(args, "query", None)}
            if args.command in ("lsp", "file"):
                params.update(line=args.line, column=getattr(args, "column", None))
            response = cli.get("project/" + args.command, params={k: v for k, v in params.items() if v is not None})
        elif args.command in ("pause", "publish", "discard", "cancel"):
            payload = {"after_step": args.after_step} if getattr(args, "after_step", None) is not None else {}
            response = cli.post(f"runs/{args.run}/{args.command}", json=payload)
        elif args.command in ("isolation", "recovery"):
            response = cli.get(f"runs/{args.run}/{args.command}")
        elif args.command == "tests":
            response = cli.post("tests", json={"profile": args.profile})
        elif args.command == "rollback":
            response = cli.post(f"changes/{args.change}/rollback", json={})
        elif args.command == "export":
            fmt = "jsonl" if args.jsonl else "markdown"
            response = cli.get(f"sessions/{args.session}/export", params={"format": fmt})
            response.raise_for_status()
            with args.output.open("x", encoding="utf-8", newline="\n") as f:
                f.write(response.json()[fmt])
            print(args.output)
            return
        elif args.command in ("git-status", "git-diff", "changes", "models", "usage"):
            response = cli.get(args.command.replace("-", "/"))
        elif args.command in ("jobs", "tools", "skills", "workspace", "sessions", "test-profiles"):
            response = cli.get(args.command)
        elif args.command == "history":
            response = cli.get(f"sessions/{args.session}/runs")
        elif args.command == "watch":
            with cli.stream("GET", f"runs/{args.run}/stream", params={"after": args.after}) as stream:
                stream.raise_for_status()
                for line in stream.iter_lines():
                    if line.startswith("data: "):
                        print(line[6:], flush=True)
            return
        elif args.command == "job-logs":
            response = cli.get(f"jobs/{args.job_id}/logs",
                               params={"stream": args.stream, "offset": args.offset})
        elif args.command == "job":
            response = cli.get(f"jobs/{args.job_id}")
        elif args.command == "mcp-reload":
            response = cli.post("mcp/reload")
        elif args.command == "compact":
            response = cli.post(f"sessions/{args.session}/compact")
        else:
            path = f"runs/{args.run}"
            if args.command == "decide":
                response = cli.post(f"{path}/approvals/{args.operation}" + suffix,
                                    json={"fingerprint": args.fingerprint, "allow": args.vote == "allow"})
            elif args.command == "resume":
                response = cli.post(path + "/resume" + suffix,
                                    json={"checkpoint_seq": args.checkpoint_seq, "verify_receipt": args.verify_receipt})
            elif args.command == "close":
                response = cli.post(path + "/close", json={"note": args.note})
            else:
                response = cli.get(path + (f"/events?after={args.after}" if args.command == "events" else ""))
        print(json.dumps(response.json(), indent=2, ensure_ascii=False))
        if response.is_error or args.command == "joint" and response.json().get("valid") is False:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
