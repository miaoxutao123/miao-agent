"""Rank implementation sites by identifiers, literals and boundary comparisons."""
import ast
import re

# Also useful where a translated issue contains no repository identifiers.
TERMS = {
    "添加": "add insert append", "插入": "insert add push", "淘汰": "evict remove",
    "容量": "capacity cap size", "缓存": "cache", "过期": "expire expired ttl",
    "队列": "queue", "前缀": "prefix", "后缀": "suffix", "长度": "len length",
    "顺序": "order sort", "下标": "index", "拼接": "join append", "保留": "keep",
    "类型": "type class", "解码": "decode unmarshal", "编码": "encode marshal",
    "解析": "parse", "格式": "format", "小时": "hour", "分钟": "minute",
    "日期": "date", "时间": "time", "偏移": "offset", "数量": "count",
    "最小": "min", "最大": "max", "价格": "price", "折扣": "discount",
}
IDENTIFIER = re.compile(r"[A-Z]+(?=[A-Z][a-z]|\b)|[A-Z]?[a-z]+|[A-Z]+|[0-9]+")
BOUNDARY = re.compile(r"(?:<=|>=|==|!=| [<>] )")


def tokens(text):
    return {t.lower() for t in IDENTIFIER.findall(text)}


def rank(index, task, limit=6):
    """One best window per file. Only visit already indexed, non-test source."""
    terms = {word for phrase, words in TERMS.items() if phrase in task for word in words.split()}
    terms.update(w for w in tokens(task) if w.isdigit() or len(w) > 2 and w not in
                 {"the", "and", "this", "that", "for", "with", "true", "false", "edit", "read", "files"})
    if not terms:
        return []
    # A matching line near a comparison is more useful than a wrapper forwarding the request.
    files = {}
    for sym in index.symbols:
        if index._is_test(sym) or sym.end_line <= sym.line:
            continue
        lines = index.files[sym.path].lines
        head = terms & tokens(sym.qualified)
        scored = {}
        for pos in range(sym.line-1, min(sym.end_line, sym.line+300, len(lines))):
            line = lines[pos][:512]
            hits = terms & tokens(line)
            if hits and (any(not w.isdigit() for w in hits) or head):
                scored[pos] = 3*len(hits) + 5*bool(BOUNDARY.search(line)) - 2*(pos == sym.line-1)
        if not scored:
            continue
        best = max(scored, key=scored.get)
        score = scored[best] + 3*len(head) + min(4, len(scored)-1) + min(2, len(index.inbound[sym.path]))
        if score < 5 or (sym.path in files and files[sym.path][0] >= score):
            continue
        files[sym.path] = (score, sym, best+1)
    return sorted(files.values(), key=lambda item:(-item[0], item[1].path, item[2]))[:limit]


def edit_anchors(task, sources):
    """Locate unique old text for explicitly named Python calls, guards and keyword edits.

    Only supplied source strings are searched. A candidate is not a proposed change.
    Multiple matches remain distinct so the model can choose the applicable branch.
    """
    mentions = list(re.finditer(r"[a-zA-Z_0-9./-]+\.py\b", task, re.ASCII))
    results = {}
    for pos, match in enumerate(mentions[:8]):
        path = match[0]
        source = sources.get(path)
        if not source:
            continue
        end = mentions[pos + 1].start() if pos + 1 < len(mentions) else len(task)
        names = set(re.findall(r"[a-zA-Z_]\w*", task[match.end():end], re.ASCII))
        try:
            tree = ast.parse(source)
        except (SyntaxError, RecursionError, ValueError):
            continue
        lines = source.splitlines()
        sites = set()
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) or fn.name not in names:
                continue
            for stmt in ast.walk(fn):
                if isinstance(stmt, ast.If) and "if" in names:
                    first = stmt.body[0]
                    if isinstance(first, ast.Expr) and isinstance(first.value, ast.Call):
                        func = first.value.func
                        if (getattr(func, "attr", None) or getattr(func, "id", None)) in names:
                            sites.add((stmt.lineno, fn.name))
                elif isinstance(stmt, ast.Call) and any(kw.arg in names for kw in stmt.keywords):
                    sites.add((stmt.lineno, fn.name))
        for line, fn in sorted(sites)[:6]:
            old = lines[line - 1].strip()
            if 0 < len(old) <= 180 and source.find(old) == source.rfind(old) != -1:
                results.setdefault(path, []).append(dict(function=fn, line=line, old=old))
    return results


def state_context(task, sources, anchors):
    """Group explicit 'when ... then ...' pairs with nearby implementations from public source."""
    context = {}
    for path, rows in anchors.items():
        start = task.index(path) + len(path)
        end = min((task.index(name) for name in anchors if task.index(name) > start), default=len(task))
        request = task[start:end]
        states = []
        for sentence in re.split(r"[。；\n]", request):
            clauses = re.split(r"[，,]", sentence)
            pairs = [part.split("时", 1) for part in clauses if part.count("时") == 1]
            if len(pairs) == 2 and all(a and b for a, b in pairs):
                states = [dict(when=a.strip(), consequence=b.strip()) for a, b in pairs]
                break
        lines = sources[path].splitlines()
        snippets = []
        for row in rows:
            i = row["line"] - 1
            snippet = "\n".join(lines[max(0, i - 3):i + 3])
            snippets.append(dict(line=row["line"], old=row["old"], context=snippet[:600]))
        context[path] = {"states": states, "choices": snippets}
    return context


def guard_slots(task, sources):
    """Derive a finite set of branch/flag pairs from explicit sites in the owner's source."""
    anchors = edit_anchors(task, sources)
    groups = state_context(task, sources, anchors)
    slots = []
    for path, group in groups.items():
        if not group["states"]:
            continue
        # Permit plain identifiers/attributes used as direct boolean tests in nearby code.
        fields = set()
        for row in group["choices"]:
            guard = row["old"]
            if guard.startswith("if ") and guard.endswith(":"):
                for node in ast.walk(ast.parse(guard + " pass")):
                    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
                        term = ast.unparse(node.operand)
                        if re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)?", term):
                            fields.add(term)
        lines = sources[path].splitlines()
        for flag in sorted(fields)[:4]:
            assignments = [line.strip() for line in lines if line.strip().startswith(flag+" = ")][:3]
            for row in group["choices"]:
                if row["old"].startswith("if ") and row["old"].endswith(":") and flag not in row["old"]:
                    slots.append(dict(path=path, line=row["line"], flag=flag, definitions=assignments,
                                      old=row["old"]))
    return dict(states=groups, choices=slots)


def rebuild_guard(slots, table):
    """Render only one preexisting source flag or its negation. Never interpolate model code."""
    index, yes, no = table["choice"], table["when_true"], table["when_false"]
    if type(index) is not int or not 0 <= index < len(slots):
        raise ValueError("unknown source location")
    if type(yes) is not bool or type(no) is not bool or yes == no:
        raise ValueError("not a boolean switch")
    site = slots[index]
    return dict(path=site["path"], line=site["line"], old=site["old"],
                new="if " + ("" if yes else "not ") + site["flag"] + ":")


def assignment_receivers(task, sources, anchors):
    """Trace direct or single-temporary subscript writes in the same lexical block."""
    facts = []
    for path, rows in anchors.items():
        source = sources[path]
        sites = {r["line"] for r in rows}
        for parent in ast.walk(ast.parse(source)):
            stmts = getattr(parent, "body", None)
            if not isinstance(stmts, list):
                continue
            for i, stmt in enumerate(stmts):
                if (not isinstance(stmt, ast.Assign) or stmt.lineno not in sites or len(stmt.targets) != 1
                        or not isinstance(stmt.value, ast.Call)):
                    continue
                target = stmt.targets[0]
                write = stmt
                if isinstance(target, ast.Name):
                    for later in stmts[i+1:i+7]:
                        if isinstance(later, ast.Assign) and isinstance(later.value, ast.Name) and (
                                later.value.id == target.id and len(later.targets) == 1):
                            target, write = later.targets[0], later
                            break
                        if any(isinstance(n, ast.Name) and n.id == target.id and isinstance(n.ctx, ast.Store)
                               for n in ast.walk(later)):
                            break
                if not isinstance(target, ast.Subscript) or not isinstance(target.value, ast.Name):
                    continue
                for kw in stmt.value.keywords:
                    if kw.arg and kw.arg in task and isinstance(kw.value, ast.Name):
                        receiver = target.value.id
                        facts.append(dict(path=path, call_line=stmt.lineno, write_line=write.lineno,
                                          assignment=ast.unparse(write), keyword=kw.arg, argument=kw.value.id,
                                          receiver=receiver, same_name=kw.value.id == receiver))
    return facts


def rebuild_receiver(anchors, facts, table):
    """Select a name from a source-derived assignment, then replace just that keyword value."""
    mismatches = [i for i, fact in enumerate(facts) if not fact["same_name"]]
    selected = table["edge"]
    if type(selected) is not int or selected not in mismatches:
        if len(mismatches) != 1:
            raise ValueError("no unique incompatible receiver")
        selected, = mismatches
    fact = facts[selected]
    location, = [r for r in anchors[fact["path"]] if r["line"] == fact["call_line"]]
    old = location["old"]
    stmt, = ast.parse(old).body
    kw, = [arg for arg in stmt.value.keywords if arg.arg == fact["keyword"]]
    token = kw.value
    if not isinstance(token, ast.Name) or token.id != fact["argument"]:
        raise ValueError("keyword no longer matches source")
    raw = old.encode()
    new = raw[:token.col_offset] + fact["receiver"].encode() + raw[token.end_col_offset:]
    adjusted = table["edge"] != selected or table["receiver"] != fact["receiver"]
    return dict(path=fact["path"], line=fact["call_line"], old=old, new=new.decode()), adjusted
