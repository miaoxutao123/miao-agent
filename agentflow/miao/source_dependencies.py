"""Static calls between visible Python definitions. Never import a target module."""
import ast
from collections import defaultdict


def _scope(statements):
    """Walk the current lexical scope, excluding bodies of nested definitions."""
    for node in statements:
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda,
                                 ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            yield from _scope(ast.iter_child_nodes(node))


def _bindings(nodes, package, *, local=False):
    names = {}
    for node in nodes:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            base = []
            if isinstance(node, ast.ImportFrom):
                if node.level:
                    base = package[:len(package) - node.level + 1]
                    if node.level > len(package):
                        continue
                if node.module:
                    base = base + node.module.split(".")
            for alias in node.names:
                name = alias.name
                if isinstance(node, ast.Import) and not alias.asname:
                    name = name.split(".")[0]
                key = alias.asname or name
                target = ".".join(base + [name])
                names[key] = target if names.get(key, target) == target else None
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            names[node.id] = None
        elif local and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names[node.name] = None
    return names


def _target(func, bindings, module, owner):
    attrs = []
    while isinstance(func, ast.Attribute):
        attrs.append(func.attr)
        func = func.value
    if attrs and isinstance(func, ast.Call):
        # A statically named class construction such as Parser().parse().
        return ".".join([_target(func.func, bindings, module, owner), *reversed(attrs)])
    if not isinstance(func, ast.Name):
        return ""
    if owner and func.id in ("self", "cls") and attrs:
        root = owner
    else:
        root = bindings.get(func.id, module + "." + func.id)
    return ".".join([root, *reversed(attrs)]) if root else ""


def graph(files, sites):
    """Edges carry actual caller, callee and physical call line. Ambiguity stays unresolved."""
    modules = {}
    definitions = defaultdict(list)
    locations = {}
    sizes = {}
    for i, site in enumerate(sites):
        components = site.path.removeprefix("src/").removesuffix(".py").split("/")
        init = components[-1] == "__init__"
        if init:
            components.pop()
        module = ".".join(components)
        modules[site.path] = module, components if init else components[:-1]
        definitions[module + "." + site.name].append(i)
        locations[site.path, site.first] = i
    edges = []
    for path, (module, package) in modules.items():
        tree = ast.parse(files[path])
        lines = files[path].split("\n")
        globals_ = _bindings(_scope(tree.body), package)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            caller = locations.get((path, node.lineno))
            if caller is None:
                continue
            site = sites[caller]
            sizes[caller] = len("\n".join(lines[site.first-1:site.last]).encode())
            cls = site.name.rpartition(".")[0]
            owner = module + "." + cls if cls else ""
            nodes = list(_scope(node.body))
            bindings = globals_ | _bindings(nodes, package, local=True)
            bindings.update({arg.arg: None for arg in ast.walk(node.args) if isinstance(arg, ast.arg)})
            for call in nodes:
                if not isinstance(call, ast.Call):
                    continue
                name = _target(call.func, bindings, module, owner)
                targets = definitions.get(name, ())
                if len(targets) == 1 and targets[0] != caller:
                    edges.append((caller, targets[0], call.lineno))
    return sorted(edges), sizes


def neighbors(graph, sites, selected):
    """One hop only. Include complete functions or leave them out."""
    edges, sizes = graph
    used = set(selected)
    dependencies = []
    remaining_lines, remaining_bytes = 96, 8192
    # Consider each direction in turn, so high fan-out cannot hide all callers.
    outgoing = [(b, a, "callee", line) for a, b, line in edges if a in used]
    incoming = [(a, b, "caller", line) for a, b, line in edges if b in used]
    for i in range(max(len(incoming), len(outgoing))):
        for pair in (outgoing, incoming):
            if i >= len(pair):
                continue
            target, via, kind, line = pair[i]
            site = sites[target]
            length = site.last - site.first + 1
            if target in used or length > remaining_lines or sizes[target] > remaining_bytes:
                continue
            dependencies.append(dict(id=target, via=via, kind=kind, path=site.path, name=site.name,
                                     line=site.first, end=site.last, call_line=line))
            used.add(target)
            remaining_bytes -= sizes[target]
            remaining_lines -= length
            if len(dependencies) == 4:
                return dependencies
    return dependencies
