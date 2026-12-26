"""Owner-delegated approval of small, version-bound edits to one private copy."""
import asyncio
import re
import time

from . import coding, milestones
from .approval_signals import python_evidence
from .behavior_checks import owner_checks
from .go_approval import go_evidence
from .isolation import content, exclude, sha
from .project_index import PRIVATE_NAMES, SKIP
from .store import Conflict


SOURCE = {"py", "pyi", "js", "jsx", "mjs", "cjs", "ts", "tsx", "mts", "cts", "go", "rs", "md", "rst"}
MANUAL = PRIVATE_NAMES | SKIP | {
    "agents", "claude", "instructions", "skills", "scripts", "hooks", "ci", "deploy", "build",
    "setup", "install", "settings", "config", "conf", "conftest", "sitecustomize", "usercustomize",
    "test", "tests", "spec", "specs", "fixtures", "password", "key", "bin", "tools", "run", "bootstrap",
}


def ordinary(path):
    parts = path.casefold().split("/")
    name = parts[-1]
    if "." not in name or name.rsplit(".", 1)[1] not in SOURCE or name.startswith("test"):
        return False
    for part in parts:
        if not re.fullmatch(r"[\w-][\w. -]*", part) or part.endswith((".", " ")):
            return False
        if part in MANUAL or MANUAL.intersection(re.split(r"[_. -]", part)):
            return False
    return True


def owner_paths(mode, paths):
    if (mode != "smart" or not isinstance(paths, list) or not 1 <= len(paths) <= 3
            or not all(isinstance(p, str) and len(p) <= 512 and ordinary(p) for p in paths)
            or len(set(p.casefold() for p in paths)) != len(paths)):
        raise ValueError("Smart approval requires one to three distinct ordinary paths")
    return sorted(paths)


def current(isolated, rid, runner_root, edits, prior, snippets, task=""):
    sources = {}
    work = isolated.workspace(rid)
    for edit in edits:
        path = edit["path"]
        if runner_root != work or exclude(work, path):
            return False
        baseline = sha(isolated.baseline(rid, path))
        data = content(work, path)
        if baseline is None or not (edit["expected_sha256"] == (prior.get(path) or baseline) == sha(data)):
            return False
        if snippets is not None:
            # A tiny replacement such as "-" -> "+" needs its actual surrounding expression.
            text = data.decode("utf-8").replace("\r\n", "\n")
            old = edit["old"].replace("\r\n", "\n")
            start = text.find(old)
            if start < 0 or start != text.rfind(old):
                return False
            end = start + len(old)
            snippet = {"path": path, "old": edit["old"], "new": edit["new"],
                       "expected_sha256": edit["expected_sha256"],
                       "whole_context": start <= 220 and len(text)-end <= 220,
                       "prefix": text[max(0, start - 220):start], "suffix": text[end:end + 220]}
            if path.lower().endswith((".py", ".pyi")):
                after = text[:start] + edit["new"].replace("\r\n", "\n") + text[end:]
                snippet.update(python_evidence(text, after))
                first_line = text.count("\n", 0, start) + 1
                sources[path] = after, first_line, first_line + edit["new"].count("\n")
            elif path.lower().endswith('.go'):
                snippet.update(go_evidence(edit['old'], edit['new']))
            snippets.append(snippet)
    if snippets:
        owner_checks(task, sources, {s["path"]: s for s in snippets})
    return True


async def manual_reason(store, spaces, rid, call, snippets=None):
    """A model's proposed hash alone never counts as a successful file read."""
    if call["name"] != "edit_files":
        return "运行检查或其他操作需人工批准"
    if store.mode(rid) != "isolated" or store.last(rid, "parallel") or store.last(rid, "manual_action"):
        return "仅限独立隔离工作区"
    steps = store.last(rid, "plan")
    if not steps or milestones.active(steps).get("kind") != "edit":
        return "当前步骤没有明确的编辑计划"
    edits = call["arguments"]["edits"]
    paths = [e["path"] for e in edits]
    scope = store.last(rid, "auto_enabled").get("paths", [])
    if len(edits) != 1 and not scope:
        return "批量修改需人工批准"
    if scope and (len(set(paths)) != len(paths) or not set(paths).issubset(scope)):
        return "变更未限定在你指定的文件内，或同一文件出现多次"
    if not all(ordinary(p) for p in paths):
        return "路径超出普通源码和文档范围"
    parts = [e[k] for e in edits for k in ("old", "new")]
    if any(not p.strip() or "\0" in p for p in parts) or sum(len(p.encode()) for p in parts) > 4096:
        return "仅允许已有文件的小段替换，原文和新文合计最多 4096 字节"
    reads = coding.read_versions(store, rid)
    if any(reads.get(e["path"]) != e["expected_sha256"] for e in edits):
        return "缺少当前步骤的匹配读取版本"
    task = store.run(rid)["original"] if snippets is not None else ""
    try:
        if await asyncio.to_thread(current, spaces.isolated, rid, spaces.active[rid].root, edits,
                                   store.allowed_files(rid), snippets, task):
            return None
    except (OSError, UnicodeError, Conflict):
        pass
    return "无法核对隔离文件版本或唯一替换位置"


def claim(store, op, call, reason, judge=None):
    """Recheck after I/O. Debit and dispatch share the caller's SQLite transaction."""
    rid = op["run_id"]
    grant = store.auto(rid)
    reason = grant["reason"] or reason
    if not reason and grant["mode"] == "smart" and (not judge or judge["verdict"] != "allow"):
        reason = judge["reason"] if judge else "缺少本次本地监督结论"
    allowed = reason is None
    store.event(rid, "auto_decision", {
        "at": int(time.time()), "operation_id": op["id"], "fingerprint": op["fingerprint"],
        "name": call["name"], "paths": [e["path"] for e in call["arguments"].get("edits", [])],
        "allowed": allowed, "reason": reason or (judge["reason"] if judge else "隔离副本单文件小段替换，读取版本与当前文件一致"),
        **({"judge": judge} if judge else {}),
    })
    if allowed:
        store.event(rid, "approval", {"operation_id": op["id"], "allowed": True,
                                      "expired": False, "actor": grant["mode"]})
    return allowed
