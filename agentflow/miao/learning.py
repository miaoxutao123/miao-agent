"""Learn only local, verified delivery metadata. Never store source or model responses."""
from contextlib import nullcontext
import json
from pathlib import Path
import re
import stat

from .adaptive_route import observations
from .clients import encode
from .isolation import link, sha
from .project_index import ProjectIndex
from .project_memory import _read
from .store import Conflict


_DIGEST = re.compile("[a-f0-9]{64}")
_ID = re.compile("[a-z_][a-z_0-9]*")
_FOLDER = re.compile(r"[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*")


def _file_hash(index, target, path):
    """Allow the delivery's build/ prefix without lifting exclusions inside its tree."""
    folder = index.root
    try:
        for n, part in enumerate(target.split("/")):
            folder /= part
            if not (n == 0 and part == "build") and index._excluded_name(folder, part.casefold(), True):
                return None
            if link(folder) or not folder.is_dir():
                return None
        for part in path.split("/"):
            if index._excluded_name(folder / part, part.casefold(), False):
                return None
        meta = (folder / path).lstat()
        if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
            return None
        return sha(_read(folder, path))
    except (OSError, ValueError, Conflict):
        return None


def _fact(task, models):
    if not isinstance(task, dict) or task.get("status") != "passed":
        return None
    name, path, digest = task.get("id"), task.get("path"), task.get("sha256")
    checks, deps = task.get("checks"), task.get("depends_on", [])
    if (not isinstance(name, str) or not _ID.fullmatch(name)
            or not isinstance(path, str) or not path.endswith(".py") or not _FOLDER.fullmatch(path[:-3])
            or path.rsplit("/", 1)[-1] != name + ".py"
            or not isinstance(digest, str) or not _DIGEST.fullmatch(digest)
            or not isinstance(deps, list) or any(not isinstance(p, str) or not _ID.fullmatch(p) for p in deps)
            or not isinstance(task.get("model"), str) or task["model"] not in models
            or type(checks) is not int or checks < 1):
        return None
    return {"id": name, "path": path, "sha256": digest, "model": task["model"],
            "depends_on": deps, "checks": checks}


def _current(index, target, facts):
    """Require the output and all transitive prerequisite outputs to remain verified."""
    verified = set()
    pending = [f for f in facts if _file_hash(index, target, f["path"]) == f["sha256"]]
    while pending:
        ready = [f for f in pending if verified.issuperset(f["depends_on"])]
        if not ready:
            break
        for fact in ready:
            yield fact
            verified.add(fact["id"])
        pending = [f for f in pending if f["id"] not in verified]


class Learning:
    def __init__(self, store, root=None):
        if root is not None and Path(root).resolve() != store.memory.root:
            raise Conflict("learning database belongs to a different workspace")
        self.db = store.db
        self.index = ProjectIndex(store.memory.root)
        self.db.execute("""CREATE TABLE IF NOT EXISTS project_learning(
            snapshot TEXT NOT NULL, target TEXT NOT NULL, revision INTEGER NOT NULL,
            commit_id TEXT NOT NULL, facts TEXT NOT NULL, history TEXT NOT NULL,
            PRIMARY KEY(snapshot,target))""")

    def record(self, snapshot: str, delivery: dict):
        """Persist one cumulative delivery. An identical or older revision is a no-op."""
        from .study import TIERS

        target, revision = delivery.get("target"), delivery.get("revision")
        if (not isinstance(snapshot, str) or not _DIGEST.fullmatch(snapshot)
                or not isinstance(target, str) or not _FOLDER.fullmatch(target)
                or type(revision) is not int or revision < 1
                or delivery.get("state") not in ("running", "failed", "merged")):
            raise ValueError("invalid delivery identity")
        commit = delivery.get("commit")
        if not isinstance(commit, str) or not re.fullmatch("[a-f0-9]{40}|[a-f0-9]{64}", commit):
            commit = ""
        models = {name for group in TIERS.values() for name in group}
        tasks = delivery.get("tasks", [])
        facts = [row for task in tasks if (row := _fact(task, models))]
        current = list(_current(self.index, target, facts))
        if delivery["state"] == "merged" and (not current or len(current) != len(tasks)):
            raise Conflict("merged outputs missing, changed or not verified")
        history = list(observations(delivery.get("history", [])))
        if delivery["state"] == "merged" and delivery.get("repairs", 0) and not any(not h["ok"] for h in history):
            raise Conflict("merged repairs require a failed attempt in the delivery history")
        # Study can already be inside a transaction writing the corresponding delivery.
        with nullcontext() if self.db.in_transaction else self.db:
            self.db.execute("""INSERT INTO project_learning VALUES(?,?,?,?,?,?)
                ON CONFLICT(snapshot,target) DO UPDATE SET
                    revision=excluded.revision, commit_id=excluded.commit_id,
                    facts=excluded.facts, history=excluded.history
                WHERE excluded.revision > project_learning.revision""",
                (snapshot, target, revision, commit, encode(current), encode(history)))

    def view(self, snapshot: str) -> dict:
        """Outcomes inform future routing. Source-specific facts require the current snapshot."""
        owner = {key.casefold() for (key,) in self.db.execute("SELECT key FROM project_memory")}
        facts, history = [], []
        for row in self.db.execute("SELECT * FROM project_learning ORDER BY rowid"):
            history.extend(json.loads(row["history"]))
            if row["snapshot"] != snapshot:
                continue
            target = row["target"]
            for fact in _current(self.index, target, json.loads(row["facts"])):
                key = target + "/" + fact["path"]
                if any(s.casefold() in owner for s in (key, fact["path"], fact["id"])):
                    continue
                facts.append(fact | {"key": key, "target": target, "snapshot": snapshot,
                                     "commit": row["commit_id"], "revision": row["revision"]})
        return {"history": history, "facts": facts}
