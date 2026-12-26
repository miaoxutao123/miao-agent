"""Standalone remote entry point: python3 -I remote_jobs.py /path/to/jobs.json."""
import json
import os
from pathlib import Path
import re
import signal
import sqlite3
import subprocess
import sys
import time


def _connect(directory):
    directory.mkdir(mode=0o700, exist_ok=True)
    db = sqlite3.connect(directory / "jobs.db", isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS jobs(
        id TEXT PRIMARY KEY, profile TEXT, spec TEXT, state TEXT,
        heartbeat REAL, cancel INTEGER DEFAULT 0, exit_code INTEGER)""")
    return db


def _tail(path):
    try:
        with path.open("rb") as file:
            file.seek(max(0, file.seek(0, 2) - 4096))
            return file.read().decode("utf-8", errors="replace")
    except FileNotFoundError:
        return ""


def _worker(db, directory, jid):
    # A detached supervisor owns the child. A second worker cannot claim the same row.
    if not db.execute("UPDATE jobs SET state='running' WHERE id=? AND state='queued'", (jid,)).rowcount:
        return
    spec = json.loads(db.execute("SELECT spec FROM jobs WHERE id=?", (jid,)).fetchone()[0])
    with (directory / (jid + ".stdout")).open("wb") as out, (directory / (jid + ".stderr")).open("wb") as err:
        try:
            child = subprocess.Popen(spec["argv"], cwd=directory.parent, stdin=subprocess.DEVNULL,
                                     stdout=out, stderr=err, start_new_session=os.name == "posix")
        except OSError as exc:
            err.write(str(exc).encode())
            db.execute("UPDATE jobs SET state='failed' WHERE id=?", (jid,))
            return
        deadline = time.monotonic() + spec["timeout"]
        next_beat = 0
        while child.poll() is None:
            now = time.monotonic()
            if now >= next_beat:
                db.execute("UPDATE jobs SET heartbeat=? WHERE id=?", (time.time(), jid))
                next_beat = now + 5
            cancel = db.execute("SELECT cancel FROM jobs WHERE id=?", (jid,)).fetchone()[0]
            if cancel or now >= deadline:
                if os.name == "posix":
                    try:
                        os.killpg(child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                else:
                    child.kill()
                child.wait()
                state = "cancelled" if cancel else "timed_out"
                break
            time.sleep(0.1)
        else:
            state = "succeeded" if child.returncode == 0 else "failed"
    db.execute("UPDATE jobs SET state=?,exit_code=? WHERE id=?", (state, child.returncode, jid))


def _handle(db, config, directory, request):
    jid, name = request["job_id"], request["name"]
    if not re.fullmatch("[0-9a-f]{32}", jid):
        return {"error": "invalid_job_id"}
    if name == "ssh_job_start":
        profile = request["profile"]
        spec = json.loads(config.read_text(encoding="utf-8-sig"))["profiles"].get(profile)
        if not spec or spec != request["spec"]:
            return {"error": "remote_profile_mismatch"}
        encoded = json.dumps(spec, sort_keys=True)
        # Commit the identity before launching. A lost acknowledgement never permits a second launch.
        inserted = db.execute("""INSERT OR IGNORE INTO jobs(id,profile,spec,state,heartbeat)
            VALUES(?,?,?,'queued',?)""", (jid, profile, encoded, time.time())).rowcount
        if inserted:
            try:
                subprocess.Popen([sys.executable, "-I", str(Path(__file__).resolve()), str(config), "--worker", jid],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=os.name == "posix",
                                 creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            except OSError:
                db.execute("UPDATE jobs SET state='failed' WHERE id=? AND state='queued'", (jid,))
        else:
            row = db.execute("SELECT profile,spec FROM jobs WHERE id=?", (jid,)).fetchone()
            if row["profile"] != profile or row["spec"] != encoded:
                return {"error": "job_conflict"}
    elif name == "ssh_job_kill":
        # Decide existence and record the request atomically, including no-op terminal jobs.
        matched = db.execute("""UPDATE jobs SET
            cancel=CASE WHEN state IN ('queued','running') THEN 1 ELSE cancel END,
            state=CASE WHEN state='queued' THEN 'cancelled' ELSE state END
            WHERE id=?""", (jid,)).rowcount
        if not matched:
            return {"error": "job_not_found"}
    elif name != "ssh_job_status":
        return {"error": "unknown_operation"}

    # For cancellation, give the supervisor a short opportunity to report an actual exit.
    until = time.monotonic() + (1 if name == "ssh_job_kill" else 0)
    while True:
        job = db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        if not job:
            return {"error": "job_not_found"}
        state = job["state"]
        if state not in ("queued", "running") or time.monotonic() >= until:
            break
        time.sleep(0.05)
    if state in ("queued", "running") and time.time() - job["heartbeat"] > 20:
        state = "unknown"
    return {"job_id": jid, "profile": job["profile"], "state": state,
            "cancel_requested": bool(job["cancel"]), "exit_code": job["exit_code"],
            "stdout_tail": _tail(directory / (jid + ".stdout")),
            "stderr_tail": _tail(directory / (jid + ".stderr"))}


if __name__ == "__main__":
    path = Path(sys.argv[1]).resolve()
    root = path.with_suffix(".jobs")
    connection = _connect(root)
    if len(sys.argv) == 4 and sys.argv[2] == "--worker":
        _worker(connection, root, sys.argv[3])
    else:
        print(json.dumps(_handle(connection, path, root, json.load(sys.stdin.buffer))))
