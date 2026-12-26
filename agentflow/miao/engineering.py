"""Joint delivery of an interface and its callers in an isolated worktree."""
import ast
import asyncio
from collections import Counter, defaultdict, deque
import inspect
import re

from . import coding, test_profiles
from .engineering_arity import inspect_arity
from .guard_changes import comparisons


MAX_REPAIRS = 2
PLAN = ("把同一接口的实现、调用方和必要的关联变更视作一个不可拆分的交付项。"
        "只输出一行 EDIT，列明要修改的接口、调用方和必须保留的行为。若用户只要求分析则输出 ANALYZE。")
WORK = ("此项按完整工程交付。改动接口前用 symbol_lookup 查询调用方并核对参数名、默认值和返回值。"
        "默认将接口和受影响的调用方在同一批 edit_files 中提交。用户明确要求分批时，按指定顺序分批提交。"
        "不要修改无关文件或放宽测试。")
REPAIR = ("刚才的编辑已写入副本，工程检查未通过。根据最新诊断和实际文件，"
          "只修复剩余错误。用 read_file 重读出错位置，保留已正确的编辑，随后调用 edit_files。"
          "若定位到测试断言，沿调用链查找实现，不要放宽测试。不要重复上一批修改。若修复需要超出用户范围则说明阻碍。")


def initial():
    return {"state": "planning", "files": [], "compiled": [], "interfaces": [], "callers": [], "tests": [],
            "findings": [], "repairs": 0, "full_passed": False}


def signature(fn):
    """Build a binding model without evaluating defaults, annotations or project code."""
    args, param = fn.args, inspect.Parameter
    optional = len(args.posonlyargs) + len(args.args) - len(args.defaults)
    items = []
    for i, arg in enumerate([*args.posonlyargs, *args.args]):
        kind = param.POSITIONAL_ONLY if i < len(args.posonlyargs) else param.POSITIONAL_OR_KEYWORD
        items.append(param(arg.arg, kind, default=param.empty if i < optional else None))
    if args.vararg:
        items.append(param(args.vararg.arg, param.VAR_POSITIONAL))
    for arg, default in zip(args.kwonlyargs, args.kw_defaults):
        items.append(param(arg.arg, param.KEYWORD_ONLY, default=param.empty if default is None else None))
    if args.kwarg:
        items.append(param(args.kwarg.arg, param.VAR_KEYWORD))
    return inspect.Signature(items)


def definitions(tree):
    def functions(body):
        return (n for n in body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
    result = {fn.name: fn for fn in functions(tree.body)}
    for cls in tree.body:
        if isinstance(cls, ast.ClassDef):
            for fn in functions(cls.body):
                result[f"{cls.name}.{fn.name}"] = fn
    return result


def interface(fn, name):
    if not fn:
        return ""
    prefix = "async " if isinstance(fn, ast.AsyncFunctionDef) else ""
    if "." in name and fn.decorator_list:
        prefix = "@" + ast.unparse(fn.decorator_list[0]) + " " + prefix
    returns = " -> " + ast.unparse(fn.returns) if fn.returns else ""
    return f"{prefix}{name}({ast.unparse(fn.args)}){returns}"


def finding(path, line, source, message):
    return {"path": path, "line": line, "source": source, "message": message[:480]}


def module_exports(tree):
    """Recognize explicit imports and unambiguous aliases such as loads = decoder.loads."""
    imported = {a.asname or a.name for n in tree.body
                if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    writes = Counter(n.id for n in scope_nodes(tree.body)
                     if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)))
    aliases = defaultdict(list)
    for stmt in tree.body:
        if (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name)
                and isinstance(stmt.value, (ast.Name, ast.Attribute))):
            name = stmt.targets[0].id
            if writes[name] == 1:
                aliases[ast.unparse(stmt.value)].append(name)
    return imported - writes.keys(), aliases


def resolve_exports(index, trees, changes, callers):
    """Propagate changed bindings through explicit top-level imports, including package facades."""
    targets = defaultdict(dict)
    for key in changes:
        targets[key[0]][key[1]] = key
    queue = deque(changes)
    imports = {}
    while queue:
        path, name = queue.popleft()
        head, _, tail = name.partition(".")
        for dep in sorted(index.inbound[path]):
            if dep not in imports:
                if dep not in trees:
                    trees[dep] = ast.parse("\n".join(index.files[dep].lines))
                imports[dep] = module_exports(trees[dep])
            visible, aliases = imports[dep]
            for local, (module, imported) in index.python_aliases[dep].items():
                if module != path or local not in visible or imported and imported != head:
                    continue
                alias = (local + "." + (tail if imported else name)).rstrip(".")
                if alias in targets[dep]:
                    continue
                targets[dep][alias] = targets[path][name]
                callers.add(dep)
                if imported:  # A bare module import can grow a cycle of dotted prefixes.
                    queue.append((dep, alias))
                for public in aliases.get(alias, ()):
                    if public not in targets[dep]:
                        targets[dep][public] = targets[path][name]
                        queue.append((dep, public))
    return targets


def scope_nodes(body):
    todo = list(reversed(body))
    while todo:
        n = todo.pop()
        yield n
        if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda,
                              ast.GeneratorExp, ast.ListComp, ast.SetComp, ast.DictComp)):
            todo.extend(reversed(list(ast.iter_child_nodes(n))))


def scope_calls(body, outer, fn=None, cls=""):
    """Resolve only simple receivers, excluding local shadows and reassignments."""
    names = outer.copy()
    assigned = Counter()
    instances = {}
    if fn:
        args = fn.args
        positional = args.posonlyargs + args.args
        for arg in (*positional, *args.kwonlyargs, args.vararg, args.kwarg):
            if arg:
                annotation = arg.annotation
                names[arg.arg] = (ast.unparse(annotation), True) if isinstance(annotation, (ast.Name, ast.Attribute)) else None
        if cls and positional and tuple(map(ast.unparse, fn.decorator_list)) in ((), ("classmethod",)):
            names[positional[0].arg] = (cls, not fn.decorator_list)
    nodes = list(scope_nodes(body))
    for n in nodes:
        if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            assigned[n.id] += 1
        if isinstance(n, (ast.Assign, ast.AnnAssign)) and isinstance(n.value, ast.Call):
            dest = n.targets if isinstance(n, ast.Assign) else [n.target]
            if len(dest) == 1 and isinstance(dest[0], ast.Name):
                instances[dest[0].id] = ast.unparse(n.value.func)
        if fn and isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names[n.name] = None
        if fn and isinstance(n, (ast.Import, ast.ImportFrom)):
            for alias in n.names:
                names[alias.asname or alias.name.split(".")[0]] = None
    for name, count in assigned.items():
        obj = instances.get(name)
        names[name] = (obj, True) if count == 1 and obj and obj.partition(".")[0] not in names else None
    for n in nodes:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield from scope_calls(n.body, names, n, cls)
        elif isinstance(n, ast.ClassDef):
            yield from scope_calls(n.body, names, cls=n.name)
        elif isinstance(n, ast.Call) and isinstance(n.func, (ast.Name, ast.Attribute)):
            target = n.func
            if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Call):
                obj = ast.unparse(target.value.func)
                if obj.partition(".")[0] not in names:
                    yield n, f"{obj}.{target.attr}", True
                continue
            name = ast.unparse(target)
            head, _, attr = name.partition(".")
            if head not in names:
                yield n, name, False
            elif attr and names[head]:
                obj, bound = names[head]
                yield n, f"{obj}.{attr}", bound


def bind(fn, method, bound, call):
    implicit = method and (ast.unparse(fn.decorator_list[0]) == "classmethod" if fn.decorator_list else bound)
    count = len(call.args) + int(implicit)
    signature(fn).bind(*([None] * count), **{k.arg: None for k in call.keywords})


def check_calls(index, path, tree, changes, edited, targets):
    missing = set()
    for _, _, local, line in index.files[path].imports:
        if (key := targets.get(local)) and changes[key][1] is None:
            yield finding(path, line, "interface", f"{key[0]} 已移除导入的接口 {key[1]}")
            missing.add(local)
    for call, name, bound in scope_calls(tree.body, {}):
        key = targets.get(name)
        if not key and (key := targets.get(name + ".__init__")):
            bound = True
        if not key or name in missing:
            continue
        old, new = changes[key]
        method = "." in key[1]
        if new is None:
            if not method:
                yield finding(path, call.lineno, "interface", f"{key[0]} 已移除接口 {key[1]}")
            continue
        if any(isinstance(arg, ast.Starred) for arg in call.args) or any(k.arg is None for k in call.keywords):
            continue
        decorators = [tuple(map(ast.unparse, fn.decorator_list)) for fn in (new, old) if fn and fn.decorator_list]
        if decorators and (not method or any(d not in (("classmethod",), ("staticmethod",)) for d in decorators)):
            continue
        try:
            bind(new, method, bound, call)
        except TypeError as exc:
            if old and path not in edited:
                try:
                    bind(old, method, bound, call)
                except (TypeError, ValueError):
                    continue
            message = f"{key[0]} {interface(new, key[1])} 与调用 {ast.unparse(call.func)} 不匹配 · {exc}"
            yield finding(path, call.lineno, "interface", message)


def inspect_batch(baseline, index, paths, profile):
    """Inspect cumulative edits and direct callers, with the original snapshot as reference."""
    with baseline.lock, index.lock:
        baseline.refresh()
        index.refresh()
        callers = {other for path in paths for other in index.inbound[path] if other != path}
        changes, compiled, trees, findings, guards = {}, [], {}, [], []
        for path in sorted(paths):
            if len(guards) < 8 and path in baseline.files and path in index.files:
                for row in comparisons(path, baseline.files[path].lines, index.files[path].lines):
                    guards.append(row)
                    if len(guards) == 8:
                        break
            if not path.endswith(".py"):
                continue
            src = index.files.get(path) or index.invalid.get(path)
            if not src:
                findings.append(finding(path, 1, "compile", "已登记的文件不在可检查源码范围内"))
                continue
            try:
                text = "\n".join(src.lines)
                compile(text, path, "exec", dont_inherit=True)
                tree = trees[path] = ast.parse(text)
            except (SyntaxError, RecursionError) as exc:
                findings.append(finding(path, getattr(exc, "lineno", 1) or 1, "compile", str(exc)))
                continue
            compiled.append(path)
            before = baseline.files.get(path)
            old = definitions(ast.parse("\n".join(before.lines))) if before else {}
            new = definitions(tree)
            exported = {s.qualified for s in src.symbols} | {a for _, _, a, _ in src.imports}
            for name in sorted(old.keys() | new.keys()):
                if name not in new and name in exported:
                    continue  # A replacement binding, such as an alias, can still be valid.
                if interface(old.get(name), name) != interface(new.get(name), name):
                    changes[path, name] = old.get(name), new.get(name)
        if changes:
            targets = resolve_exports(index, trees, changes, callers)
            for path, bindings in sorted(targets.items()):
                findings.extend(check_calls(index, path, trees[path], changes, paths, bindings))
        interfaces = [{"path": p, "symbol": name,
                       "before": interface(old, name)[:240], "after": interface(new, name)[:240]}
                      for (p, name), (old, new) in changes.items()]
        old_branches = []
        inspect_arity(baseline, index, paths, callers, interfaces, findings, old_branches)
        related = [] if findings else index.related_tests(paths, limit=80)
        selected = None if findings else coding.select_test(index, profile, paths, related=related)
        return {"files": sorted(paths), "compiled": compiled, "interfaces": interfaces[:40],
                "tests": sorted({t["path"] for t in related}),
                **({"comparisons": guards} if guards else {}),
                **({"removed_branches": old_branches} if old_branches else {}),
                "callers": sorted(callers)[:100], "findings": findings[:12]}, selected


def fail(report, findings):
    retry = report["repairs"] < MAX_REPAIRS
    return report | {"state": "repair" if retry else "blocked", "findings": findings, "full_passed": False,
                     "repairs": report["repairs"] + int(retry), "reminded": False}


async def after_edit(spaces, rid, report, change):
    """Record the gate and queue tests atomically. A restart can safely redo the read-only check."""
    store = spaces.store
    root = spaces.root(rid)
    profile = store.profile(rid)
    result, selected = await asyncio.to_thread(inspect_batch, spaces.index(root.parent / "base"),
                                               spaces.index(root), set(store.allowed_files(rid)), profile)
    if store.run(rid)["state"] != "ready" or store.last(rid, "cancel_requested"):
        return
    report = report | result | {"change_id": change["change_id"], "full_passed": False, "state": "editing"}
    report.pop("job_id", None)
    if result["findings"]:
        report = fail(report, result["findings"])
    with store.db:
        store.event(rid, "engineering", report)
        if not report["findings"]:
            store.plan(rid, selected or test_profiles.action(profile))


def test_diagnostic(result, paths):
    """Extract a project location from a test or compiler receipt, never from model text."""
    log = "\n".join(result.get(k) or "" for k in ("stdout_tail", "stderr_tail")).replace("\\", "/")
    locations = re.findall(r'(?:File "([^"]+)", line (\d{1,8})|([\w./-]+)\s*[:(](\d{1,8})[:,])', log)
    ordered = sorted(paths, key=len, reverse=True)
    for file, line, alias, pos in reversed(locations):
        for path in ordered:
            if (file or alias) == path or (file or alias).endswith("/" + path):
                return finding(path, int(line or pos), "test", log.strip()[-480:])
    return finding("", 0, "test", log.strip()[-480:] or result.get("state", "检查失败"))


def record_test(store, rid, report, outcome, targets):
    if outcome["status"] == "ok":
        if not targets:
            store.event(rid, "engineering", report | {
                "full_passed": True, "job_id": store.last(rid, "test_result")["job_id"]})
    else:
        result = outcome.get("result") or {}
        if result.get("state") == "failed" and outcome.get("error") == "tests_failed":
            issue = test_diagnostic(result, report["files"] + report["callers"] + report["tests"])
            report = fail(report, [issue])
        else:
            report = report | {"state": "blocked"}
        store.event(rid, "engineering", report)


def verified(store, rid, report, preview):
    test = store.last(rid, "test_result") or {}
    return (report["full_passed"] and not report["findings"] and test.get("scope") == "full"
            and test.get("state") == "succeeded" and not test.get("error") and test.get("exit_code") == 0
            and report.get("job_id") == test.get("job_id")
            and report.get("change_id") == (store.last(rid, "isolated_change") or {}).get("change_id")
            and bool(preview["files"]) and all(f["eligible"] for f in preview["files"])
            and not any(f["path"] in report["files"] for f in preview["skipped"]))
