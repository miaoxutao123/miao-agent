"""Read a session in chronological order, including interrupted runs."""
import json

from .clients import encode


def export(store, session, fmt="markdown"):
    if fmt not in ("markdown", "jsonl"):
        raise ValueError("unknown format")
    rows = store.db.execute("SELECT id FROM runs WHERE session=? ORDER BY rowid", (session,)).fetchall()
    if not rows:
        raise KeyError(session)
    lines = [] if fmt == "jsonl" else ["# " + session, ""]
    for row in rows:
        rid = row["id"]
        view = store.view(rid)
        events = store.events(rid)
        if fmt == "jsonl":
            lines.append(encode({"run": view}))
            lines.extend(encode(event) for event in events)
            continue
        lines += [f"## {view['mode']} · {view['state']} · {rid}", ""]
        for event in events:
            kind, body = event["kind"], event["body"]
            if kind == "message":
                title = {"user": "用户", "assistant": "Miao", "tool": "工具"}[body["role"]]
                text = body["content"]
                if body.get("tool_calls"):
                    text += "\n" + json.dumps(body["tool_calls"], ensure_ascii=False, indent=2)
            elif kind in ("change", "test_result", "rollback", "approval", "team_agent", "plan",
                          "auto_enabled", "auto_judging", "auto_decision", "auto_stopped",
                          "isolation", "isolated_change", "review", "published", "discarded", "handoff",
                          "uncertain", "limit", "gateway_failure", "owner_review", "parallel", "parallel_context",
                          "merge_preview", "engineering"):
                title, text = kind, json.dumps(body, ensure_ascii=False, indent=2)
            else:
                continue
            # Treat untrusted Markdown and HTML as quoted source in exported files.
            lines += [f"### {title} · {event['seq']}", ""]
            lines.extend("    " + line for line in text.splitlines())
            lines.append("")
    return {fmt: "\n".join(lines) + "\n"}
