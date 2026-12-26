"""Independent energy-report checks. Execution requires a manually reviewed four-file pin."""
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time

from project_b5 import CORE, ENTRY, g


# Expected outcomes stay in the parent. No model request is made during verification.
DRIVER = """
import contextlib, datetime, json, os, sys
cases = json.load(sys.stdin)
sys.path.insert(0, os.getcwd())
results = []
with contextlib.redirect_stdout(sys.stderr):
    for op, args in cases:
        try:
            if op == "parse":
                import meter
                value = meter.parse(*args)
                if type(value) is not list or any(type(v) is not tuple or len(v) != 4 or
                        type(v[1]) is not datetime.datetime or type(v[2]) is not datetime.datetime for v in value):
                    raise TypeError("invalid structure")
                value = [[d, a.isoformat(), b.isoformat(), w] for d, a, b, w in value]
            elif op == "daily":
                import billing
                rows = [(d, datetime.datetime.fromisoformat(a), datetime.datetime.fromisoformat(b), w)
                        for d, a, b, w in args[0]]
                value = billing.daily(rows, args[1])
                if type(value) is not list:
                    raise TypeError()
            elif op == "summarize":
                import report
                value = report.summarize(*args)
                if type(value) is not dict or type(value.get("daily")) is not list:
                    raise TypeError()
            elif op == "streaks":
                import alerts
                value = alerts.streaks(*args)
                if type(value) is not list:
                    raise TypeError()
            else:
                raise RuntimeError()
            results.append({"value": json.loads(json.dumps(value, allow_nan=False))})
        except Exception as exc:
            results.append({"error": type(exc).__name__})
print(json.dumps(results,ensure_ascii=True))
"""
HEADER = "device,start,end,watts\n"


def invoice(device, day, energy, cents):
    return dict(device=device, day=day, watt_minutes=energy, cents=cents)


def core_cases():
    a, b, c = "2024-02-29 23:00", "2024-03-01 00:00", "2024-03-01 01:00"
    basic = f"A,{a},{b},1000\n"
    pair = HEADER + f"B,{b},{c},1000\n" + basic
    raw = '\ufeff' + (HEADER + f'"x,2",{a},{b},0002\n"x,2",{a},{b},2\n' + basic +
                       f"A,{b},{c},0\n").replace("\n", "\r\n")
    x, y, z = "2024-02-29T23:00:00", "2024-03-01T00:00:00", "2024-03-01T01:00:00"
    yield "parse_empty", "parse", [HEADER], []
    yield "parse_bom_quoted_sorted_dedup_touching", "parse", [raw], [
        ["A", x, y, 1000], ["A", y, z, 0], ["x,2", x, y, 2]]
    for name, text in {
        "header": HEADER.replace("watts", "W") + basic,
        "blank_line": HEADER + basic + "\n",
        "extra_value": HEADER + basic.rstrip() + ",unexpected",
        "csv_quote": HEADER + f'"A"oops,{a},{b},1000\n',
        "name_padding": HEADER + " " + basic,
        "missing_device": HEADER + basic[1:],
        "calendar": HEADER + basic.replace("2024-02-29", "2023-02-29"),
        "time_format": HEADER + basic.replace("-02-", "-2-"),
        "nonpositive_duration": HEADER + basic.replace(a, b),
        "non_ascii_digits": HEADER + basic.replace("1000", "１０００"),
        "signed_value": HEADER + basic.replace("1000", "+1"),
        "watt_limit": HEADER + basic.replace("1000", "1000001"),
        "conflicting_duplicate": HEADER + basic + basic.replace("1000", "123"),
        "overlap_unsorted": HEADER + f"A,2024-02-29 23:30,{c},10\n" + basic,
    }.items():
        yield "reject_" + name, "parse", [text], ValueError
    split = [["A", "2024-02-29 23:45", "2024-03-01 00:15", 1000], ["B", b, c, 0]]
    yield "split_midnight_and_zero", "daily", [split, 10], [
        invoice("A", "2024-02-29", 15000, 3), invoice("A", "2024-03-01", 15000, 3),
        invoice("B", "2024-03-01", 0, 0)]
    yield "end_at_midnight_long", "daily", [[["D", "2024-02-28 00:00", b, 60]], 10], [
        invoice("D", "2024-02-28", 86400, 14), invoice("D", "2024-02-29", 86400, 14)]
    tiny = [["A", b, "2024-03-01 00:01", 15000], ["A", "2024-03-01 00:03", "2024-03-01 00:04", 15000]]
    yield "aggregate_before_rounding", "daily", [tiny, 1], [invoice("A", "2024-03-01", 30000, 1)]
    yield "exact_large_price", "daily", [[["A", a, b, 1000]], 2**54 + 1], [
        invoice("A", "2024-02-29", 60000, 2**54 + 1)]
    for kind, value in (("bool", False), ("negative", -1), ("fraction", 1.25)):
        yield "price_" + kind, "daily", [[], value], ValueError
    bills = [invoice("A", "2024-02-29", 60000, 7), invoice("B", "2024-03-01", 60000, 7)]
    yield "summary_empty", "summarize", [HEADER, 0], dict(daily=[], total_cents=0, peak=None)
    yield "summary_dedup_and_tie", "summarize", [pair + basic, 7], dict(daily=bills, total_cents=14, peak=bills[0])
    yield "summary_strict", "summarize", [HEADER + basic + basic.replace("1000", "-1"), 5], ValueError


def delta_cases():
    def usage(device, day, watts=1000):
        return f"{device},{day} 09:00,{day} 10:00,{watts}\n"

    def streak(device, first, last, cents):
        return dict(device=device, first=first, last=last, cents=cents)

    days = ["2024-02-28", "2024-02-29", "2024-03-01", "2024-03-02", "2024-03-03"]
    full = HEADER + "".join(usage("A", d) for d in reversed(days))
    cut = HEADER + "".join(usage("A", d, 500 if i == 2 else 1000) for i, d in enumerate(days))
    missing = full.replace(usage("A", days[2]), "")
    two = [streak("A", days[0], days[1], 20), streak("A", days[3], days[4], 20)]
    yield "leap_year_maximal", "streaks", [full, 10, 5], [streak("A", days[0], days[-1], 50)]
    yield "equal_threshold_breaks", "streaks", [cut, 10, 5], two
    yield "missing_day_breaks", "streaks", [missing, 10, 5], two
    mixed = missing + usage("B", days[0]) + usage("B", days[3]) + usage("B", days[4])
    yield "multiple_devices_drop_singleton", "streaks", [mixed, 10, 5], two + [streak("B", days[3], days[4], 20)]
    yield "none_over", "streaks", [full, 10, 10], []
    yield "invalid_input", "streaks", ["broken", 10, 0], ValueError
    yield "invalid_price", "streaks", [HEADER, -1, 0], ValueError
    for kind, value in (("negative", -1), ("fraction", 1.5), ("bool", True)):
        yield "threshold_" + kind, "streaks", [HEADER, 10, value], ValueError


def checked(base, pin):
    if not re.fullmatch("[a-f0-9]{64}", pin):
        raise ValueError("expected manual SHA-256")
    meta, answers, count, chain, issue = g.replay(base)
    if (issue or len(answers) != len(g.STAGES) or not meta["cloud"] or meta["kimi_proxy"] != g.PROXY
            or not secrets.compare_digest(g.bundle(answers)[1], pin)):
        raise ValueError("unreviewed or incomplete package")
    g.materialize(base, answers, chain)
    return {name: answers[name].encode() for name in ENTRY}, chain, count


def run(base, source, cases):
    with tempfile.TemporaryDirectory(dir=base, prefix="reviewed-") as tmp:
        root = g.safe(Path(tmp), True)
        for name, data in source.items():
            g.fresh(root / name, data)
        env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR", "LANG"}}
        env.update(TEMP=str(root), TMP=str(root), HOME=str(root), USERPROFILE=str(root))
        child = subprocess.run([sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c", DRIVER],
                               cwd=root, input=g.encode([[op, args] for _, op, args, _ in cases]), env=env,
                               capture_output=True, timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if child.returncode or len(child.stdout) > 512000:
            raise ValueError("verification child failed")
        return json.loads(child.stdout)


def grade(cases, results):
    checks = []
    for (name, _, _, expected), actual in zip(cases, results, strict=True):
        target = {"error": "ValueError"} if expected is ValueError else {"value": expected}
        checks.append(dict(name=name, passed=g.encode(target) == g.encode(actual)))
    return dict(passed=sum(c["passed"] for c in checks), total=len(checks), checks=checks)


def verify(base, pin):
    source, chain, attempts = checked(base, pin)
    report = dict(schema="miao.project.energy.verification.v1", reviewed_sha256=pin, checkpoint=chain,
                  verifier_sha256=g.digest(Path(__file__).read_bytes()), attempts=attempts)
    for key, names, cases in (("core", CORE, list(core_cases())), ("increment", ENTRY, list(delta_cases()))):
        results = run(base, {name: source[name] for name in names}, cases)
        report[key] = grade(cases, results)
    receipt = base / f"acceptance-{time.time_ns()}.json"
    g.fresh(receipt, g.encode(report))
    return report, receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--reviewed-sha256", required=True)
    args = parser.parse_args()
    report, path = verify(g.folder(args.run), args.reviewed_sha256)
    print(path)
    for section in ("core", "increment"):
        row = report[section]
        print(section, row["passed"], "/", row["total"], [c["name"] for c in row["checks"] if not c["passed"]])
    if any(report[s]["passed"] != report[s]["total"] for s in ("core", "increment")):
        raise SystemExit(1)
