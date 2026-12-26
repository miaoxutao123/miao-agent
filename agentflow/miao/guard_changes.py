"""Integer comparison and branch evidence for engineering review, never an approval."""
import re

from .integer_equivalence import Comparison, counterexample

TERM = r"(?:-?[0-9]{1,18}|[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*(?:\(\))?)"
GUARD = re.compile(
    rf"(?P<start>(?:(?:\}} )?else )?if |elif |return |[a-zA-Z_]\w*\s*:?=\s*)"
    rf"(?P<a>{TERM})\s*(?P<op>==|!=|>=|<=|>|<)\s*(?P<b>{TERM})(?P<end>[:;]|\s*\{{)?$")


def operands(match):
    left, right, op = match["a"], match["b"], match["op"]
    if left == right or left[0] in "-0123456789" and right[0] in "-0123456789":
        return
    if left[0] in "-0123456789":
        return [right], Comparison(op, int(left), swapped=True)
    if right[0] in "-0123456789":
        return [left], Comparison(op, int(right))
    return sorted((left, right)), Comparison(op, swapped=left > right)


def removed_branches(path, before, after):
    """Show equality-boundary effects of deleted Go conditionals, if execution reached them."""
    from .project_index import value

    def matching_nodes(root):
        pending = [root]
        while pending:
            node = pending.pop()
            pending.extend(reversed(node.named_children))
            if node.type != "if_statement" or node.child_by_field_name("initializer"):
                continue
            cond = value(node.child_by_field_name("condition"))
            guard = re.fullmatch(r"([a-zA-Z_]\w*)\s*(==|>=|<=)\s*(0|[1-9][0-9]{0,8})", cond)
            if not guard:
                continue
            block = value(node.child_by_field_name("consequence"))
            assignment = re.fullmatch(r"\{\s*(\w+)\s*(=|\+=|-=)\s*(0|[1-9][0-9]{0,8})\s*\}", block)
            if assignment and assignment[1] == guard[1]:
                yield node.start_point.row + 1, guard, assignment

    remaining = {(g[0], a[0]) for _, g, a in matching_nodes(after)}
    for line, guard, assignment in matching_nodes(before):
        if (guard[0], assignment[0]) in remaining:
            continue
        n, k = int(guard[3]), int(assignment[3])
        result = {"=": k, "-=": n-k, "+=": n+k}[assignment[2]]
        yield dict(path=path, original_line=line, condition=guard[0], assignment=assignment[0].strip("{} \t\n"),
                   when_reached={guard[1]: n}, old_result={guard[1]: result})


def comparisons(path, original, current):
    if len(original) != len(current):
        return
    for line, (before, after) in enumerate(zip(original, current), 1):
        if before == after or max(len(before), len(after)) > 256:
            continue
        a, b = GUARD.fullmatch(before.strip()), GUARD.fullmatch(after.strip())
        if not a or not b or a["start"] != b["start"] or a["end"] != b["end"]:
            continue
        old, new = operands(a), operands(b)
        if not old or not new or old[0] != new[0]:
            continue
        delta = counterexample(old[1], new[1])
        row = dict(path=path, line=line, before=a[0], after=b[0], domain="integer_values",
                   operands=dict(zip("xy", old[0])), equivalent=delta is None)
        if delta:
            row["difference"] = dict(inputs=delta["inputs"], before=delta["expected"], after=delta["actual"])
        yield row
