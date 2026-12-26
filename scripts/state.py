"""Offline snapshots of AgentFlow and gateway state. Never copy workspace files."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import stat
import tempfile

from local import single_owner


DATABASES = {"flow.db": (0, 1), "gateway.db": (0,)}
ARTIFACTS = {
    "jobs": {"status.json", "stdout.log", "stderr.log"},
    "changes": {"manifest.json", "applied", "rolled_back"},
}
FORMAT = 1


def checked(path):
    meta = path.lstat()
    if stat.S_ISLNK(meta.st_mode) or getattr(meta, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"links are not supported in snapshots: {path}")
    return path


def payload(root):
    """Enumerate known files on disk, never paths supplied by a manifest."""
    for name in DATABASES:
        yield checked(root / name)
    for folder, names in ARTIFACTS.items():
        parent = root / folder
        if not parent.exists():
            continue
        for item in checked(parent).iterdir():
            if checked(item).is_dir():
                for path in item.iterdir():
                    if path.name in names and checked(path).is_file():
                        yield path


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def readonly(path):
    return closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True))


def schema(root):
    result = {}
    for name, versions in DATABASES.items():
        with readonly(root / name) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in versions:
                raise ValueError(f"unsupported {name} schema {version}")
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError(f"invalid database: {name}")
            if name == "gateway.db":
                db.execute("SELECT state FROM requests LIMIT 0")
            result[name] = version
    return result


def invalidate(root):
    """Keep receipts and evidence, invalidate every unfinished run and grant."""
    with closing(sqlite3.connect(root / "flow.db")) as db, db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='parallel_watches'").fetchone():
            db.execute("UPDATE parallel_watches SET state='stopped',reason='离线快照已撤销值守' WHERE state='active'")
        db.execute("""UPDATE operations SET state='unknown', expires=NULL, fingerprint=''
                      WHERE state IN ('queued','waiting','approved','dispatching','unknown')""")
        unfinished = db.execute("""SELECT id FROM runs
                                   WHERE state NOT IN ('completed','blocked','cancelled')""").fetchall()
        for (rid,) in unfinished:
            op = db.execute("""SELECT id FROM operations WHERE run_id=? AND state='unknown'
                               ORDER BY rowid LIMIT 1""", (rid,)).fetchone()
            db.execute("UPDATE runs SET state='unknown' WHERE id=?", (rid,))
            detail = {"operation_id": op[0] if op else None, "reason": "restored_snapshot"}
            db.executemany("INSERT INTO events(run_id,kind,body) VALUES(?,?,?)",
                           [(rid, "uncertain", json.dumps(detail)), (rid, "state", '"unknown"')])
    with closing(sqlite3.connect(root / "gateway.db")) as db, db:
        db.execute("UPDATE requests SET state='unknown' WHERE state='running'")
    return len(unfinished)


def transfer(source, target, *, restoring):
    if target.exists() or target.is_relative_to(source):
        raise ValueError("destination must be a new directory outside the source")
    with readonly(checked(source / "flow.db")) as flow:
        identity = flow.execute("SELECT scope FROM identity WHERE id=1").fetchone()
        if not identity:
            raise ValueError("missing workspace identity")
        workspace = Path(json.loads(identity[0])[0]).resolve()
        if target.is_relative_to(workspace) or source.is_relative_to(workspace):
            raise ValueError("keep state and snapshots outside the workspace")

    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".miao-state-", dir=target.parent) as temp:
        stage = Path(temp)
        hashes = {}
        for path in payload(source):
            relative = path.relative_to(source)
            out = stage / relative
            out.parent.mkdir(parents=True, exist_ok=True)
            if not restoring and path.name in DATABASES:
                with readonly(path) as current, closing(sqlite3.connect(out)) as copy:
                    current.backup(copy)
                    # Publish one closed, self-contained database even for a WAL source.
                    copy.execute("PRAGMA journal_mode=DELETE")
            else:
                shutil.copyfile(path, out)
            hashes[relative.as_posix()] = digest(out)

        count = 0
        if restoring:
            manifest = json.loads(checked(source / "manifest.json").read_text(encoding="utf-8"))
            if manifest.get("format") != FORMAT:
                raise ValueError("unsupported snapshot format")
            if manifest.get("sha256") != hashes:
                raise ValueError("snapshot file list or SHA-256 mismatch")
            if manifest.get("schema") != schema(stage):
                raise ValueError("snapshot schema mismatch")
            count = invalidate(stage)
        else:
            manifest = {"format": FORMAT, "schema": schema(stage), "sha256": hashes}
            (stage / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
        stage.rename(target)
    return count


def backup(state, destination):
    state = Path(state).resolve(strict=True)
    for name in DATABASES:
        checked(state / name)
    with single_owner(state):
        transfer(state, Path(destination).resolve(), restoring=False)


def restore(snapshot, destination):
    return transfer(Path(snapshot).resolve(strict=True), Path(destination).resolve(), restoring=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    copy = commands.add_parser("backup")
    copy.add_argument("state", type=Path)
    copy.add_argument("backup", type=Path)
    recover = commands.add_parser("restore")
    recover.add_argument("backup", type=Path)
    recover.add_argument("new_state", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "backup":
            backup(args.state, args.backup)
            print("Snapshot saved to", args.backup)
        else:
            pending = restore(args.backup, args.new_state)
            print(f"State restored to {args.new_state}. {pending} unfinished run(s) need manual review.")
    except (OSError, sqlite3.Error, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
