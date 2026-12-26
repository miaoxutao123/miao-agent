"""Resolve changed Go and TypeScript function calls without executing a toolchain."""
from collections import defaultdict
from itertools import islice
from dataclasses import dataclass
import re

from .guard_changes import removed_branches
from .project_index import GRAMMARS, Parser, family, module_files, module_key, value


@dataclass(frozen=True)
class Shape:
    text: str
    minimum: int
    maximum: int | None

    def accepts(self, count):
        return self.minimum <= count and (self.maximum is None or count <= self.maximum)


def shape(name, fn):
    params = fn.child_by_field_name("parameters")
    if not params:  # Single parameter arrow without parentheses.
        return Shape(f"{name}({value(fn.child_by_field_name('parameter'))})", 1, 1)
    minimum = count = 0
    rest = False
    for p in params.named_children:
        pattern = p.child_by_field_name("pattern")
        if p.type == "comment" or pattern and pattern.type == "this":
            continue
        if p.type == "variadic_parameter_declaration" or pattern and pattern.type == "rest_pattern":
            rest = True
            break
        count += max(1, len(p.children_by_field_name("name")))  # Go groups a, b int.
        if p.type != "optional_parameter" and not p.child_by_field_name("value"):
            minimum = count
    result = fn.child_by_field_name("result") or fn.child_by_field_name("return_type")
    text = name + value(params) + (" " if result and result.type != "type_annotation" else "") + value(result)
    return Shape(" ".join(text.split()), minimum, None if rest else count)


def functions(root):
    declarations, ambiguous = {}, set()
    for top in root.named_children:
        fn = top.child_by_field_name("declaration") or top
        if fn.type == "function_signature":
            ambiguous.add(value(fn.child_by_field_name("name")))
        if fn.type == "function_declaration":
            name = value(fn.child_by_field_name("name"))
            if name in declarations:
                ambiguous.add(name)
            if name:
                declarations[name] = shape(name, fn)
        elif fn.type in ("lexical_declaration", "variable_declaration"):
            for var in fn.named_children:
                name, expr = var.child_by_field_name("name"), var.child_by_field_name("value")
                if (name and name.type == "identifier" and expr and expr.type in ("arrow_function", "function_expression")
                        and not var.child_by_field_name("type")):
                    declarations[value(name)] = shape(value(name), expr)
    return {k: v for k, v in declarations.items() if k not in ambiguous}


def parse(src):
    return Parser(GRAMMARS[src.lang]).parse("\n".join(src.lines).encode()).root_node


FUNCTIONS = {"function_declaration", "method_declaration", "func_literal", "function_expression",
             "method_definition", "arrow_function"}


def calls(root):
    """Share scope sets so later declarations shadow earlier uses only inside that function."""
    sites = []
    todo = [(root, ())]
    while todo:
        node, scopes = todo.pop()
        field = node.child_by_field_name
        if scopes and node.type in ("variable_declarator", "function_declaration"):
            scopes[-1].add(value(field("name")))
        if node.type in FUNCTIONS:
            scopes = (*scopes, set())
        todo.extend((child, scopes) for child in reversed(node.named_children))
        if scopes and node.type in ("parameter_declaration", "variadic_parameter_declaration", "var_spec", "const_spec"):
            scopes[-1].update(map(value, node.children_by_field_name("name")))
        elif scopes and node.type == "short_var_declaration":
            scopes[-1].update(map(value, field("left").named_children))
        elif scopes and node.type in ("required_parameter", "optional_parameter"):
            scopes[-1].add(value(field("pattern")))
        elif node.type == "arrow_function":
            scopes[-1].add(value(field("parameter")))
        elif node.type == "call_expression":
            target, args = field("function"), field("arguments")
            if not target or not args or args.type not in ("argument_list", "arguments"):
                continue
            parts = [n for n in args.named_children if n.type != "comment"]
            if any(n.type in ("spread_element", "variadic_argument") for n in parts):
                continue
            if args.type == "argument_list" and len(parts) == 1 and parts[0].type == "call_expression":
                continue  # A sole Go call may supply several return values.
            sites.append((value(target), node.start_point.row + 1, len(parts), scopes))
    for name, line, arity, scopes in sites:
        if not any(name.partition(".")[0] in names for names in scopes):
            yield name, line, arity


def go_package(root):
    return next((value(n.named_children[0]) for n in root.named_children if n.type == "package_clause"), "")


def inspect_arity(baseline, index, paths, callers, interfaces, findings, old_branches=None):
    """Add only new, statically provable arity regressions to the ordinary repair queue."""
    changed, packages = defaultdict(dict), {}
    for path in sorted(paths):
        src = index.files.get(path)
        if not src or src.lang not in ("go", "ts", "tsx") or path.endswith(".d.ts"):
            continue
        after = parse(src)
        before = parse(baseline.files[path]) if path in baseline.files else None
        if after.has_error or before and before.has_error:
            continue  # The approved compiler/test profile handles unsupported syntax.
        if src.lang == "go":
            packages[path] = go_package(after)
            if before and old_branches is not None and len(old_branches) < 8:
                old_branches.extend(islice(removed_branches(path, before, after), 8 - len(old_branches)))
        old, new = functions(before) if before else {}, functions(after)
        for name in sorted(old.keys() | new.keys()):
            if old.get(name) == new.get(name):
                continue
            interfaces.append({"path": path, "symbol": name, "before": old[name].text[:240] if name in old else "",
                               "after": new[name].text[:240] if name in new else ""})
            if name in old and name in new:
                a, b = old[name], new[name]
                if (a.minimum, a.maximum) != (b.minimum, b.maximum):
                    changed[path][name] = (a, b)
    if not changed:
        return

    modules = defaultdict(set)
    for src in index.files.values():
        modules[family(src), module_key(src)].add(src.path)
    has_go = any(index.files[p].lang == "go" for p in changed)
    go_root = None
    if has_go and "go.mod" in index.manifests:
        config = {}
        index.documents((), manifests=config)
        match = re.search(r'^\s*module\s+"?([^"\s]+)', config.get("go.mod", ""), re.M)
        if match:
            go_root = match[1]

    for path, src in sorted(index.files.items()):
        if src.lang not in ("go", "ts", "tsx"):
            continue
        go = src.lang == "go"
        if (go and not has_go) or (not go and path not in callers and path not in changed):
            continue
        here = module_key(src)
        local_files = modules["go", here] if go else {path}
        targets = defaultdict(list)
        for dep in sorted(changed.keys() & local_files):
            for symbol, pair in changed[dep].items():
                targets[symbol].append((dep, pair))
        for module, imported, local, _ in src.imports:
            if not local or local in ("_", "."):
                continue
            if go and go_root:
                if module != go_root and not module.startswith(go_root + "/"):
                    continue
                deps = modules["go", module.removeprefix(go_root).lstrip("/")]
            else:
                deps = module_files(src, module, modules)
            if not go and len(deps) != 1:
                continue
            for dep in sorted(changed.keys() & set(deps)):
                for symbol, pair in changed[dep].items():
                    if go and not symbol[0].isupper():
                        continue
                    if imported and symbol != (index.files[dep].default if imported == "default" else imported):
                        continue
                    name = local if imported else f"{local}.{symbol}"
                    targets[name].append((dep, pair))
        if not targets:
            continue
        root = parse(src)
        if root.has_error:
            continue
        for name, line, count in calls(root):
            if len(targets.get(name, ())) != 1:
                continue
            dep, (old, new) = targets[name][0]
            if go and "." not in name and go_package(root) != packages[dep]:
                continue
            if dep != path:
                callers.add(path)
            if old.accepts(count) and not new.accepts(count):
                findings.append({"path": path, "line": line, "source": "interface",
                                 "message": f"{dep} {new.text} 与调用 {name} 不匹配 · 收到 {count} 个参数"[:480]})
