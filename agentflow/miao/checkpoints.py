"""Execution checkpoints are projections of committed events, independent of chat compaction."""
import asyncio
import json

from . import coding, test_profiles
from .store import Conflict, fingerprint


def _progress(plan):
    current = next((step for step in plan if step["state"] == "active"), {})
    return {"step_id": current.get("id"), "title": current.get("title", ""),
            "completed": sum(step["state"] == "completed" for step in plan), "total": len(plan)}


def _action(store, rid, state, active):
    if active:
        return "active", "正在执行"
    if state in ("paused", "ready"):
        return "resume", "已暂停，核验副本后继续" if state == "paused" else "服务重启，等待继续"
    if state == "waiting":
        return "approval", "等待原操作审批"
    if state == "unknown":
        op = store.pending(rid)
        if (op and op["state"] == "unknown" and not store.last(rid, "cancel_requested")
                and json.loads(op["body"])["name"] in ("edit_files", "bg_start")
                and (store.last(rid, "uncertain") or {}).get("reason") != "compensation_failed"):
            return "restore", "操作已派发，需核对原始回执"
        return "reconcile", "结果未知，需核对原请求"
    return "inspect", "查看运行详情"


def _cursor(store, rid):
    return store.db.execute("SELECT seq,at FROM events WHERE run_id=? ORDER BY seq DESC LIMIT 1",
                            (rid,)).fetchone()


def snapshot(dispatch, rid):
    store = dispatch.store
    run = store.run(rid)
    group = store.last(rid, "parallel") or {}
    action, reason = _action(store, rid, run["state"], rid in dispatch.tasks)
    return {"run_id": rid, "session": run["session"], "state": run["state"], **_cursor(store, rid),
            **_progress(store.last(rid, "plan") or []), "action": action, "reason": reason,
            "files": len(store.allowed_files(rid)), "steps": run["steps"],
            "group_id": group.get("id"), "task": group.get("task")}


def recent(dispatch):
    rows = dispatch.store.db.execute("""SELECT id FROM runs WHERE state NOT IN ('completed','blocked','cancelled')
        AND EXISTS (SELECT 1 FROM events WHERE run_id=runs.id AND kind='isolated_requested')
        ORDER BY (SELECT max(seq) FROM events WHERE run_id=runs.id) DESC LIMIT 50""")
    return {"items": [snapshot(dispatch, row[0]) for row in rows]}


def detail(dispatch, rid):
    store = dispatch.store
    if store.mode(rid) != "isolated":
        raise Conflict("execution checkpoints require an isolated run")
    rows = store.db.execute("""SELECT seq,at,kind,body FROM events WHERE run_id=? AND
        kind IN ('plan','request','state','isolated_change','review_vote','test_result','restored','approval')
        ORDER BY seq""", (rid,))
    history, files, steps, plan = [], set(), 0, []
    for seq, at, kind, body in rows:
        finished = None
        if kind == "request":
            steps += 1
            continue
        if kind == "state":
            kind = {"unknown": "interrupted", "paused": "paused", "completed": "finished",
                    "blocked": "finished", "cancelled": "finished"}.get(json.loads(body))
            if not kind:
                continue
        elif kind == "plan":
            previous = _progress(plan)["step_id"]
            plan = json.loads(body)
            finished = next((s for s in plan if s["id"] == previous and s["state"] == "completed"), None)
            if finished:
                kind = "milestone"
        elif kind == "isolated_change":
            files.update(f["path"] for f in json.loads(body)["files"])
            kind = "edit"
        elif kind == "test_result":
            kind = "test"
        progress = _progress(plan)
        if finished:
            progress.update(step_id=finished["id"], title=finished["title"])
        history.append({"seq": seq, "at": at, "kind": kind, **progress, "files": len(files), "steps": steps})
    return {"current": snapshot(dispatch, rid), "history": history[::-1]}


async def _receipt(engine, rid, allowed):
    store = engine.store
    op = store.pending(rid)
    oid = op["id"]
    call = json.loads(op["body"])
    approval = store.last(rid, "approval") or {}
    if (op["fingerprint"] != fingerprint(store.scope, rid, oid, call)
            or approval.get("operation_id") != oid or not approval.get("allowed")
            or store.last(rid, "dispatched") != {"operation_id": oid, "name": call["name"]}):
        raise Conflict("operation or approval changed")
    bound = call.pop("binding", None)
    if call["name"] == "edit_files":
        result = await engine.spaces.reconcile(rid)
        if result["state"] != "after" or not result["applied"] or result["rolled_back"]:
            raise Conflict("cannot confirm applied edit")
        files = [{k: f[k] for k in ("path", "sha256", "before_sha256", "bytes")} for f in result["files"]]
        allowed.update({f["path"]: f["sha256"] for f in files})
        outcome = {"status": "ok", "result": {"change_id": oid, "files": files}}
    else:
        profile = store.profile(rid)
        targets = call["arguments"].get("targets")
        expected = test_profiles.targeted(profile, targets) if targets else test_profiles.action(profile)
        if not expected or expected["binding"] != bound or call["arguments"] != expected["arguments"]:
            raise Conflict("test profile changed")
        response = await engine.spaces.status(rid, oid)
        item = response.get("result", {})
        code = item.get("exit_code")
        if (response["status"] != "ok" or item.get("job_id") != oid or item.get("profile") != profile
                or item.get("targets") != targets or type(code) is not int
                or item.get("state") != ("succeeded" if code == 0 else "failed")):
            raise Conflict("no matching terminal test receipt")
        outcome = coding.test_outcome(profile, response)
    return op, call, outcome, bound


async def prepare(dispatch, rid, seq=None, verify_receipt=False, *, approval=False):
    store = dispatch.store
    run = store.run(rid)
    if store.mode(rid) != "isolated":
        if seq is not None or verify_receipt:
            raise Conflict("checkpoint requires an isolated run")
        return
    before = _cursor(store, rid)["seq"]
    if rid in dispatch.tasks or seq is not None and seq != before:
        raise Conflict("active run or stale checkpoint")
    action, _ = _action(store, rid, run["state"], False)
    if verify_receipt:
        if action != "restore" or seq is None:
            raise Conflict("current interrupted checkpoint required")
    elif not approval and action != "resume":
        if seq is not None:
            raise Conflict("checkpoint cannot be resumed")
        return  # Legacy /resume can query an uncertain gateway request.
    allowed = store.allowed_files(rid)
    try:
        receipt = await _receipt(dispatch.engine, rid, allowed) if verify_receipt else None
        if store.last(rid, "isolation"):
            await asyncio.to_thread(dispatch.engine.spaces.isolated.verify, rid, allowed)
    except OSError as exc:
        raise Conflict("checkpoint workspace unavailable") from exc
    if dispatch.closing or rid in dispatch.tasks or before != _cursor(store, rid)["seq"]:
        raise Conflict("checkpoint changed during verification")
    if approval:
        return
    with store.db:
        if receipt:
            dispatch.engine.record_outcome(*receipt)
        store.event(rid, "restored", {"checkpoint_seq": before, "operation_id": receipt[0]["id"] if receipt else None})
