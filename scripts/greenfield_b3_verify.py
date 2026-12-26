"""Run independent synthetic acceptance ONLY after manual review of all three SHA-bound files."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time

import greenfield_b3 as draft

# This trusted adapter only accepts operations constructed below. No source paths, shell commands,
# assertions or expected results are obtained from the candidate or supplied to project/propose.
DRIVER = """
import contextlib, json, os, sys
ops = json.load(sys.stdin)
db = os.path.abspath('probe.sqlite3')
sys.path.insert(0, os.getcwd())
out = []
with contextlib.redirect_stdout(sys.stderr):
    import archive
    for name, *args in ops:
        if name == 'search':
            out.append(archive.search(db, *args))
        elif name == 'import':
            archive.import_data(db, *args)
        elif name == 'reject':
            try:
                archive.import_data(db, *args)
            except ValueError:
                out.append('rejected')
            else:
                out.append('accepted')
        elif name == 'favorite':
            archive.set_favorite(db, *args)
        elif name == 'delete':
            archive.delete(db, *args)
        elif name == 'ui':
            import tkinter as tk
            init = tk.Tk.__init__
            roots = []
            def hidden(root, *a, **kw):
                init(root, *a, **kw)
                root.withdraw()
                roots.append(root)
            tk.Tk.__init__ = hidden
            tk.Misc.mainloop = lambda *a, **kw: None
            tk.mainloop = lambda *a, **kw: None
            import app
            if roots:
                raise ValueError('window created during import')
            app.main(db)
            def widgets(root):
                for widget in root.winfo_children():
                    yield widget.winfo_class()
                    yield from widgets(widget)
            out.append([kind for r in roots for kind in widgets(r)])
            for root in roots:
                root.destroy()
        else:
            raise ValueError('unexpected operation')
print(json.dumps(out, ensure_ascii=True, allow_nan=False))
"""


def datasets():
    claude = dict(uuid="shared", name="Orchid 会话", chat_messages=[
        dict(sender="human", text="节能 70%\n细节"),
        dict(sender="assistant", text="", content=[dict(type="text", text="北岸"),
                                                  dict(type="image", text="unwanted"),
                                                  dict(type="text", text="第二段")])])
    chatgpt = dict(id="shared", title="行程", current_node="final", mapping={
        "final": dict(parent="question", message=dict(author=dict(role="assistant"),
                      content=dict(parts=["O'Brien", {"asset_pointer": "omit-attachment"}, "海风"]))),
        "root": dict(parent=None, message=None),
        "other": dict(parent="question", message=dict(author=dict(role="assistant"), content=dict(parts=["wrong-branch"]))),
        "question": dict(parent="root", message=dict(author=dict(role="user"), content=dict(parts=["Sun_Rise"])))})
    return claude, chatgpt


def checked(base, pin):
    if (base / "rework.json").exists():
        from greenfield_b3_rework import process
        answers, checkpoint, _ = process(base)
        problem = ""
    else:
        _, answers, _, checkpoint, problem = draft.replay(base)
    if problem or len(answers) != len(draft.STAGES):
        raise ValueError("incomplete run")
    evidence = draft.materialize(base, answers, checkpoint)
    if not secrets.compare_digest(evidence["bundle_sha256"], pin):
        raise ValueError("reviewed SHA256 does not match")
    # Copy from the verified in-memory transcript, never run a mutable file from the user's project.
    return {name: answers[name].encode() for name in draft.FILES}, checkpoint


def invoke(work, source, ops):
    draft.safe(work, True)
    for name, content in source.items():
        if draft.read(work / name) != content:
            raise ValueError("test copy changed")
    db = work / "probe.sqlite3"
    if db.exists():
        draft.safe(db)
    env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR", "LANG"}}
    env.update(TEMP=str(work), TMP=str(work), HOME=str(work), USERPROFILE=str(work))
    call = subprocess.run([sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c", DRIVER],
                          cwd=work, env=env, input=draft.encode(ops), capture_output=True, timeout=10,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if call.returncode:
        raise ValueError("child failed: " + call.stderr[-1800:].decode("utf8", errors="replace"))
    output = json.loads(call.stdout)
    if not isinstance(output, list):
        raise ValueError("invalid output format")
    return output


def results(rows):
    if not isinstance(rows, list):
        raise ValueError("expected search to return a list")
    table = {}
    for row in rows:
        if (not isinstance(row, dict) or not all(isinstance(row.get(k), str) for k in ("id", "source", "title", "text"))
                or type(row.get("favorite")) is not bool):
            raise ValueError("invalid result fields or favorite type")
        key = row["source"], row["id"]
        if key in table:
            raise ValueError("duplicate identity")
        table[key] = row
    return table


def ordered(text, *parts):
    position = 0
    for part in parts:
        found = text.find(part, position)
        if found < 0:
            return False
        position = found + len(part)
    return True


def assess(call, sqlite_file, ui_smoke=False):
    """Each call uses a new interpreter. Only this parent process computes the assertions."""
    records = []
    a, b = datasets()
    left, right = ("claude", "shared"), ("chatgpt", "shared")

    def check(name, test):
        try:
            if not test():
                raise ValueError("unexpected behavior")
        except (ValueError, TypeError, KeyError, IndexError, OSError, subprocess.TimeoutExpired) as exc:
            records.append(dict(name=name, passed=False, detail=str(exc)[:2100]))
        else:
            records.append(dict(name=name, passed=True))

    def read_all():
        return results(call([["search"]])[0])

    def check_messages():
        rows = read_all()
        x, y = rows[left], rows[right]
        return (set(rows) == {left, right} and not x["favorite"] and not y["favorite"]
                and x["title"] == a["name"] and y["title"] == b["title"]
                and ordered(x["text"], "human", "70%", "细节", "assistant", "北岸", "第二段")
                and "unwanted" not in x["text"] and "wrong-branch" not in y["text"]
                and ordered(y["text"], "user", "Sun_Rise", "assistant", "O'Brien", "海风")
                and "omit-attachment" not in y["text"])

    def search():
        queries = {"orCHid": {left}, "北岸": {left}, "sun_ri": {right}, "海风": {right}, "%": {left},
                   "_": {right}, "O'Brien": {right}, "wrong-branch": set(), "missing-766": set()}
        actual = call([["search", q] for q in queries])
        return len(actual) == len(queries) and all(set(results(rows)) == expected
                                                  for rows, expected in zip(actual, queries.values()))

    def update():
        call([["favorite", *left, True]])
        call([["import", [a | {"name": "新版", "chat_messages": [dict(sender="human", text="山谷")]}, b]]])
        rows = read_all()
        return (set(rows) == {left, right} and rows[left]["favorite"] and not rows[right]["favorite"]
                and rows[left]["title"] == "新版" and "山谷" in rows[left]["text"] and "北岸" not in rows[left]["text"])

    def invalid(data):
        old = read_all()
        extra = a | {"uuid": "do-not-commit"}
        return call([["reject", [extra, data]]]) == ["rejected"] and old == read_all()

    def unstar():
        call([["favorite", *left, False]])
        return not read_all()[left]["favorite"]

    def delete():
        before = read_all()
        call([["delete", *left]])
        return read_all() == {right: before[right]}

    def gui():
        kinds = {s.lower() for s in call([["ui"]])[0]}
        if "tentry" in kinds:
            kinds.add("entry")
        return {"entry", "text"} <= kinds and bool({"listbox", "treeview"} & kinds)

    check("empty_database", lambda: read_all() == {})
    check("mixed_import", lambda: call([["import", [a, b]]]) == [] and sqlite_file())
    check("restart_roles_branch_blocks", check_messages)
    check("literal_search_unicode_quotes", search)
    check("deduplicate_update_keep_favorite", update)
    check("missing_id_atomic", lambda: invalid({k: v for k, v in a.items() if k != "uuid"}))
    check("broken_branch_atomic", lambda: invalid(b | {"current_node": "absent"}))
    cycle = b | {"mapping": b["mapping"] | {"root": {"parent": "final", "message": None}}}
    check("cycle_atomic", lambda: invalid(cycle))
    check("favorite_off_after_restart", unstar)
    check("delete_only_one_source", delete)
    if ui_smoke:
        check("tk_widget_smoke", gui)
    return records


def verify(base, pin, ui_smoke=False):
    source, checkpoint = checked(base, pin)
    with tempfile.TemporaryDirectory(dir=base, prefix="verify-") as tmp:
        work = draft.safe(Path(tmp), True)
        for name, code in source.items():
            draft.fresh(work / name, code)
        records = assess(lambda ops: invoke(work, source, ops),
                         lambda: draft.read(work / "probe.sqlite3").startswith(b"SQLite format 3\x00"), ui_smoke)
    report = {"schema": "miao.greenfield.acceptance.beta3.v1", "checkpoint": checkpoint,
              "reviewed_sha256": pin, "verifier_sha256": draft.digest(Path(__file__).read_bytes()),
              "ui_smoke": ui_smoke, "checks": records, "passed": all(c["passed"] for c in records)}
    receipt = base / f"acceptance-{time.time_ns()}.json"
    draft.fresh(receipt, draft.encode(report))
    return report, receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--reviewed-sha256", required=True, help="manually approved bundle SHA256")
    parser.add_argument("--ui-smoke", action="store_true", help="construct a hidden Tk window and inspect widgets")
    args = parser.parse_args()
    try:
        report, receipt = verify(draft.folder(args.run), args.reviewed_sha256, args.ui_smoke)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.exit(1, f"{type(exc).__name__}: {exc}\n")
    print(receipt)
    for check in report["checks"]:
        print("PASS" if check["passed"] else "FAIL", check["name"])
    if not report["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
