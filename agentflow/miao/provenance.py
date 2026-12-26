"""Link a recorded failing assertion to reviewed changes. Never import project code."""
import ast
import re

from . import quality
from .store import Conflict


def assertion(source, line):
    """Resolve direct imports referenced in the condition, excluding assertion messages."""
    tree = ast.parse(source)
    imports, direct = {}, set()
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module and not node.level:
            path = node.module.replace(".", "/") + ".py"
            for name in node.names:
                direct.add(name)
                alias = name.asname or name.name
                imports[alias] = None if alias in imports else (path, name.name)
    for node in ast.walk(tree):
        if isinstance(node, ast.Assert):
            conditions = [node.test]
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
              and node.func.attr in ("assertEqual", "assertNotEqual", "assertTrue", "assertFalse")):
            conditions = node.args[:2 if node.func.attr.endswith("Equal") else 1]
        else:
            continue
        if node.lineno <= line <= node.end_lineno:
            used = {n.id for arg in conditions for n in ast.walk(arg) if isinstance(n, ast.Name)}
            # A local binding can hide a global symbol. Do not infer through it.
            local = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
            for n in ast.walk(tree):
                if isinstance(n, ast.arg):
                    local.add(n.arg)
                elif isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                    local.add(n.name)
                elif isinstance(n, ast.alias) and n not in direct:
                    local.add(n.asname or n.name.split(".")[0])
            return {imports[k] for k in used - local if imports.get(k)}
    return set()


def definitions(source):
    """Ignore comments and formatting. Multiple definitions cannot identify a unique writer."""
    values = {}
    for node in ast.parse(source).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            name = node.name
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if len(targets) != 1 or not isinstance(targets[0], ast.Name):
                continue
            name = targets[0].id
        else:
            continue
        values[name] = ast.dump(node) if name not in values else None
    return values


def trace(isolation, gid, rid, log, failed_files, sources):
    """Use the tested snapshot and only the files with receipts, never a path supplied by a log."""
    case = re.search(r"^FAIL: (\w+) \(([^)\n]+)\)", log, re.M)
    if not case:
        return
    work = isolation.workspace(rid)
    frame = re.search(r'^ *File "([^"]+)", line (\d+), in ' + re.escape(case[1]) + r"\s*$",
                      log[case.end():], re.M)
    if not frame:
        return
    _, meta = isolation._manifest(rid)
    target = next((p for p in meta["files"] if (work / p).as_posix() == frame[1].replace("\\", "/")), None)
    if not target or target in failed_files:
        return
    test = isolation.baseline(gid, target)
    if not test or test != isolation.baseline(rid, target):
        return
    isolation.verify(rid, failed_files)
    refs = assertion(test, int(frame[2]))
    if not refs:
        return
    paths = {p for p, _ in refs}
    edited = {e["path"]: e["new"] for e in isolation.edits(rid, failed_files)} if paths.intersection(failed_files) else {}
    candidates = {}
    for task, run, files in sources:
        if not paths.intersection(files) or target in files or isolation.baseline(run, target) != test:
            continue
        isolation.verify(run, files)
        for edit in isolation.edits(run, files):
            path = edit["path"]
            if path not in paths:
                continue
            old = definitions(edit["old"])
            new = definitions(edit["new"])
            actual = definitions(edited[path] if path in edited else isolation.baseline(rid, path) or b"")
            for file, symbol in refs:
                if (file == path and new.get(symbol) and old.get(symbol)
                        and actual.get(symbol) == old[symbol] and old[symbol] != new[symbol]):
                    candidates.setdefault((path, symbol), []).append({
                        "task": task, "path": path, "symbol": symbol, "sha256": files[path]})
    if any(len(rows) != 1 for rows in candidates.values()):
        raise Conflict("失败断言对应多个已通过的来源，无法唯一确定依赖，请人工确认")
    if candidates:
        links = [candidates[k][0] for k in sorted(candidates)]
        return {"test": case[2], "test_path": target, "inputs": links}


def minimal(links, ancestry):
    """A selected descendant also carries the changes of all its predecessors."""
    supplied = {row["task"] for row in links}
    covered = set().union(*(ancestry[key] for key in supplied))
    return [key for key in ancestry if key in supplied - covered]


def summary(proof):
    links = "、".join(f"{v['task']} 提供的 {v['path']} · {v['symbol']}" for v in proof["inputs"])
    return f"{proof['test']} 的失败断言引用了已通过成员 {links}，原任务未继承该成果。"


def verification(store, action, tasks):
    """Rebuild the outcome from the original decision and the replacement receipts, even after restart."""
    proof = action["proof"]
    expected = action["children"] or [action["task"]]
    result = {"revision": action["revision"], "task": action["task"], "expected": expected, "checked": [],
              "status": "unresolved", "reason": action["reason"], **proof}
    if not proof["inputs"]:
        return result
    inputs = {row["path"]: row["sha256"] for row in proof["inputs"]}
    for key in expected:
        task = tasks.get(key)
        if not task or task["state"] in ("unknown", "blocked", "cancelled"):
            return result | {"reason": "接手任务已变化或未取得完整回执，无法核验。"}
        if not task["run_id"] or task["state"] != "completed":
            continue
        rid = task["run_id"]
        context = store.last(rid, "parallel_context") or {}
        if context.get("recovery_revision") != action["revision"]:
            return result | {"reason": "原接手任务已被替换，不能借用新回执。"}
        if (proof["test_path"] in task["files"] or proof["test_path"] in context.get("files", [])
                or inputs.keys() & set(task["files"]) or context.get("recovery_inputs") != inputs):
            return result | {"reason": "测试或输入文件已变化，无法按原版本核验。"}
        test = store.last(rid, "test_result") or {}
        if test.get("scope") != "full" or not quality.passed(test) or task["verdict"] != "pass":
            if (task["analysis"] or {}).get("cause", {}).get("key") == proof["cause_key"]:
                return result | {"status": "contradicted", "reason": "继承前置成果后仍发生同类失败，需重新诊断。"}
            return result | {"reason": "接手任务缺少通过的全量测试或复核，无法核验。"}
        result["checked"].append(key)
    if expected == result["checked"]:
        return result | {"status": "verified", "reason": summary(proof) + "接手成员全量测试与复核通过。"}
    return result | {"status": "pending", "reason": summary(proof) + "等待接手成员完成全量测试和复核。"}
