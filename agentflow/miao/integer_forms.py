"""Equalities for pure Python integer return expressions. No calls or object access."""
import ast
import re


def linear(node):
    """Return an affine combination of names/constants and total integer // or % terms."""
    match node:
        case ast.Name(id=name):
            return {name: 1}
        case ast.Constant(value=value) if type(value) is int:
            return {"": value}
        case ast.UnaryOp(op=ast.USub(), operand=expr):
            return {term:-n for term,n in linear(expr).items()}
        case ast.BinOp(left=a, op=(ast.Add() | ast.Sub()) as op, right=b):
            terms = linear(a)
            for term,n in linear(b).items():
                terms[term] = terms.get(term,0) + (n if isinstance(op,ast.Add) else -n)
            return terms
        case ast.BinOp(left=a, op=ast.Mult(), right=b):
            if isinstance(a,ast.Constant):
                a,b = b,a
            if isinstance(b,ast.Constant) and type(b.value) is int:
                return {term:b.value*n for term,n in linear(a).items()}
        case ast.BinOp(left=a, op=(ast.FloorDiv() | ast.Mod()) as op,
                       right=ast.Constant(value=k)) if type(k) is int and k:
            return {(type(op).__name__, k, signature(a)):1}
    raise ValueError("outside pure integer arithmetic")


def signature(node):
    return frozenset((key,n) for key,n in linear(node).items() if n)


def form(text):
    stmt, = ast.parse(text.strip()).body
    if not isinstance(stmt,ast.Return):
        raise ValueError()
    node = stmt.value
    if isinstance(node,ast.Compare) and len(node.ops)==1:
        left, right = signature(node.left), signature(node.comparators[0])
        op = type(node.ops[0])
        if op in (ast.Gt, ast.GtE):
            left, right = right, left
            op = ast.Lt if op is ast.Gt else ast.LtE
        return op, left, right
    return int, signature(node)


def equivalent(task, edit, prediction):
    """Only original owner-declared integer parameters in a simple standalone definition."""
    if not re.search(r"(?:参数|输入)[^。\n]{0,32}(?:均为|都是|全为)整数|all (?:arguments|inputs) are integers", task, re.I):
        return False
    try:
        func, = ast.parse(edit["prefix"].lstrip()+"pass").body
        if (not isinstance(func,ast.FunctionDef) or func.decorator_list or len(func.body)!=1
                or not isinstance(func.body[0],ast.Pass)):
            return False
        args = {a.arg for a in func.args.args + func.args.posonlyargs}
        for body in (edit["new"], prediction):
            if any(n.id not in args for n in ast.walk(ast.parse(body.strip())) if isinstance(n,ast.Name)):
                return False
        return form(edit["new"]) == form(prediction)
    except (ValueError, SyntaxError, RecursionError):
        return False
