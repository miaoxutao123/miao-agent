"""In-memory source index. Never imports or runs the project being inspected."""
import ast
from collections import defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path
import posixpath as path
import re
import stat
from threading import RLock

from pathspec import GitIgnoreSpec
from tree_sitter import Language, Parser
import tree_sitter_go
import tree_sitter_javascript
import tree_sitter_rust
import tree_sitter_typescript

from .isolation import PRIVATE, SKIP_DIRS, link

GRAMMARS = {
    "ts": Language(tree_sitter_typescript.language_typescript()),
    "tsx": Language(tree_sitter_typescript.language_tsx()),
    "js": Language(tree_sitter_javascript.language()),
    "go": Language(tree_sitter_go.language()),
    "rs": Language(tree_sitter_rust.language()),
}
SUFFIXES = {"py": "py", "pyi": "py", "js": "js", "jsx": "js", "mjs": "js", "cjs": "js",
            "ts": "ts", "tsx": "tsx", "mts": "ts", "cts": "ts", "go": "go", "rs": "rs"}
SKIP = SKIP_DIRS | {"env", "out", "third_party", "__generated__", "bower_components"}
PRIVATE_NAMES = {name.replace("-", "_") for name in PRIVATE} | {"secret", "private", "tokens", "api_keys"}
MAX_BYTES = 512 * 1024
PY_BUILTINS = {t.__name__: t for t in (str, bytes, list, tuple, set, frozenset, dict, int, float)}
MANIFESTS = {"pyrightconfig.json", "pyproject.toml", "tsconfig.json", "tsconfig.base.json", "jsconfig.json", "go.mod"}


@dataclass(frozen=True, slots=True)
class Symbol:
    path: str
    qualified: str
    kind: str
    line: int
    end_line: int

    @property
    def name(self):
        return self.qualified.rsplit(".", 1)[-1]


@dataclass
class Source:
    path: str
    stamp: tuple
    lang: str
    lines: list
    symbols: list = field(default_factory=list)
    uses: list = field(default_factory=list)
    imports: list = field(default_factory=list)
    default: str = ""
    receivers: dict = field(default_factory=dict)
    locals: dict = field(default_factory=lambda: defaultdict(set))
    builtin_methods: dict = field(default_factory=dict)
    eol: str = "\n"
    bom: bool = False

    def links(self):
        return self.symbols, self.uses, self.imports, self.default, self.receivers, self.locals

    def define(self, name, parent, kind, start, end):
        key = f"{parent}.{name}" if parent else name
        sym = Symbol(self.path, key, kind, start, end)
        self.symbols.append(sym)
        return sym


def python_source(src, text):
    loaders = set()
    parameter_types = {}

    def literal_module(node, owner):
        if not isinstance(node, ast.Call) or not node.args or not isinstance(node.args[0], ast.Constant):
            return
        name = node.args[0].value
        if not isinstance(name, str) or not all(part.isidentifier() for part in name.split(".")):
            return
        func = node.func
        if isinstance(func, (ast.Name, ast.Attribute)):
            loader = ast.unparse(func)
            if loader in loaders and loader.split(".")[0] not in src.locals.get(owner, ()):
                return name

    def walk(node, owner=None, call=False):
        scope = owner.qualified if owner else ""
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            kind = "class" if isinstance(node, ast.ClassDef) else "function"
            if kind == "function" and owner and owner.kind == "class":
                kind = "method"
            owner = src.define(node.name, scope, kind, node.lineno, node.end_lineno)
        elif isinstance(node, ast.arg) and owner:
            src.locals[owner].add(node.arg)
            if isinstance(node.annotation, ast.Name) and node.annotation.id in PY_BUILTINS:
                parameter_types[owner, node.arg] = PY_BUILTINS[node.annotation.id]
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and owner:
            src.locals[owner].add(node.id)
            parameter_types.pop((owner, node.id), None)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and (not owner or owner.kind == "class"):
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                if isinstance(target, ast.Name):
                    src.define(target.id, scope, "variable", target.lineno, node.end_lineno)
        elif isinstance(node, ast.ImportFrom):
            mod = "." * node.level + (node.module or "")
            for a in node.names:
                src.imports.append((mod, a.name, a.asname or a.name, a.lineno))
                if not owner and mod == "importlib" and a.name == "import_module":
                    loaders.add(a.asname or a.name)
            return
        elif isinstance(node, ast.Import):
            for a in node.names:
                src.imports.append((a.name, "", a.asname or a.name, a.lineno))
                if not owner and a.name == "importlib":
                    loaders.add((a.asname or a.name) + ".import_module")
            return
        elif isinstance(node, ast.Call):
            # Static hints from the host interpreter. Never import a project module or call its methods.
            fn = node.func
            if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) and not fn.attr.startswith("_"):
                typ = parameter_types.get((owner, fn.value.id))
                method = vars(typ).get(fn.attr) if typ else None
                if callable(method) and method.__doc__ and len(src.builtin_methods) < 8:
                    src.builtin_methods[f"{typ.__name__}.{fn.attr}"] = " ".join(method.__doc__.split())[:300]
            walk(node.func, owner, True)
            for arg in (*node.args, *node.keywords):
                walk(arg, owner)
            return
        elif isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, ast.Load):
            base = node
            attrs = []
            while isinstance(base, ast.Attribute):
                attrs.append(base.attr)
                base = base.value
            if isinstance(base, ast.Name):
                src.uses.append((".".join([base.id, *reversed(attrs)]), node.lineno, owner, call))
                return
            if loaders and (module := literal_module(base, owner)):
                # Bind this single expression without importing or evaluating any project code.
                alias = f"@{node.lineno}:{node.col_offset}"
                src.imports.append((module, "", alias, node.lineno))
                src.uses.append((".".join([alias, *reversed(attrs)]), node.lineno, owner, call))
                return
        for child in ast.iter_child_nodes(node):
            walk(child, owner)

    walk(ast.parse(text))


DEFINITIONS = {
    "function_declaration": "function", "function_item": "function", "generator_function_declaration": "function",
    "method_definition": "method", "method_declaration": "method", "class_declaration": "class",
    "type_spec": "type", "type_alias_declaration": "type", "type_item": "type",
    "interface_declaration": "interface", "trait_item": "trait", "struct_item": "struct",
    "enum_item": "enum", "enum_declaration": "enum", "const_item": "variable", "const_spec": "variable",
    "var_spec": "variable", "static_item": "variable",
}
IDENTIFIERS = {"identifier", "type_identifier", "shorthand_property_identifier"}
MEMBERS = {"member_expression", "selector_expression", "field_expression", "scoped_identifier"}


def value(node):
    return node.text.decode("utf-8") if node else ""


def tree_source(src, text):
    root = Parser(GRAMMARS[src.lang]).parse(text.encode()).root_node

    def rust_use(node, prefix=""):
        if node is None:
            return
        if node.type == "scoped_use_list":
            rust_use(node.child_by_field_name("list"), prefix + value(node.child_by_field_name("path")) + "::")
        elif node.type == "use_list":
            for entry in node.named_children:
                rust_use(entry, prefix)
        else:
            used = prefix + value(node.child_by_field_name("path") if node.type == "use_as_clause" else node)
            mod, _, name = used.rpartition("::")
            alias = value(node.child_by_field_name("alias")) or name
            src.imports.append((mod, name, alias, node.start_point.row + 1))

    def js_use(node, module):
        line = node.start_point.row + 1
        if node.type == "import_specifier":
            name = value(node.child_by_field_name("name"))
            src.imports.append((module, name, value(node.child_by_field_name("alias")) or name, line))
        elif node.type == "identifier":
            src.imports.append((module, "default", value(node), line))
        elif node.type == "namespace_import":
            src.imports.append((module, "", value(node.named_children[-1]), line))
        else:
            for c in node.named_children:
                js_use(c, module)

    def walk(node, owner=None, scope=""):
        t, field = node.type, node.child_by_field_name
        name = field("name")
        line = node.start_point.row + 1
        if t == "import_statement":
            module = value(field("source"))[1:-1]
            src.imports.append((module, "", "", line))
            js_use(node, module)
            return
        if t == "import_spec":
            module = value(field("path"))[1:-1]
            src.imports.append((module, "", value(name) or path.basename(module), line))
            return
        if t == "use_declaration":
            rust_use(field("argument"))
            return
        if t == "mod_item" and not field("body"):
            src.imports.append((value(name), "", value(name), line))
            return
        if t == "impl_item":
            scope = value(field("type")).split("<")[0]
        kind = DEFINITIONS.get(t)
        if t == "variable_declarator" and name:
            v = field("value")
            if v and v.type == "call_expression" and value(v.child_by_field_name("function")) == "require":
                args = v.child_by_field_name("arguments").named_children
                if args and args[0].type == "string":
                    mod = value(args[0])[1:-1]
                    if name.type == "identifier":
                        src.imports.append((mod, "", value(name), line))
                    for key in name.named_children:
                        original = value(key.child_by_field_name("key")) or value(key)
                        src.imports.append((mod, original, value(key.child_by_field_name("value")) or original, line))
                    return
            if v and v.type in ("arrow_function", "function_expression"):
                kind = "function"
            elif not owner and name.type == "identifier":
                kind = "variable"
        if kind and name:
            if field("receiver"):
                names = re.findall(r"\w+", value(field("receiver")))
                if names:
                    scope = names[-1]
                    src.receivers[scope] = names[0]
            if t == "function_item" and scope:
                kind = "method"
            symbol = src.define(value(name), scope, kind, line, node.end_point.row + 1)
            if node.parent.type == "export_statement" and any(c.type == "default" for c in node.parent.children):
                src.default = symbol.name
            if kind != "variable":
                owner, scope = symbol, symbol.qualified
        elif t in IDENTIFIERS | MEMBERS:
            word = value(node).replace("::", ".")
            if re.fullmatch(r"[\w$]+(?:\.[\w$]+)*", word):
                parent = node.parent
                call = parent.type in ("call_expression", "new_expression") and node == parent.named_children[0]
                src.uses.append((word, line, owner, call))
                return
        for child in node.named_children:
            if child != name and child != field("receiver"):
                walk(child, owner, scope)

    walk(root)

def family(src):
    return "js" if src.lang in ("js", "ts", "tsx") else src.lang


def module_key(src):
    key = path.splitext(src.path)[0]
    if src.lang == "go" or path.basename(key) == {"js": "index", "py": "__init__", "rs": "mod"}.get(family(src)):
        return path.dirname(key)
    return key


def module_files(src, name, modules):
    """Resolve local modules, not installed dependencies or remote packages."""
    group, here = family(src), path.dirname(src.path)
    if group == "py":
        tail = name.lstrip(".")
        level = len(name) - len(tail)
        name = tail.replace(".", "/")
        if level:
            name = path.normpath(path.join(here, "../" * (level-1), name))
        elif (group, name) not in modules:
            sibling = path.join(here, name)
            if (group, sibling) in modules:
                return modules[group, sibling]
            matches = modules.get(("py-suffix", name), ())
            if len(matches) == 1:
                return matches
    elif group == "js":
        if not name.startswith("."):
            return ()
        key, ext = path.splitext(path.normpath(path.join(here, name)))
        name = key if ext.lstrip(".") in SUFFIXES else key + ext
    elif group == "go":
        while "/" in name and (group, name) not in modules:
            name = name.partition("/")[2]
    elif group == "rs":
        name = name.replace("::", "/")
        if name.startswith("crate/"):
            name = name[6:]
        else:
            sub = name.removeprefix("self/").replace("super/", "../")
            candidate = path.normpath(path.join(here, sub))
            if (group, candidate) in modules:
                name = candidate
    for key in (name, "src/" + name):
        if (group, key) in modules:
            return modules[group, key]
    return ()


def regular(info):
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= MAX_BYTES and
            not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT))


class ProjectIndex:
    """One per workspace. Only immutable locations and JSON-ready values leave the lock."""
    suffixes = SUFFIXES

    def __init__(self, root):
        self.root = Path(root).absolute()
        self.lock = RLock()
        self.files = {}
        self.invalid = {}
        self.manifests = {}
        self._link()

    def _excluded_name(self, item, name, is_dir):
        return (name.startswith(".") or name in SKIP or name.startswith("service-account")
                or PRIVATE_NAMES.intersection(name.replace("-", "_").split("."))
                or re.search(r"(?:^|[-_])(credentials|secrets?|private[_-]key|api[_-]key)(?:[-_.]|$)", name))

    def _scan(self, folder, rules=()):
        try:
            root = folder.lstat()
            if not stat.S_ISDIR(root.st_mode) or getattr(root, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                self.skipped += 1
                return
            entries = sorted(folder.iterdir(), key=lambda p: p.name)
            if folder != self.root and any(e.name.casefold() == ".git" for e in entries):
                self.skipped += 1
                return
            if folder == self.root:
                git, info = folder / ".git", folder / ".git/info"
                exclude = info / "exclude"
                if not link(git) and git.is_dir() and not link(info) and exclude.is_file() and regular(exclude.lstat()):
                    rules = ((folder, GitIgnoreSpec.from_lines(exclude.read_text(encoding="utf-8-sig").splitlines())),)
            for e in entries:
                if e.name in (".gitignore", ".ignore") and regular(e.lstat()):
                    lines = e.read_text(encoding="utf-8-sig").splitlines()
                    rules = (*rules, (folder, GitIgnoreSpec.from_lines(lines)))
        except (OSError, UnicodeError, ValueError):
            self.skipped += 1
            return
        for item in entries:
            try:
                info = item.lstat()
                is_dir = stat.S_ISDIR(info.st_mode)
                name = item.name.casefold()
                if (stat.S_ISLNK(info.st_mode)
                        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                        or self._excluded_name(item, name, is_dir)):
                    self.skipped += 1
                    continue
                lang = self.suffixes.get(item.suffix.lower()[1:])
                if folder == self.root and item.name in MANIFESTS:
                    lang = "config"
                if not is_dir and not lang:
                    continue
                ignored = None
                for base, spec in reversed(rules):
                    ignored = spec.check_file(item.relative_to(base).as_posix() + ("/" if is_dir else "")).include
                    if ignored is not None:
                        break
                if ignored:
                    self.skipped += 1
                elif is_dir:
                    yield from self._scan(item, rules)
                elif regular(info) and not item.name.endswith((".min.js", ".min.mjs")):
                    stamp = (info.st_ino, info.st_mtime_ns, info.st_size)
                    yield item, lang, stamp
                else:
                    self.skipped += 1
            except OSError:
                self.skipped += 1

    def refresh(self):
        with self.lock:
            self.skipped = changed = 0
            relink = False
            current, invalid = {}, {}
            configs = {}
            for item, lang, stamp in self._scan(self.root):
                key = item.relative_to(self.root).as_posix()
                if lang == "config":
                    configs[key] = stamp
                    continue
                if key in self.invalid and self.invalid[key].stamp == stamp:
                    invalid[key] = self.invalid[key]
                    self.skipped += 1
                    continue
                src = self.files.get(key)
                if src is None or stamp != src.stamp:
                    try:
                        raw = item.read_bytes()
                        text = raw.decode("utf-8-sig")
                        if "\x00" in text:
                            raise ValueError("binary")
                        src = Source(key, stamp, lang, text.replace("\r\n", "\n").split("\n"))
                        if "\r\n" in text:
                            src.eol = "" if "\n" in text.replace("\r\n","") else "\r\n"
                        src.bom = raw.startswith(b"\xef\xbb\xbf")
                        (python_source if lang == "py" else tree_source)(src, text)
                    except SyntaxError:
                        # Exclude incomplete modules from static links, but still
                        # let the language server report the syntax error.
                        invalid[key] = src
                        self.skipped += 1
                        continue
                    except (OSError, ValueError, RecursionError):
                        self.skipped += 1
                        continue
                    changed += 1
                    relink = relink or key not in self.files or self.files[key].links() != src.links()
                current[key] = src
            removed = len(self.files.keys() - current.keys())
            self.invalid = invalid
            self.manifests = configs
            if changed or removed:
                self.files = current
            if relink or removed:
                self._link()
            return {"files": len(current), "symbols": len(self.symbols), "changed": changed,
                    "removed": removed, "skipped": self.skipped}

    def browse(self, kind, path="", line=1):
        """Serve only indexed text, including sources with incomplete syntax."""
        with self.lock:
            self.refresh()
            docs = self.files | self.invalid
            if kind == "tree":
                items = [{"path": key, "language": docs[key].lang, "lines": len(docs[key].lines)}
                         for key in sorted(docs)[:2000]]
                return {"files": items, "truncated": len(docs) > len(items)}
            src = docs[path]
            if not 1 <= line <= len(src.lines):
                raise ValueError("line outside source")
            start = max(0, line - 21)
            return {"path": path, "language": src.lang, "start_line": start + 1,
                    "lines": src.lines[start:line + 99], "total_lines": len(src.lines)}

    def documents(self, paths, *, manifests=None):
        """One snapshot of each requested language family, including unfinished buffers."""
        with self.lock:
            self.refresh()
            if manifests is not None:
                for key, stamp in self.manifests.items():
                    item = self.root / key
                    try:
                        info = item.lstat()
                        if regular(info) and (info.st_ino, info.st_mtime_ns, info.st_size) == stamp:
                            manifests[key] = item.read_text(encoding="utf-8-sig")
                    except (OSError, UnicodeError):
                        continue
            docs = self.files | self.invalid
            groups = {family(docs[p]): {} for p in paths if p in docs}
            for path, src in docs.items():
                if family(src) in groups:
                    groups[family(src)][path] = src
            return groups

    def _link(self):
        self.symbols = [sym for src in self.files.values() for sym in src.symbols]
        self.inbound, self.outbound = defaultdict(set), defaultdict(set)
        self.callers, self.callees, self.refs = defaultdict(set), defaultdict(set), defaultdict(list)
        self.call_lines = {}
        self.call_sites = defaultdict(dict)
        self.python_aliases = {}
        modules, definitions = defaultdict(set), defaultdict(set)
        for src in self.files.values():
            key = module_key(src)
            modules[family(src), key].add(src.path)
            if src.lang == "py":
                # A monorepo may contain several Python import roots. Only
                # resolve a qualified suffix when exactly one local file fits.
                parts = key.split("/")
                for i in range(1, len(parts)-1):
                    modules["py-suffix", "/".join(parts[i:])].add(src.path)
            for sym in src.symbols:
                definitions[src.path, sym.qualified].add(sym)

        for src in self.files.values():
            aliases = {}
            for mod, imported, local, line in src.imports:
                targets = module_files(src, mod, modules)
                if imported and src.lang in ("py", "rs"):
                    sep = "::" if src.lang == "rs" else "" if mod.endswith(".") else "."
                    nested = module_files(src, mod + sep + imported, modules)
                    if nested:
                        targets, imported = nested, ""
                for dep in targets:
                    if dep != src.path:
                        self.outbound[src.path].add(dep)
                        self.inbound[dep].add(src.path)
                if local:
                    aliases[local] = (targets, imported)
                    if imported:
                        for dep in targets:
                            src_name = self.files[dep].default if imported == "default" else imported
                            for sym in definitions.get((dep, src_name), ()):
                                self.refs[sym].append((src.path, line, "", "import"))

            if src.lang == "py":
                self.python_aliases[src.path] = {name: (next(iter(paths)), imported)
                                                 for name, (paths, imported) in aliases.items() if len(paths) == 1}
            for word, line, owner, call in src.uses:
                if call and owner:
                    self.call_sites[word.rsplit(".", 1)[-1].casefold()].setdefault(owner, line)
                head, _, attr = word.partition(".")
                if head not in ("self", "cls") and head in src.locals.get(owner, ()):
                    continue
                alias = word if word in aliases else head
                if alias not in aliases and attr:
                    alias = word.rpartition(".")[0]
                if alias in aliases:
                    targets, imported = aliases[alias]
                    rest = word[len(alias):].lstrip(".")
                    candidates = []
                    for dep in targets:
                        key = self.files[dep].default if imported == "default" else imported
                        candidates.extend(definitions.get((dep, (key + "." + rest).strip(".")), ()))
                elif src.lang == "rs" and attr and word.startswith(("crate.", "super.")):
                    module, _, symbol = word.rpartition(".")
                    targets = module_files(src, module.replace(".", "::"), modules)
                    candidates = [s for dep in targets for s in definitions.get((dep, symbol), ())]
                    for dep in targets:
                        self.outbound[src.path].add(dep)
                        self.inbound[dep].add(src.path)
                else:
                    scope = owner.qualified.rpartition(".")[0] if owner else ""
                    if attr and scope and head in ("self", "this", "cls", "Self", src.receivers.get(scope)):
                        word = scope + "." + attr
                    local = modules["go", module_key(src)] if src.lang == "go" else [src.path]
                    candidates = [s for dep in local for s in definitions.get((dep, word), ())]
                    if owner and not attr:
                        nested = definitions.get((src.path, owner.qualified + "." + word))
                        if nested:
                            candidates = list(nested)
                if len(candidates) != 1:
                    continue
                target = candidates[0]
                self.refs[target].append((src.path, line, owner.qualified if owner else "", "call" if call else "reference"))
                if call and owner:
                    self.callers[target].add(owner)
                    self.callees[owner].add(target)
                    self.call_lines.setdefault((target, owner), line)

    def _is_test(self, symbol):
        prev = self.files[symbol.path].lines[max(symbol.line - 2, 0)]
        return bool(symbol.name.startswith(("test_", "Test")) or prev.strip() == "#[test]"
                    or re.search(r"(^|/)(tests?/|__tests__/|test_|[^/]+[._](test|spec)\.)", symbol.path))

    def related_tests(self, paths, limit=4, *, with_callers=False):
        """Supply actual assertion snippets for review, including references to constants."""
        with self.lock:
            self.refresh()
            roots = [s for s in self.symbols if s.path in paths]
            refs = {(p, owner) for s in roots for p, _, owner, _ in self.refs.get(s, ()) if owner}
            # Traverse callers without building the UI's three-hop path descriptions.
            # A test may sit beyond several public wrappers or a constant reference.
            direct = [s for s in self.symbols if (s.path, s.qualified) in refs]
            queue = deque(direct)
            seen = set(roots) | set(direct)
            results = []
            wrappers = []
            while queue and len(results) < limit:
                item = queue.popleft()
                if self._is_test(item):
                    results.append(self._record(item, 640, 14))
                elif with_callers and len(wrappers) < 4:
                    wrappers.append(item)
                for caller in sorted(self.callers.get(item, ()), key=lambda s: (s.path, s.line)):
                    if caller not in seen:
                        seen.add(caller)
                        queue.append(caller)
            if with_callers:
                # Include helpers which transform the wrapper's return value before an assertion.
                helpers = {h for w in wrappers for h in self.callees[w] if h.path == w.path} - set(wrappers)
                context = wrappers + sorted(helpers, key=lambda s: (s.path, s.line))[:2]
                return results, [self._record(s, 640, 14) for s in context]
            return results

    def _impact(self, roots, limit):
        seen = set(roots)
        queue = deque([(sym,) for sym in roots])
        result = []
        while queue:
            chain = queue.popleft()
            target = chain[-1]
            for caller in sorted(self.callers.get(target, ()), key=lambda s: (s.path, s.line)):
                if caller in seen:
                    continue
                seen.add(caller)
                extended = (*chain, caller)
                result.append({"path": caller.path, "line": caller.line, "name": caller.name,
                               "qualified": caller.qualified, "is_test": self._is_test(caller), "depth": len(chain),
                               "call_line": self.call_lines[target, caller],
                               "chain": [{"path": s.path, "line": s.line, "qualified": s.qualified} for s in extended]})
                if len(result) > limit:
                    return result[:limit], True
                if len(chain) < 3:
                    queue.append(extended)
        return result, False

    def _record(self, sym, length=240, count=3):
        lines = self.files[sym.path].lines
        snippet = "\n".join(lines[sym.line-1:min(sym.end_line, sym.line + count - 1)])[:length]
        return {"path": sym.path, "name": sym.name, "qualified": sym.qualified, "kind": sym.kind,
                "line": sym.line, "end_line": sym.end_line, "snippet": snippet}

    def lookup(self, query, path="", limit=12):
        with self.lock:
            stats = self.refresh()
            query = query.strip().replace("::", ".")
            path = (path or "").replace("\\", "/")
            limit = max(1, min(50, limit))
            hits = [s for s in self.symbols if (not path or path == s.path)
                    and (not query or query in (s.name, s.qualified))]
            files = {s.path for s in hits} | ({path} if path in self.files else set())
            refs = sorted({r for s in hits for r in self.refs.get(s, ())})
            result = {"query": query, "stats": stats, "ambiguous": bool(query and len(hits) > 1),
                      "truncated": len(refs) > limit}
            result["impact"], clipped = self._impact(hits, limit)
            result["truncated"] |= clipped
            result["references"] = [{"path": p, "line": line, "caller": caller, "kind": kind,
                                     "snippet": self.files[p].lines[line - 1][:240]}
                                    for p, line, caller, kind in refs[:limit]]
            for name, graph in (("imports", self.outbound), ("imported_by", self.inbound)):
                paths = sorted({f for p in files for f in graph.get(p, ())})
                result[name] = paths[:limit]
                result["truncated"] |= len(paths) > limit
            for name, graph in (("definitions", None), ("callers", self.callers), ("callees", self.callees)):
                items = hits if graph is None else sorted({n for s in hits for n in graph.get(s, ())},
                                                         key=lambda n: (n.path, n.line))
                result[name] = [self._record(s) for s in items[:limit]]
                result["truncated"] |= len(items) > limit
            return result

    def context(self, task, limit=6):
        with self.lock:
            stats = self.refresh()
            limit = max(1, min(12, limit))
            query = task.casefold().replace("\\", "/")
            words = set(re.findall(r"[a-z_$][a-z0-9_$]*", query))
            scores = {}
            for s in self.symbols:
                name, file = s.name.casefold(), s.path.casefold()
                score = 0
                if name in words or not name.isascii() and name in query:
                    score = 12
                elif len(name) >= 3 and words.intersection(name.split("_")):
                    score = 3
                if "." in s.qualified and s.qualified.casefold() in query:
                    score += 15
                if "/" in file and file in query:
                    score += 14
                elif path.basename(file) in query:
                    score += 8
                if score:
                    scores[s] = score
            # A library method may have no definition in this repository. In this case
            # rank its callers and show the use site instead of the function header.
            focus = {}
            if not scores:
                for word in sorted(words):
                    if len(word) < 3:
                        continue
                    for owner, line in self.call_sites.get(word, {}).items():
                        scores[owner] = scores.get(owner, 0) + 1
                        focus.setdefault(owner, line)
            for s, score in list(scores.items()):
                if score >= 8:
                    for other in self.callers.get(s, set()) | self.callees.get(s, set()):
                        scores[other] = max(scores.get(other, 0), 6)
            if max(scores.values(), default=0) < 8:
                from .localization import rank
                for score, sym, line in rank(self, task, limit):
                    scores[sym] = max(score, scores.get(sym, 0))
                    focus[sym] = line
            # Only use indexed files named by the task. These are hints, never edit authorization.
            from .localization import edit_anchors
            anchors = edit_anchors(task, {p: "\n".join(f.lines) for p,f in self.files.items()
                                         if p.endswith(".py") and p in task})
            sites = {}
            for sym in scores:
                found = [row for row in anchors.get(sym.path, ()) if row["function"] == sym.name
                         and sym.line <= row["line"] <= sym.end_line]
                if found:
                    sites[sym] = found[:3]
                    scores[sym] += 18
                    focus[sym] = found[0]["line"]
            ranked = sorted(scores, key=lambda s: (-scores[s], s.path, s.line))
            items = []
            for sym in ranked[:limit]:
                item = self._record(sym, 540, 12)
                if sym in sites:
                    item["edit_sites"] = sites[sym]
                if sym in focus:
                    line = focus[sym]
                    start = max(sym.line, line - 4)
                    lines = self.files[sym.path].lines
                    before = "\n".join(lines[start - 1:line - 1])
                    snippet = (before + "\n" if before else "")[-220:] + "\n".join(lines[line - 1:min(sym.end_line, line + 7)])
                    item.update(match_line=line, snippet=snippet[:540])
                items.append(item)
            return {"stats": stats, "items": items, "truncated": len(ranked) > limit}
