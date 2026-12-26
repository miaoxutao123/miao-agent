"""Offline beta.1 to current daemon migration with a real owner CLI and disposable state."""
import argparse
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import tempfile

from demo import EXE, ROOT, launch, port, stop


SOURCE = "miao-agent-1.0.0-beta.1-source.zip"
PIN = "43a374acda2de3e8ab77c62acac56c1b9f573f9ed93c00ee767246481ed93eeb"
IMPORT = """
import sys, json
from pathlib import Path
from contextlib import closing
archive, root = sys.argv[1:]
sys.path.insert(0, archive + '/miao-agent/agentflow')
import miao.store
from miao.store import Store
if not Path(miao.store.__file__).is_relative_to(Path(archive)):
    raise RuntimeError('unexpected legacy module origin')
root = Path(root)
"""
SEED = IMPORT + """
from miao.test_profiles import action
store = Store(root/'state'/'flow.db', root/'repo', 'demo')
with closing(store.db):
    done,_ = store.create('history','m1','first request','role:main')
    with store.db:
        store.event(done,'message',{'role':'assistant','content':'beta1 answer'})
        store.state(done,'completed')
    rid,_ = store.create('approval','m2','run checks','role:code','code',action=action('python_unittest'))
    with store.db:
        store.db.execute("UPDATE operations SET state='waiting',expires=unixepoch()+300 WHERE run_id=?", (rid,))
        store.state(rid,'waiting')
    print(json.dumps(dict(done=done, rid=rid, events=store.events(done), pending=store.view(rid)['pending'])))
"""


ROLLBACK = IMPORT + """
old = json.load(sys.stdin)
store = Store(root/'restored'/'flow.db', root/'repo', 'demo')
with closing(store.db):
    rid, ticket = old['rid'], old['pending']
    if store.events(old['done']) != old['events'] or store.view(rid)['state'] != 'unknown':
        raise RuntimeError('legacy readback failed')
    try:
        store.decide(rid, ticket['id'], ticket['fingerprint'], True)
    except miao.store.Conflict:
        pass
    else:
        raise RuntimeError('legacy client accepted stale vote')
"""


def check(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def exercise(base, archive):
    blob = archive.read_bytes()
    check(sha256(blob).hexdigest() == PIN, "unverified beta.1 source archive")
    verified = base / "verified.zip"
    verified.write_bytes(blob)
    env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP"}}
    env.update(MIAO_GATEWAY_TOKEN=secrets.token_urlsafe(32), MIAO_DAEMON_TOKEN=secrets.token_urlsafe(32))
    repo, state, backup, restored = [base / name for name in ("repo", "state", "backup", "restored")]
    repo.mkdir()
    state.mkdir()
    py = [sys.executable, "-B", "-X", "utf8"]
    old = json.loads(subprocess.check_output([*py, "-I", "-c", SEED, verified, base], env=env, cwd=base))
    with closing(sqlite3.connect(state / "gateway.db")) as db:
        db.executescript("CREATE TABLE requests(state TEXT); INSERT INTO requests VALUES('running');")

    def state_cli(*args, refused=False):
        result = subprocess.run([*py, ROOT / "scripts/state.py", *args], env=env, capture_output=True)
        check((result.returncode != 0) == refused, "unexpected snapshot CLI status")

    state_cli("backup", state, backup)
    rid, ticket = old["rid"], old["pending"]
    for path in (state, restored):
        if path == restored:
            state_cli("restore", backup, state, refused=True)
            state_cli("restore", backup, restored)
            subprocess.run([*py, "-I", "-c", ROLLBACK, verified, base], env=env, cwd=base,
                           input=json.dumps(old).encode(), check=True)
        number = port()
        proc = launch([*py, "-m", "miao.server", "--workspace", repo, "--db", path / "flow.db",
                       "--runner", ROOT / "bin" / ("miao-tools" + EXE), "--port", str(number),
                       "--gateway", "http://127.0.0.1:1"], env, f"http://127.0.0.1:{number}")

        def cli(*args, refused=False):
            result = subprocess.run([*py, "-m", "miao.cli", "--port", str(number), *args],
                                    cwd=ROOT / "agentflow", env=env, stdout=subprocess.PIPE, timeout=20)
            check(result.returncode == int(refused), "unexpected owner CLI status")
            return json.loads(result.stdout)

        try:
            check(cli("events", old["done"]) == old["events"], "history changed")
            run = cli("show", rid)
            vote = ("decide", rid, ticket["id"], ticket["fingerprint"])
            if path == state:
                check(run["pending"] == ticket and run["state"] == "waiting", "ticket changed")
                check(cli(*vote, "deny")["state"] == "completed", "owner denial lost")
                cli(*vote, "allow", refused=True)
            else:
                check(run["state"] == "unknown" and run["failure"]["reason"] == "restored_snapshot",
                      "snapshot failed to quarantine pending work")
                cli(*vote, "allow", refused=True)
                with closing(sqlite3.connect(path / "gateway.db")) as db:
                    check(db.execute("SELECT state FROM requests").fetchone()[0] == "unknown", "stale gateway request")
            check(not any(e["kind"] == "dispatched" for e in cli("events", rid)), "unexpected dispatch")
        finally:
            stop(proc)
    check(not list(repo.iterdir()), "project modified")
    return dict(ok=True, beta1_sha256=PIN, history_preserved=True, ticket_preserved=True,
                owner_denial=True, duplicate_refused=True, restore_quarantined=True,
                overwrite_refused=True, legacy_readback=True, gateway_unknown=True, dispatched=0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=ROOT / "dist" / SOURCE)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="miao-upgrade-") as folder:
        text = json.dumps(exercise(Path(folder).resolve(), args.archive), indent=2)
    if args.output:
        args.output.parent.mkdir(exist_ok=True, parents=True)
        args.output.write_text(text + "\n", encoding="utf8")
    print(text)


if __name__ == "__main__":
    main()
