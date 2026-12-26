"""Inspect or explicitly exercise the reviewed synthetic Tk application in a fresh directory."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time

import greenfield_b3 as g
import greenfield_b3_verify as verifier

# Run real Tk callbacks with the native dialogs replaced by synthetic owner choices.
DRIVER = """
import contextlib, json, os, sys, tkinter as tk
from tkinter import ttk, filedialog, messagebox
roots, errors, confirms, snapshots = [], [], [], {}
init = tk.Tk.__init__
def hidden(root, *args, **kwargs):
    init(root, *args, **kwargs)
    root.withdraw()
    roots.append(root)
def confirm(*args, **kwargs):
    answer = len(confirms) == 1
    confirms.append(answer)
    return answer
tk.Tk.__init__ = hidden
tk.Misc.mainloop = lambda *a, **kw: None
tk.mainloop = lambda *a, **kw: None
tk.Tk.report_callback_exception = lambda r, kind, value, trace: errors.append(kind.__name__ + ': ' + str(value))
filedialog.askopenfilename = lambda *a, **kw: os.path.abspath('sample.json')
messagebox.showerror = lambda *a, **kw: errors.append(str(a))
messagebox.showinfo = messagebox.showwarning = lambda *a, **kw: None
messagebox.askyesno = messagebox.askokcancel = confirm
sys.path.insert(0, os.getcwd())
db = os.path.abspath('probe.sqlite3')
def restrict_db(event, args):
    if event == 'sqlite3.connect' and os.path.realpath(args[0]) != os.path.realpath(db):
        raise ValueError('only the temporary synthetic database may be opened')
sys.addaudithook(restrict_db)
def children(widget):
    for c in widget.winfo_children():
        yield c
        yield from children(c)
with contextlib.redirect_stdout(sys.stderr):
    import app, archive
    if roots:
        raise ValueError('window created during import')
    if os.path.exists(db):
        raise ValueError('expected a new database')
    app.main(db)
    root, = roots
    root.update()
    widgets = list(children(root))
    entry = next(w for w in widgets if isinstance(w, (ttk.Entry, tk.Entry)))
    box = next(w for w in widgets if isinstance(w, tk.Listbox))
    text = next(w for w in widgets if isinstance(w, tk.Text))
    def click(label):
        if label == '删除':
            selected, = box.curselection()
            if 'Orchid' not in box.get(selected):
                raise ValueError('expected synthetic deletion target')
        buttons = [w for w in widgets if isinstance(w, (tk.Button, ttk.Button))]
        exact = [w for w in buttons if w.cget('text') == label]
        button, = exact or [w for w in buttons if w.cget('text').startswith(label)]
        button.invoke()
        root.update()
    def search(query):
        entry.delete(0, tk.END)
        if query:
            entry.insert(0, query)
        root.update()
    def save(name):
        rows = archive.search(db)
        snapshots[name] = dict(labels=list(box.get(0, tk.END)), detail=text.get('1.0', 'end-1c'),
                               stored={row['source']: row['favorite'] for row in rows})
    click('导入')
    save('import')
    search('北岸')
    save('search')
    click('收藏')
    save('favorite')
    search('no-match-842')
    save('empty')
    search('Orchid')
    click('删除')
    save('cancel')
    click('删除')
    save('delete')
    search('')
    save('remaining')
    root.destroy()
print(json.dumps(dict(snapshots=snapshots, errors=errors, confirms=confirms), ensure_ascii=True))
"""


def evaluate(data):
    rows = data["snapshots"]
    imported, selection = rows["import"], rows["search"]
    remaining = rows["remaining"]
    marked = {"claude": True, "chatgpt": False}
    checks = {
        "ui_import": len(imported["labels"]) == 2 and imported["stored"] == {"claude": False, "chatgpt": False},
        "ui_query_read": (len(selection["labels"]) == 1 and "Orchid" in selection["labels"][0]
                          and "北岸" in selection["detail"] and "第二段" in selection["detail"]),
        "ui_favorite": rows["favorite"]["stored"] == marked,
        "ui_clear_stale": not rows["empty"]["labels"] and not rows["empty"]["detail"].strip(),
        "ui_cancel_delete": (data["confirms"][:1] == [False] and rows["cancel"]["stored"] == marked
                             and len(rows["cancel"]["labels"]) == 1 and "北岸" in rows["cancel"]["detail"]),
        "ui_confirm_delete": (data["confirms"] == [False, True] and rows["delete"]["stored"] == {"chatgpt": False}
                              and not rows["delete"]["labels"] and not rows["delete"]["detail"].strip()),
        "ui_other_source": (len(remaining["labels"]) == 1 and "行程" in remaining["labels"][0]
                            and "海风" in remaining["detail"] and "wrong-branch" not in remaining["detail"]),
        "ui_no_errors": not data["errors"],
    }
    return [dict(name=k, passed=v) for k, v in checks.items()]


def library_source():
    root = g.safe(g.ROOT / "library", True)
    source = {name: g.read(root / name) for name in g.FILES}
    hashes, digest = g.bundle({name: content.decode("utf8") for name, content in source.items()})
    return source, hashes, digest


def run_ui(work, source):
    g.fresh(work / "sample.json", g.encode(verifier.datasets()))
    env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR", "LANG"}}
    env.update(TEMP=str(work), TMP=str(work), HOME=str(work), USERPROFILE=str(work))
    for name, data in source.items():
        if g.read(work / name) != data:
            raise ValueError("source changed")
    child = subprocess.run([sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c", DRIVER], cwd=work,
                           env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=15,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if child.returncode:
        raise ValueError("Tk child failed: " + child.stderr[-2000:].decode("utf8", errors="replace"))
    return json.loads(child.stdout)


def assess_reviewed(source, pin, base, origin, core):
    if not secrets.compare_digest(pin, g.digest(g.encode({name: g.digest(source[name]) for name in g.FILES}))):
        raise ValueError("reviewed bundle SHA256 does not match")
    records, details = [], {}
    if core:
        with tempfile.TemporaryDirectory(dir=base, prefix="core-") as tmp:
            work = g.safe(Path(tmp), True)
            for name in g.FILES:
                g.fresh(work / name, source[name])
            records.extend(verifier.assess(lambda ops: verifier.invoke(work, source, ops),
                                           lambda: g.read(work / "probe.sqlite3").startswith(b"SQLite format 3\x00")))
    try:
        with tempfile.TemporaryDirectory(dir=base, prefix="ui-") as tmp:
            work = g.safe(Path(tmp), True)
            for name in g.FILES:
                g.fresh(work / name, source[name])
            details = run_ui(work, source)
            records.extend(evaluate(details))
    except (OSError, KeyError, ValueError, TypeError, IndexError, subprocess.TimeoutExpired) as exc:
        records.append(dict(name="ui_flow", passed=False, detail=str(exc)[:2200]))
    report = {"schema": "miao.greenfield.tk.beta3.v1", "reviewed_sha256": pin, "origin": origin,
              "ui_verifier_sha256": g.digest(Path(__file__).read_bytes()), "core": core,
              "core_verifier_sha256": g.digest(Path(verifier.__file__).read_bytes()), "observations": details,
              "checks": records, "passed": all(c["passed"] for c in records)}
    receipt = base / f"ui-acceptance-{time.time_ns()}.json"
    g.fresh(receipt, g.encode(report))
    return report, receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--run", help="original draft or rework name")
    group.add_argument("--library", action="store_true", help="read only the three fixed files in library/")
    approval = parser.add_mutually_exclusive_group(required=True)
    approval.add_argument("--status", action="store_true", help="inspect library hashes without execution")
    approval.add_argument("--reviewed-sha256", metavar="APPROVED_BUNDLE_SHA256")
    parser.add_argument("--core", action="store_true", help="also run the independent core checks")
    args = parser.parse_args()
    try:
        if args.library:
            source, hashes, pin = library_source()
            if args.status:
                print(g.encode(dict(files=hashes, bundle_sha256=pin)).decode("utf8"))
                return
            if not secrets.compare_digest(args.reviewed_sha256, pin):
                parser.error("reviewed library SHA256 does not match")
            base = g.folder("library-" + str(time.time_ns()), True)
            origin = "library"
        else:
            if args.status:
                parser.error("use --library with --status or inspect the original run's candidate.json")
            base = g.folder(args.run)
            source, origin = verifier.checked(base, args.reviewed_sha256)
        result, path = assess_reviewed(source, args.reviewed_sha256, base, origin, args.core)
    except (KeyError, ValueError, OSError, TypeError) as exc:
        parser.exit(1, f"{type(exc).__name__}: {exc}\n")
    print(path)
    for row in result["checks"]:
        print("PASS" if row["passed"] else "FAIL", row["name"])
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
