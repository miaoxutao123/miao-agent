"""Exact equivalence of a single integer comparison over a declared operand domain.

Operands are values. This module never evaluates source, arithmetic or side effects.
"""
import ast
from dataclasses import dataclass
from math import inf
import operator


TEST = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge,
        "==": operator.eq, "!=": operator.ne}
REVERSE = {"<": ">", ">": "<", "<=": ">=", ">=": "<=", "==": "==", "!=": "!="}
SHIFT = {"<": ("<=", -1), "<=": ("<", 1), ">": (">=", 1), ">=": (">", -1)}


@dataclass(frozen=True)
class IntegerDomain:
    bits: int | None = None
    signed: bool = True

    def bounds(self):
        if self.bits is None:
            return (-inf if self.signed else 0), inf
        if self.bits not in (8, 16, 32, 64, 128):
            raise ValueError("unsupported integer width")
        limit = 1 << (self.bits - int(self.signed))
        return (-limit if self.signed else 0), limit - 1


@dataclass(frozen=True)
class Comparison:
    """x op constant, or x op y when constant is absent. swapped reverses the operands."""
    op: str
    constant: int | None = None
    swapped: bool = False

    def normal(self, domain):
        if self.op not in TEST:
            raise ValueError("unknown comparison operator")
        if self.constant is not None:
            low, high = domain.bounds()
            if type(self.constant) is not int or not low <= self.constant <= high:
                raise ValueError("constant outside integer domain")
        return Comparison(REVERSE[self.op], self.constant) if self.swapped else self

    def shifted(self, domain):
        """Change strictness only if the adjusted literal is representable in the source type."""
        ref = self.normal(domain)
        if ref.constant is None or ref.op not in SHIFT:
            return None
        op, delta = SHIFT[ref.op]
        threshold = ref.constant + delta
        low, high = domain.bounds()
        if low <= threshold <= high:
            return Comparison(op, threshold)
        return None

    def cuts(self):
        # Mathematical half-open interval endpoints. An endpoint may exceed the machine maximum.
        n = self.constant if self.constant is not None else 0
        if self.op in ("<", ">="):
            return {n}
        if self.op in ("<=", ">"):
            return {n + 1}
        return {n, n + 1}


def counterexample(reference, candidate, domain=IntegerDomain(), *, possibilities=None):
    """Return a minimum-magnitude counterexample, or None for equal integer predicates.

    Two variable operands are treated as the mathematical difference x-y, never as
    machine subtraction. Minimize |x-y| in that case, |x| for constant comparisons.
    """
    a, b = reference.normal(domain), candidate.normal(domain)
    dynamic = a.constant is None
    if dynamic != (b.constant is None):
        raise ValueError("comparisons must refer to the same operands")
    low, high = domain.bounds()
    if possibilities is not None:
        points = tuple(possibilities)
        if dynamic or not points or any(type(n) is not int or not low <= n <= high for n in points):
            raise ValueError("expected in-domain values and constant comparisons")
    else:
        left, right = (low - high, high - low) if dynamic else (low, high)
        cuts = sorted({left, right + 1} | {n for n in a.cuts() | b.cuts() if left < n <= right})
        # Each predicate is constant throughout each cell, so its nearest point to zero suffices.
        points = (max(start, min(0, end - 1)) for start, end in zip(cuts, cuts[1:]))
    for value in sorted(points, key=lambda n: (abs(n), n)):
        if dynamic:
            y = max(low - value, min(0, high - value))
            x = y + value
            inputs = {"x": x, "y": y}
        else:
            x = value
            inputs = {"x": x}
        expected = TEST[a.op](x, y if dynamic else a.constant)
        actual = TEST[b.op](x, y if dynamic else b.constant)
        if expected != actual:
            return {"inputs": inputs, "expected": expected, "actual": actual}
    return None


def branch_literals(source, line, name):
    """Recognize a preceding exhaustive two-literal assignment in the same Python statement list.

    Assumes ordinary local variables without out-of-band mutation. Reject unmodeled intervening
    statements. The result constrains this expression only, not the program as a whole.
    """
    if not name.isidentifier():
        return None

    def literal(body):
        if len(body) != 1 or not isinstance(body[0], ast.Assign):
            return None
        assign = body[0]
        if (len(assign.targets) == 1 and isinstance(assign.targets[0], ast.Name)
                and assign.targets[0].id == name and isinstance(assign.value, ast.Constant)
                and type(assign.value.value) is int):
            return assign.value.value
        return None

    def transparent(stmt):
        # Only local copies and conditionals unrelated to the selected variable.
        allowed = (ast.If, ast.Assign, ast.Name, ast.Constant, ast.Compare, ast.cmpop,
                   ast.BoolOp, ast.boolop, ast.Load, ast.Store)
        return all(isinstance(n, allowed) and not (isinstance(n, ast.Name)
                   and n.id == name and isinstance(n.ctx, ast.Store)) for n in ast.walk(stmt))

    for parent in ast.walk(ast.parse(source)):
        for field in ("body", "orelse"):
            block = getattr(parent, field, None)
            if not isinstance(block, list):
                continue
            for index, node in enumerate(block):
                if not isinstance(node, ast.If) or node.lineno != line:
                    continue
                if any(isinstance(n, ast.NamedExpr) for n in ast.walk(node.test)):
                    return None
                for prior in reversed(block[:index]):
                    if isinstance(prior, ast.If):
                        a, b = literal(prior.body), literal(prior.orelse)
                        if a is not None and b is not None:
                            return sorted({a, b})
                    if not transparent(prior):
                        break
    return None
