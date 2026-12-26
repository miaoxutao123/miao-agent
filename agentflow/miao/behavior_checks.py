"""Check owner-supplied equations against a small language of pure expressions."""
import ast
from itertools import product

from .integer_equivalence import Comparison, counterexample
import operator


def check(kind, trials):
    """Stop at a witness, retaining only printable bounded examples."""
    count = 0
    for inputs, expected, actual in trials:
        count += 1
        if type(actual) is not type(expected) or actual != expected:
            example = {k: ascii(v)[:100] if isinstance(v, str) and not v.isprintable() else str(v)[:100]
                       for k, v in (("input", inputs), ("expected", expected), ("actual", actual))}
            return dict(kind=kind, count=count, passed=False, example=example)
    return dict(kind=kind, count=count, passed=bool(count))


BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
          ast.Mod: operator.mod, ast.FloorDiv: operator.floordiv}
COMPARE = {ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt,
           ast.GtE: operator.ge, ast.Eq: operator.eq, ast.NotEq: operator.ne}
BUILTINS = {"min": min, "max": max, "abs": abs, "len": len}


def evaluate(node, env):
    """No source execution, dynamic lookup, user objects, or unbounded operations."""
    def visit(child):
        return evaluate(child, env)
    match node:
        case ast.Constant(value=value) if type(value) in (int, bool, str):
            pass
        case ast.Name(id=name):
            value = env[name]
        case ast.UnaryOp(op=ast.USub(), operand=x):
            value = -visit(x)
        case ast.BinOp(left=a, op=op, right=b):
            x, y = visit(a), visit(b)
            if type(x) is not int or type(y) is not int:
                raise ValueError()
            value = BINARY[type(op)](x, y)
        case ast.UnaryOp(op=ast.Not(), operand=x):
            value = not visit(x)
        case ast.BoolOp(op=op, values=parts):
            for part in parts:
                value = visit(part)
                if bool(value) == isinstance(op, ast.Or):
                    break
        case ast.Compare(left=a, ops=ops, comparators=parts):
            left = visit(a)
            for op, part in zip(ops, parts):
                right = visit(part)
                value = COMPARE[type(op)](left, right)
                if not value:
                    break
                left = right
        case ast.IfExp(test=test, body=a, orelse=b):
            value = visit(a if visit(test) else b)
        case ast.Call(func=ast.Name(id=name), args=args, keywords=[]) if name not in env:
            value = BUILTINS[name](*(visit(a) for a in args))
        case ast.Call(func=ast.Attribute(value=s, attr="replace"), args=[a, b], keywords=[]):
            value = str.replace(visit(s), visit(a), visit(b))
        case _:
            raise ValueError()
    if type(value) is int and value.bit_length() > 64 or isinstance(value, str) and len(value) > 100:
        raise ValueError()
    return value


def integer_predicate(node, names):
    """Recognize a direct comparison with a single, independently bound integer."""
    if not isinstance(node, ast.Compare) or len(node.ops) != 1:
        return
    a, b = node.left, node.comparators[0]
    swapped = isinstance(b, ast.Name)
    if swapped:
        a, b = b, a
    if not isinstance(a, ast.Name) or a.id not in names:
        return
    if isinstance(b, ast.UnaryOp) and isinstance(b.op, ast.USub) and isinstance(b.operand, ast.Constant):
        value = -b.operand.value if type(b.operand.value) is int else None
    else:
        value = b.value if isinstance(b, ast.Constant) else None
    if type(value) is int and value.bit_length() < 63:
        op = {ast.Lt:"<", ast.LtE:"<=", ast.Eq:"==", ast.NotEq:"!=", ast.Gt:">", ast.GtE:">="}[type(node.ops[0])]
        return names[a.id], Comparison(op, value, swapped)


def decision(body):
    """Only total, return-only branch trees. Do not skip trailing or unreachable statements."""
    match body:
        case [ast.Return(value=expr)] if expr is not None:
            return expr
        case [ast.If(test=test, body=yes, orelse=no), *tail]:
            # An elif is another If in orelse. Every taken branch must end in a return.
            return ast.IfExp(test, decision(yes), decision(no + tail))
    raise ValueError("unsupported branch body")


def integer_cuts(expr, variable):
    """Split the integer line at simple guard constants. Each remaining leaf must be affine."""
    cuts = set()

    def condition(node):
        if isinstance(node, ast.BoolOp):
            return all(condition(value) for value in node.values)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return condition(node.operand)
        if not isinstance(node, ast.Compare):
            return False
        left = node.left
        for op, right in zip(node.ops, node.comparators):
            if type(op) not in COMPARE:
                return False
            bound = integer_predicate(ast.Compare(left, [op], [right]), {variable: variable})
            if not bound:
                return False
            cuts.add(bound[1].constant)
            left = right
        return True

    def affine(node):
        match node:
            case ast.Name(id=name):
                return name == variable
            case ast.Constant(value=c):
                return type(c) is int
            case ast.UnaryOp(op=ast.USub(), operand=x):
                return affine(x)
            case ast.BinOp(left=a, op=ast.Add() | ast.Sub(), right=b):
                return affine(a) and affine(b)
            case ast.BinOp(left=a, op=ast.Mult(), right=b):
                return (isinstance(a, ast.Constant) or isinstance(b, ast.Constant)) and affine(a) and affine(b)
        return False

    def piece(node):
        if isinstance(node, ast.IfExp):
            return condition(node.test) and piece(node.body) and piece(node.orelse)
        return affine(node) or isinstance(node, ast.Constant) and type(node.value) is bool or condition(node)

    return cuts if piece(expr) else None


def contract_trials(statement, files):
    match statement:
        case ast.Assert(test=ast.Compare(left=ast.Call(func=ast.Name(id=name), args=args, keywords=[]),
                                         ops=[ast.Eq()], comparators=[expected]), msg=None):
            pass
        case _:
            raise ValueError()
    # Only evaluate the touched top-level definition. Reject ambiguous bindings.
    (module, fn, path), = [(module, f, path) for path, (module, start, end) in files.items()
                           for f in module.body if isinstance(f, ast.FunctionDef) and f.name == name
                           and f.lineno <= end and f.end_lineno >= start]
    params = fn.args
    names = [a.arg for a in params.posonlyargs + params.args]
    if (fn.decorator_list or params.vararg or params.kwarg or params.kwonlyargs
            or len(names) != len(args) or len(set(names)) != len(names)):
        raise ValueError()
    expression = decision(fn.body)
    if expression is None or sum(isinstance(n, ast.FunctionDef) and n.name == name for n in module.body) != 1:
        raise ValueError()
    # An unsupported call in an unvisited conditional branch must not count as a verified expression.
    nodes = list(ast.walk(expression))
    supported = (ast.Constant, ast.Name, ast.Load, ast.USub, ast.UnaryOp, ast.IfExp, ast.BinOp,
                 ast.Compare, ast.BoolOp, ast.And, ast.Or, ast.Not, ast.Call, ast.Attribute, *BINARY, *COMPARE)
    if len(nodes) > 64 or any(type(n) not in supported for n in nodes):
        raise ValueError()
    for node in nodes:
        if isinstance(node, ast.Attribute) and node.attr != "replace":
            raise ValueError()
        if isinstance(node, ast.Call) and not (isinstance(node.func, ast.Name) and node.func.id in BUILTINS
                                               or isinstance(node.func, ast.Attribute)):
            raise ValueError()
    referenced = {n.id for n in nodes if isinstance(n, ast.Name)} & BUILTINS.keys()
    if referenced and any((isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and n.id in referenced)
                          or isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name in referenced
                          or isinstance(n, ast.alias) and (n.asname or n.name) in referenced for n in ast.walk(module)):
        raise ValueError()
    # Domains depend on the owner's expression only, never on the proposed implementation.
    symbols = list(dict.fromkeys(a.id for a in args if isinstance(a, ast.Name)))
    if len(symbols) > 3:
        raise ValueError()
    domain = [-1, 0, 1, 2, -2]
    for n in ast.walk(expected):
        match n:
            case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=c)) if type(c) is int:
                c = -c
            case ast.Constant(value=c) if type(c) is int:
                pass
            case _:
                continue
        domain.extend((c - 1, c, c + 1))

    # For a single integer, check all stated boundaries. A candidate may add probes, never remove them.
    exact = simple = False
    if len(symbols) == len(args) == 1:
        owner_cuts = integer_cuts(expected, symbols[0])
        patch_cuts = integer_cuts(expression, names[0])
        simple = integer_predicate(expected, {symbols[0]: names[0]}) and integer_predicate(expression, {names[0]: names[0]})
        if not simple and owner_cuts is not None and patch_cuts is not None and (owner_cuts or patch_cuts):
            # Two samples per non-singleton interval determine an affine function there.
            # Include two points outside the outer cuts as well as each cut itself.
            cuts = sorted(owner_cuts | patch_cuts)
            for c in cuts:
                domain.extend((c - 1, c, c + 1))
            domain.extend((cuts[0] - 2, cuts[-1] + 2))
            exact = True
    points = list(dict.fromkeys(domain))
    if len(symbols) > 1 or simple:
        points = points[:8]

    def trials():
        for row in product(points, repeat=len(symbols)):
            owner = dict(zip(symbols, row))
            inputs = {key: evaluate(arg, owner) for key, arg in zip(names, args)}
            wanted = evaluate(expected, owner)
            try:
                actual = evaluate(expression, inputs)
            except ArithmeticError as error:
                actual = (type(error).__name__,)
            yield inputs, wanted, actual
    result = check("任务断言", trials())
    if exact:
        result["domain"] = "piecewise_integers"
    if len(args) == 1 and len(symbols) == 1:
        left = integer_predicate(expected, {symbols[0]: names[0]})
        right = integer_predicate(expression, {names[0]: names[0]})
        if left and right:
            witness = counterexample(left[1], right[1])
            result["domain"] = "integers"
            if witness:
                result = check("任务断言", [({names[0]:witness["inputs"]["x"]}, witness["expected"], witness["actual"])])
                result["domain"] = "integers"
    return path, result


def owner_checks(task, sources, snippets):
    """Only standalone assertions in the original owner request are contracts."""
    lines = [s.strip() for s in task.splitlines() if s.strip().startswith("assert ")]
    if not lines:
        return
    try:
        if len(lines) > 4 or any(len(line) > 512 for line in lines):
            raise ValueError()
        files = {path: (ast.parse(source), start, end) for path, (source, start, end) in sources.items()}
        for line in lines:
            statement, = ast.parse(line).body
            path, row = contract_trials(statement, files)
            snippets[path].setdefault("checks", []).append(row)
    except (SyntaxError, TypeError, KeyError, ValueError, ArithmeticError, RecursionError):
        first = next(iter(snippets.values()))
        first.setdefault("checks", []).append(dict(kind="任务断言无法在当前改动中核验", count=0, passed=False))
