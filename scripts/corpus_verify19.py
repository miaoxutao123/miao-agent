"""Reconstruct v0.19 comparison edits from pinned releases without executing project code."""
import argparse
import ast
from dataclasses import dataclass
import json
from pathlib import Path
import re
import sys
import tempfile

import corpus19 as suite

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agentflow"))
from miao.integer_equivalence import Comparison, IntegerDomain, REVERSE, branch_literals, counterexample
from miao.project_index import GRAMMARS, Parser


# Hash of the first complete format-aware run. An independent run can pin its own digest.
RECEIPT = "0c07ff76aedaf1ef60196d6e22cb44f0bf01ab492633bf8920ec9e6f9c5937c0"
RUST = {"bytes": "usize", "indexmap": "usize", "litemap": "usize", "num-traits": "i32",
        "png": "u8", "semver": "u64", "serde_json": "i32", "syn": "usize",
        "time": "i16", "winnow": "usize"}
NEAR = {"<": "<=", "<=": "<", ">": ">=", ">=": ">", "==": "!=", "!=": "=="}


def domain_for(row):
    if row["lang"] == "py":
        return "integer", IntegerDomain()
    if row["lang"] == "go":
        return "int64", IntegerDomain(64)
    kind = RUST[row["name"]]
    bits = 64 if kind == "usize" else int(kind[1:])
    return kind, IntegerDomain(bits, signed=kind.startswith("i"))


@dataclass(frozen=True)
class Expression:
    left: str
    op: str
    right: str

    def text(self):
        return f"{self.left} {self.op} {self.right}"

    def comparison(self, candidate):
        if candidate.left == self.left:
            swapped, other = False, candidate.right
        elif candidate.right == self.left:
            swapped, other = True, candidate.left
        else:
            raise ValueError("left operand changed")
        # Only literal right bounds may change. Preserve all dynamic operand spellings.
        if re.fullmatch(r"-?\d+", self.right):
            if not re.fullmatch(r"-?\d+", other):
                raise ValueError("unverified arithmetic bound")
            value = int(other)
        elif self.right == other:
            value = None
        else:
            raise ValueError("dynamic operand changed")
        return Comparison(candidate.op, value, swapped)


def extract(source, lang, line):
    """Reparse the whole temporary file and select the labeled expression from the syntax tree."""
    data = source.read_bytes()
    if lang == "py":
        root = ast.parse(data)
        node, = (n for n in ast.walk(root) if isinstance(n, ast.Compare) and n.lineno == n.end_lineno == line)
        if len(node.ops) != 1:
            raise ValueError("chained comparison")
        segment = data.splitlines()[line-1][node.col_offset:node.end_col_offset].decode()
    else:
        root = Parser(GRAMMARS[lang]).parse(data).root_node
        if root.has_error:
            raise ValueError("invalid source syntax")
        raw = data.splitlines()[line-1].decode()
        token, = suite.COMPARISON.finditer(raw)
        col = len(raw[:token.start("op")].encode())
        op = root.descendant_for_point_range((line-1, col), (line-1, col+1))
        node = op.parent
        if node.type != "binary_expression" or node.child_by_field_name("operator") != op:
            raise ValueError("not a comparison operator")
        segment = node.text.decode()
    return Expression(*suite.COMPARISON.split(segment))


def replay(source, meta, case, files, sample, refine):
    path, line, original, bad, *_ = case
    lang = meta["lang"]
    target = source / path
    target.parent.mkdir(parents=True, exist_ok=True)
    lines = files[path]
    modified = lines[line-1]
    if not sample["line_hit"]:
        raise ValueError("this replay expects a proposal at each verified site")
    kind, domain = domain_for(meta)
    target.write_bytes(("\n".join(lines) + "\n").encode())
    seed = extract(target, lang, line)
    if seed.op != bad or modified.count(seed.text()) != 1:
        raise ValueError("mismatched mutation")
    ref = Expression(seed.left, original, seed.right)
    predicate = ref.comparison(ref)

    local_values = None
    if refine and lang == "py" and predicate.constant is not None:
        local_values = branch_literals(target.read_bytes(), line, ref.left)

    def apply(expr):
        lines[line-1] = modified.replace(seed.text(), expr.text())
        target.write_bytes(("\n".join(lines) + "\n").encode())
        parsed = extract(target, lang, line)
        if parsed != expr:
            raise ValueError("comparison did not round-trip")
        evidence = counterexample(predicate, ref.comparison(parsed), domain)
        return dict(expression=parsed.text(), witness=evidence, equivalent=evidence is None,
                    sha256=suite.digest(target.read_bytes()))

    # Apply the model's exact operator to the seeded file. Reconstruct every control separately.
    baseline = apply(ref)
    proposed = apply(Expression(seed.left, sample["proposal"]["op"], seed.right))
    swapped = apply(Expression(seed.right, REVERSE[original], seed.left))
    negative = apply(Expression(seed.left, NEAR[original], seed.right))
    shift = predicate.shifted(domain)
    shifted = apply(Expression(seed.left, shift.op, str(shift.constant))) if shift else None
    if not (baseline["equivalent"] and swapped["equivalent"] and negative["witness"]
            and (not shifted or shifted["equivalent"])):
        raise ValueError("failed equivalence control")
    extension = {}
    if local_values:
        submitted = Comparison(sample["proposal"]["op"], predicate.constant)
        witness = counterexample(predicate, submitted, domain, possibilities=local_values)
        extension = dict(branch_values=local_values, local_equivalent=witness is None, local_witness=witness)
    return dict(name=meta["name"], repo=meta["repo"], path=path, line=line, domain=kind, **extension,
                request_id=sample["request_id"], reference=baseline, proposal=proposed, swapped=swapped,
                shifted=shifted, negative=negative, original_score=sample["fixed"])


def verify(data, expected=RECEIPT, *, refine=False):
    digest = suite.digest(data)
    if digest != expected:
        raise ValueError("receipt digest mismatch")
    report = json.loads(data)
    count = len(suite.CASES)
    if not (report["schema"] == "miao.corpus19" and report["mode"] == "strata" and report["complete"]
            and report["manifest_sha256"] == suite.MANIFEST_HASH
            and report["planned"] == len(report["samples"]) == count
            and len({s["request_id"] for s in report["samples"]}) == count
            and report["metrics"] == suite.score(report["samples"], True)):
        raise ValueError("incomplete or inconsistent receipt")
    rows = []
    with tempfile.TemporaryDirectory(prefix="Miao predicate ") as tmp:
        for sample, (meta, files, case) in zip(report["samples"], suite.snapshots(), strict=True):
            clean, _ = suite.prepare(meta, files, case)
            fields = clean | suite.grade(clean, sample["proposal"])
            if sample["model"] != "qwen4" or any(sample[key] != value for key, value in fields.items()):
                raise ValueError("source, prompt or original score changed for " + meta["name"])
            rows.append(replay(Path(tmp) / meta["name"], meta, case, files, sample, refine))
    metrics = dict(total=len(rows), equivalent=sum(r["proposal"]["equivalent"] for r in rows),
                   disagreements=sum(r["proposal"]["equivalent"] != r["original_score"] for r in rows),
                   swapped=sum(r["swapped"]["equivalent"] for r in rows),
                   shifted=sum(r["shifted"] is not None for r in rows),
                   negative_witnesses=sum(not r["negative"]["equivalent"] for r in rows))
    if refine:
        metrics["branch_constrained"] = sum("branch_values" in r for r in rows)
        metrics["with_local_constraints"] = sum(r.get("local_equivalent", r["proposal"]["equivalent"]) for r in rows)
    return dict(schema="miao.corpus19.replay", receipt_sha256=digest, manifest_sha256=suite.MANIFEST_HASH,
                machine_bits=64, metrics=metrics, samples=rows)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--input", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--sha256", default=RECEIPT, help="expected SHA-256 of a separate complete report")
    cli.add_argument("--refine", action="store_true", help="also report proven local integer branches")
    args = cli.parse_args()
    result = verify(args.input.read_bytes(), args.sha256, refine=args.refine)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    print(result["metrics"])
