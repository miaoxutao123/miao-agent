"""Compare paired, language-independent observations. No evaluator executes a submitted command."""
from collections import Counter
from hashlib import sha256
import json


def wire(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(wire(value).encode()).hexdigest()


def difference(expected, actual, path="$"):
    """Report the first structural difference, preserving JSON types and element order."""
    if type(expected) is not type(actual):
        return path, "type"
    if isinstance(expected, list):
        for i, (left, right) in enumerate(zip(expected, actual)):
            if delta := difference(left, right, f"{path}[{i}]"):
                return delta
        if len(expected) != len(actual):
            return path, "length"
    elif isinstance(expected, dict):
        if expected.keys() != actual.keys():
            return path, "keys"
        for key in sorted(expected):
            if delta := difference(expected[key], actual[key], f"{path}.{key}"):
                return delta
    elif expected != actual:
        return path, "value"


def minimize(text, reproduces, limit=80):
    """Delta debugging with a fixed probe budget. The predicate owns failure identity."""
    if not reproduces(text):
        raise ValueError("failure is not reproducible")
    tries, n = 0, 2
    while text and tries < limit:
        width = (len(text) + n - 1) // n
        for i in range(0, len(text), width):
            shorter = text[:i] + text[i + width:]
            tries += 1
            if reproduces(shorter):
                text, n = shorter, max(2, n-1)
                break
            if tries >= limit:
                break
        else:
            if n >= len(text):
                break
            n = min(len(text), n * 2)
    return text, tries


class Suite:
    """Ordered evidence fingerprint covers case identity, inputs, oracle and candidate."""
    def __init__(self, name, bindings):
        self.name = name
        self.bindings = bindings
        self.fingerprint = sha256(wire([name, bindings]).encode())
        self.cases, self.modules, self.failures = set(), {}, []

    def check(self, group, case, data, expected, actual, *, property_check=False):
        key = group, case
        if key in self.cases:
            raise ValueError("duplicate semantic case")
        self.cases.add(key)
        row = self.modules.setdefault(group, Counter(total=0, passed=0, failed=0, properties=0))
        row["total"] += 1
        row["properties"] += int(property_check)
        left, right = digest(expected), digest(actual)
        self.fingerprint.update(wire([key, digest(data), left, right, property_check]).encode())
        if left == right:
            row["passed"] += 1
            return True
        row["failed"] += 1
        delta = difference(expected, actual) or ("$", "representation")
        self.failures.append({"group": group, "case": case, "path": delta[0], "reason": delta[1],
                              "input_sha256": digest(data), "expected": left, "actual": right})
        return False

    def report(self):
        if not self.cases:
            raise ValueError("empty semantic suite")
        return {"schema":"miao.semantic.v1", "suite":self.name, "bindings":self.bindings,
                "fingerprint":self.fingerprint.hexdigest(), "groups":self.modules,
                "examples":self.failures[:12], **totals(self.modules)}


def totals(groups):
    if not isinstance(groups, dict) or not groups:
        raise ValueError("missing semantic groups")
    result = Counter(total=0, passed=0, failed=0, properties=0)
    for row in groups.values():
        if not isinstance(row, dict) or any(type(row.get(k)) is not int or row[k] < 0 for k in result):
            raise ValueError("invalid semantic counters")
        if not row["total"] or row["passed"] + row["failed"] != row["total"] or row["properties"] > row["total"]:
            raise ValueError("inconsistent semantic counters")
        for k in result:
            result[k] += row[k]
    return dict(result)
