"""Check that a local Python edit does not capture unchanged statements in another branch."""
import ast


def _paths(source, origins):
    """Map an untouched statement to the lexical suites that own it."""
    paths = {}

    def visit(node, path, chain=None):
        line = node.pattern.lineno if isinstance(node, ast.match_case) else getattr(node, "lineno", 0)
        origin = origins.get(line)
        if origin and isinstance(node, ast.stmt):
            paths[origin] = path
        owner = chain or (type(node).__name__, origin)
        for field, children in ast.iter_fields(node):
            if not isinstance(children, list):
                continue
            for child in children:
                if not isinstance(child, (ast.stmt, ast.ExceptHandler, ast.match_case)):
                    continue
                # An elif belongs to the same chain. A nested if inside else has a greater indent.
                if (isinstance(node, ast.If) and isinstance(child, ast.If)
                        and field == "orelse" and child.col_offset == node.col_offset):
                    visit(child, path, owner)
                else:
                    visit(child, path + ((owner, field),))

    visit(ast.parse(source), ())
    return paths


def check_suites(source, candidate, regions):
    before, after = {}, {}
    line = 1
    delta = 0
    for start, end, replacement in regions:
        for i in range(line, start):
            before[i] = after[i + delta] = i
        delta += (replacement.count("\n") + 1 if replacement else 0) - (end - start + 1)
        line = end + 1
    for i in range(line, source.count("\n") + 2):
        before[i] = after[i + delta] = i
    original = _paths(source, before)
    edited = _paths(candidate, after)
    if original != edited:
        raise ValueError("edit changes an enclosing suite of untouched statements")
