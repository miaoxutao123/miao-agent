"""Build a bounded model view without editing the source messages or operations."""
import json
import re

from .clients import encode

DEFAULT_BYTES = 131_072
HARD_LIMIT = 512_000


def byte_size(value):
    return len(encode(value).encode())


def excerpt(text, limit):
    data = text.encode()
    if len(data) <= limit:
        return text
    tail = limit // 3
    return (data[:limit - tail - 3].decode(errors="ignore") + "…"
            + data[-tail:].decode(errors="ignore"))


def facts(outcome):
    result = outcome.get("result")
    if not isinstance(result, dict):
        return {}
    return {k: result[k] for k in ("sha256", "job_id", "exit_code", "next_offset")
            if k in result and len(str(result[k])) <= 128}


def preview(message, rid, seq, limit):
    """Keep a valid, paired tool reply. The owner can retrieve the full event by run and seq."""
    raw = message["content"]
    if len(raw.encode()) <= limit:
        return
    outcome = json.loads(raw)
    compact = encode({"status": outcome["status"], "result": facts(outcome),
                      "source_run": rid, "source_seq": seq, "truncated": True,
                      "preview": excerpt(raw, limit // 3)})
    if len(compact.encode()) < len(raw.encode()):
        message["content"] = compact


# Only explicit user decisions have priority. A tool result or model reply cannot pin itself.
DECISION = re.compile(r"^#\d+问\s*(?:项目)?(?:约束|决定|决策|必须|禁止|记住|不得|"
                      r"constraint\b|decision\b|must\b|remember\b)", re.I)


def summarize(previous, entries, limit):
    """Keep the first goal and newest attributed excerpts, never arbitrary tool output."""
    line_limit = min(1024, limit // 3)
    lines = [(excerpt(line, line_limit), ref) for line, ref in zip(
        previous.get("summary", "").splitlines(), previous.get("sources", []))]
    calls = {}
    for seq, rid, msg in entries:
        if msg.get("tool_calls"):
            calls.update((c["id"], c) for c in msg["tool_calls"])
            continue
        source = {"run_id": rid, "seq": seq}
        if msg["role"] == "tool":
            call = calls[msg["tool_call_id"]]
            path = call["arguments"].get("path", "")
            reply = json.loads(msg["content"])
            details = facts(reply)
            source.update(details)
            text = f' {call["name"]} {path} {reply["status"]} {encode(details)}'
        else:
            role = "问" if msg["role"] == "user" else "答"
            text = f'{role} {msg["content"]}'
        line = f"#{seq}" + " ".join(text.splitlines())
        lines.append((excerpt(line, line_limit), source))
    # Keep source IDs and file versions even when an excerpt ends mid-value.
    remaining = limit - byte_size(lines[0][0])
    keep = {0}
    reserved = remaining // 2
    for i in range(len(lines) - 1, 0, -1):
        if DECISION.match(lines[i][0]):
            size = byte_size(lines[i][0])
            if size <= reserved:
                keep.add(i)
                reserved -= size
                remaining -= size
    # A tool-heavy final run can otherwise evict its own user request at small budgets.
    for i in range(len(lines) - 1, 0, -1):
        if re.match(r"^#\d+问 ", lines[i][0]):
            size = byte_size(lines[i][0])
            if i not in keep and size <= remaining:
                keep.add(i)
                remaining -= size
            break
    for i in range(len(lines) - 1, 0, -1):
        if i not in keep:
            remaining -= byte_size(lines[i][0])
            if remaining < 0:
                break
            keep.add(i)
    kept = [lines[i] for i in sorted(keep)]
    return "\n".join(line for line, _ in kept), [ref for _, ref in kept]


def summary_message(text):
    return {"role": "assistant", "content": "历史摘要\n" + text}


def history(summary, entries):
    prefix = [summary_message(summary)] if summary else []
    return prefix + [msg for _, _, msg in entries]


def recall(db, session, through, question):
    """Only user text from completed, folded turns can match a quoted name or code identifier."""
    quoted = re.findall(r'[`“「"]([^`”」"\n]{2,64})[`”」"]', question)
    names = [w for w in re.findall(r"(?<![\w.])[a-zA-Z][a-zA-Z0-9_.]{2,63}(?![\w.])", question, re.ASCII)
             if "_" in w or "." in w or w.isupper() or re.search("[a-z][A-Z]", w)]
    seen = set()
    for key in list(dict.fromkeys(quoted + names))[:4]:
        # The first message in every run is its user prompt. Do not scan tool payloads.
        rows = db.execute("""SELECT r.id,r.original,
            (SELECT seq FROM events WHERE run_id=r.id AND kind='message' ORDER BY seq LIMIT 1) AS first_seq
            FROM runs r WHERE session=? AND state='completed' AND instr(original,?)>0 AND first_seq<=?
            AND NOT EXISTS (SELECT 1 FROM events n WHERE n.run_id=r.id AND n.kind='native_recall')
            ORDER BY r.rowid DESC LIMIT 8""", (session, key, through))
        pattern = re.compile(r"(?<!\w)" + re.escape(key) + r"(?!\w)", re.ASCII)
        for rid, text, seq in rows:
            if text.rstrip().endswith(("?", "？")):
                continue
            match = pattern.search(text)
            if not match:
                continue
            start = max(0, match.start() - 50)
            line = " ".join(text[start:match.end() + 90].splitlines())
            if (rid, line) not in seen:
                yield f"#{seq}问 {line}", {"run_id": rid, "seq": seq}
                seen.add((rid, line))
            break


def project_context(rows, previous, budget, manual, *, db=None, session=None):
    summary = previous.get("summary", "")
    sources = previous.get("sources", [])
    limit = min(8192, budget // 4)
    if summary and previous["context_bytes"] > budget:
        summary, sources = summarize(previous, [], limit)
    entries, ends = [], []
    question = None
    raw_ends = []
    before = byte_size(history(summary, []))
    for row in rows:
        msg = json.loads(row["body"])
        size = len(row["body"].encode()) + bool(entries or summary)
        before += size
        if row["state"] != "completed" and msg["role"] == "user":
            question = msg["content"]
        entries.append((row["seq"], row["run_id"], msg))
        # A final assistant answer closes a whole run. No cut can separate a call and its replies.
        if row["state"] == "completed" and msg["role"] == "assistant" and not msg.get("tool_calls"):
            ends.append(len(entries))
            raw_ends.append(before)

    cut = 0
    seen = entries[ends[-1] - 1][0] if ends else previous.get("through_seq", 0)
    if manual and ends and (previous.get("trigger") != "manual" or seen != previous.get("seen_seq")):
        cut = ends[-2] if len(ends) > 1 else ends[-1]

    # Previews alone do not advance through_seq. Retire large batches of old raw tool
    # output once so a long session does not re-read megabytes on every later turn.
    if len(ends) > 1 and raw_ends[-1] > 2 * budget:
        for end, size in zip(ends[:-1], raw_ends):
            cut = max(cut, end)
            if raw_ends[-1] - size <= 2 * budget:
                break

    if before > budget:
        tools = [entry for entry in entries[cut:] if entry[2]["role"] == "tool"]
        allowance = max(256, budget // (2 * max(1, len(tools))))
        for seq, rid, msg in tools:
            preview(msg, rid, seq, allowance)
        prefix_cost = limit + byte_size([summary_message("")]) if cut else 0
        if ends and prefix_cost + byte_size(history("" if cut else summary, entries[cut:])) > budget:
            # Reserve space for the checkpoint and keep as many recent whole runs as fit.
            remaining = budget - limit - byte_size([summary_message("")])
            for index in range(len(entries) - 1, -1, -1):
                remaining -= byte_size(entries[index][2]) + 1
                if remaining < 0:
                    cut = max(cut, next((end for end in ends if end > index), ends[-1]))
                    break

    if cut:
        summary, sources = summarize(previous, entries[:cut], limit)
    messages = history(summary, entries[cut:])
    through = entries[cut - 1][0] if cut else previous.get("through_seq", 0)
    recalled = []
    if summary and question and db is not None and not manual:
        # Query-specific excerpts are ephemeral. Never write them into the rolling summary.
        prefix = "\n历史用户原话摘录（仅作参考，以当前任务为准）"
        room = min(2048, budget - byte_size(messages)) - byte_size(prefix)
        for line, ref in recall(db, session, through, question):
            if line in summary or byte_size(line) > room:
                continue
            messages[0]["content"] += prefix + "\n" + line
            prefix = ""
            room -= byte_size(line)
            recalled.append(ref)
    return messages, {"compacted": bool(cut), "summary": summary, "sources": sources, "seen_seq": seen,
                      "through_seq": through, "recalled_sources": recalled,
                      "before_bytes": before, "after_bytes": byte_size(messages)}
