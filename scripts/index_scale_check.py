"""Time ProjectIndex and real Pyright on a disposable tree of cross-package Python calls."""
import argparse
import asyncio
import json
from pathlib import Path
import sys
import tempfile
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agentflow"))
from miao.lsp import LanguageServices
from miao.project_index import ProjectIndex


def write(root, path, text):
    (root / path).write_text(text, encoding="utf-8", newline="\n")


def quote(number):
    return f"def quote(quantity: int) -> int:\n    return quantity + {number}\n"


def generate(root, chains, target):
    for package in ("domain", "pricing", "receipts", "reports", "tests"):
        (root / package).mkdir()
        write(root, package + "/__init__.py", "")
    for i in range(chains):
        key = f"{i:03d}"
        write(root, f"domain/price_{key}.py", quote(i))
        write(root, f"pricing/order_{key}.py", f"from domain.price_{key} import quote\n\n"
              "def total(quantity: int) -> int:\n    return quote(quantity)\n")
        write(root, f"receipts/item_{key}.py", f"from pricing.order_{key} import total\n\n"
              "def receipt(quantity: int) -> str:\n    return str(total(quantity))\n")
        write(root, f"reports/report_{key}.py", f"from receipts.item_{key} import receipt\n\n"
              "def report(quantity: int) -> str:\n    return receipt(quantity)\n")
        write(root, f"tests/test_order_{key}.py", f"from receipts.item_{key} import receipt\n\n"
              f"def test_order():\n    assert receipt(1) == '{i + 1}'\n")
    value = int(target) + 1
    write(root, "tests/test_direct.py", f"from domain.price_{target} import quote\n\n"
          f"def test_direct():\n    assert quote(1) == {value}\n")
    write(root, "tests/test_deep.py", f"from reports.report_{target} import report\n\n"
          f"def test_deep():\n    assert report(1) == '{value}'\n")
    write(root, "tests/test_dynamic.py", "from importlib import import_module\n\n"
          f"def test_dynamic():\n    assert import_module('domain.price_{target}').quote(1) == {value}\n")


async def check(root, chains):
    lsp = LanguageServices()
    if "py" not in lsp.commands:
        raise SystemExit("Pyright requires a Node runtime and lsp/node_modules/pyright.")
    timings = {}

    def mark(label, start):
        timings[label] = round((perf_counter() - start) * 1000, 1)
        print(f"{label} {timings[label]:.1f} ms", flush=True)

    target, other = f"{chains // 2:03d}", f"{chains // 2 - 1:03d}"
    source, caller = f"domain/price_{target}.py", f"pricing/order_{target}.py"
    start = perf_counter()
    generate(root, chains, target)
    mark("generate", start)
    start = perf_counter()
    index = ProjectIndex(root)
    cold = index.refresh()
    mark("index_cold", start)
    assert cold["files"] == chains * 5 + 8 and cold["changed"] == cold["files"], cold
    start = perf_counter()
    hot = index.lookup("quote", source)
    mark("index_hot_lookup", start)
    assert hot["stats"]["changed"] == 0 and not hot["ambiguous"], hot["stats"]
    assert index.lookup("quote")["ambiguous"]
    direct = {"tests/test_direct.py", "tests/test_dynamic.py", caller}
    references = {r["path"] for r in hot["references"] if r["kind"] == "call"}
    actual = {row["path"] for row in index.related_tests([source])}
    expected = {"direct": "tests/test_direct.py", "three_hops": f"tests/test_order_{target}.py",
                "four_hops": "tests/test_deep.py", "dynamic": "tests/test_dynamic.py"}
    static = {"matched": [kind for kind, path in expected.items() if path in actual],
              "missed": [kind for kind, path in expected.items() if path not in actual],
              "unexpected_tests": sorted(actual - set(expected.values())),
              "missed_direct_calls": sorted(direct - references), "unexpected_calls": sorted(references - direct)}
    print("static", json.dumps(static), flush=True)
    assert set(static["matched"]) == set(expected) and not static["unexpected_tests"] and direct == references, static

    async def query(key, label):
        path = f"pricing/order_{key}.py"
        start = perf_counter()
        item = await lsp.query(index, path, 4, 12)
        mark(label, start)
        assert item["available"] and item["server"] == "pyright", item["reason"]
        assert item["diagnostics_ready"], "Pyright did not send diagnostics"
        assert [(d["path"], d["line"]) for d in item["definitions"]] == [(f"domain/price_{key}.py", 1)], item
        calls = {(r["path"], r["line"]) for r in item["references"]}
        # Pyright may omit the selected occurrence itself when returning references.
        assert any(p == path for p, _ in calls), calls
        allowed = {path, f"domain/price_{key}.py"}
        if key == target:
            assert ("tests/test_direct.py", 4) in calls, calls
            allowed.add("tests/test_direct.py")
        assert all(p in allowed for p, _ in calls), calls
        return item

    def errors(item):
        return [d for d in item["diagnostics"] if d["severity"] == "error"]

    try:
        first = await query(target, "pyright_cold")
        assert not errors(first) and "-> int" in first["hover"], first
        session = next(iter(lsp.sessions.values()))
        hot_result = await query(target, "pyright_hot")
        assert not errors(hot_result)
        start = perf_counter()
        definition = await lsp.query(index, source, 1, 5)
        mark("pyright_references", start)
        assert definition["available"] and not definition["truncated"], definition
        sites = {(r["path"], r["line"]) for r in definition["references"]}
        assert {(caller, 4), ("tests/test_direct.py", 4)} <= sites, sites
        assert all(p in direct | {source} for p, _ in sites), sites
        await query(other, "pyright_same_name")
        # Change only the imported source. The open caller must be rechecked.
        write(root, source, "def quote(quantity: int) -> str:\n    return str(quantity)\n")
        start = perf_counter()
        changed = index.refresh()
        mark("index_one_change", start)
        assert changed["changed"] == 1 and changed["removed"] == 0, changed
        broken = await query(target, "pyright_after_change")
        assert "-> str" in broken["hover"] and any(r["line"] == 4 for r in errors(broken)), broken
        write(root, source, quote(int(target)))
        fixed = await query(target, "pyright_after_fix")
        assert "-> int" in fixed["hover"] and not errors(fixed), fixed
        assert next(iter(lsp.sessions.values())) is session, "unexpected language server restart"
        return {"files": cold["files"], "symbols": cold["symbols"], "chains": chains,
                "changed": changed["changed"], "reference_paths": sorted({p for p, _ in sites}),
                "error_counts": [len(errors(item)) for item in (first, broken, fixed)],
                "related_tests": static, "timings_ms": timings}
    finally:
        await lsp.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chains", type=int, default=200, help="five Python files per chain plus eight shared files")
    args = parser.parse_args()
    if not 2 <= args.chains <= 1000:
        parser.error("--chains must be in 2..1000")
    with tempfile.TemporaryDirectory(prefix="miao-scale-") as temp:
        result = asyncio.run(check(Path(temp).resolve(), args.chains))
    print("PASS", json.dumps(result, ensure_ascii=False))
