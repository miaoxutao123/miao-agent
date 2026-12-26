"""Owner-only workspace navigation and defaults. No tool sees this catalog."""
from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
import time

from .store import Conflict, uid
from .isolation import check_repository, git


DEFAULTS = {"isolated": False, "test_profile": "python_unittest", "max_reworks": 1}


class Catalog:
    """Shared only by default local launches. Never open other projects' state databases."""
    def __init__(self, file):
        self.file = file

    def remember(self, root):
        with closing(sqlite3.connect(self.file)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS projects(
                id TEXT PRIMARY KEY, path TEXT UNIQUE NOT NULL, favorite INTEGER DEFAULT 0, opened INTEGER)""")
            db.execute("""INSERT INTO projects(id,path,opened) VALUES(?,?,?)
                ON CONFLICT(path) DO UPDATE SET opened=excluded.opened""",
                       (uid(), str(root), time.time_ns()))
            if "pending" not in {row[1] for row in db.execute("PRAGMA table_info(projects)")}:
                db.execute("ALTER TABLE projects ADD COLUMN pending INTEGER")
                db.execute("ALTER TABLE projects ADD COLUMN observed_at INTEGER")
            db.execute("""DELETE FROM projects WHERE favorite=0 AND id NOT IN
                (SELECT id FROM projects WHERE favorite=0 ORDER BY opened DESC LIMIT 12)""")

    def observe(self, root, count):
        with closing(sqlite3.connect(self.file)) as db, db:
            db.execute("UPDATE projects SET pending=?,observed_at=unixepoch() WHERE path=?", (count, str(root)))

    def recent(self, root, *, current_count=None):
        # A passive refresh runs on the event loop. A busy *other* workspace
        # must not delay this one's inbox or make a stale count authoritative.
        rows = []
        try:
            with closing(sqlite3.connect(self.file, timeout=0 if current_count is not None else 5)) as db, db:
                rows = [{"id": key, "path": path, "favorite": bool(star), "current": Path(path) == root,
                         "pending": pending, "observed_at": observed}
                        for key, path, star, pending, observed in db.execute(
                            "SELECT id,path,favorite,pending,observed_at FROM projects ORDER BY favorite DESC,opened DESC")]
                if current_count is not None:
                    current = next((row for row in rows if row["current"]), None)
                    now = int(time.time())
                    if current and (current["pending"] != current_count or current["observed_at"] != now):
                        current.update(pending=current_count, observed_at=now)
                        db.execute("UPDATE projects SET pending=?,observed_at=? WHERE path=?",
                                   (current_count, now, str(root)))
        except sqlite3.OperationalError as exc:
            if current_count is None or exc.sqlite_errorcode not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise
            # An exclusive lock yields no recent paths. Retry on the next poll.
        return rows

    def resolve(self, key):
        if not self.file.is_file():
            raise ValueError("no workspace catalog")
        with closing(sqlite3.connect(self.file)) as db:
            row = db.execute("SELECT path FROM projects WHERE id=?", (key,)).fetchone()
        if not row or Path(row[0]).resolve(strict=True) != Path(row[0]):
            raise ValueError("workspace unavailable")
        return Path(row[0])

    def update(self, data):
        with closing(sqlite3.connect(self.file)) as db, db:
            if data["action"] == "favorite" and type(data.get("favorite")) is bool:
                result = db.execute("UPDATE projects SET favorite=? WHERE id=?", (data["favorite"], data["id"]))
            elif data["action"] == "forget":
                result = db.execute("DELETE FROM projects WHERE id=?", (data["id"],))
            else:
                raise ValueError("invalid catalog action")
            if not result.rowcount:
                raise ValueError("unknown project")


def linked_trees(root):
    result = []
    for block in git(root, "worktree", "list", "--porcelain", "-z").decode("utf8", "replace").split("\0\0"):
        info = dict(line.split(" ", 1) for line in block.split("\0") if " " in line)
        if "worktree" in info:
            result.append({"path": str(Path(info["worktree"])), "head": info.get("HEAD", ""),
                           "branch": info.get("branch", "").removeprefix("refs/heads/"),
                           "current": Path(info["worktree"]) == root})
    return result


def branch_status(root):
    if not (root / ".git").exists():
        return None
    try:
        check_repository(root)
        status = git(root, "status", "--branch", "--porcelain=v2", "-z")
        branches = git(root, "for-each-ref", "--format=%(refname:short)", "refs/heads/")
        worktrees = linked_trees(root)
    except Conflict:
        return None
    entries = status.decode("utf8", "replace").split("\0")
    fields = {e.split(" ", 2)[1]: e.split(" ", 2)[2] for e in entries if e.startswith("# branch.")}
    return {"branch": fields.get("branch.head", ""), "head": fields.get("branch.oid", ""),
            "branches": branches.decode("utf8", "replace").splitlines(), "worktrees": worktrees,
            "dirty": any(e and not e.startswith("# ") for e in entries)}


def switch_branch(root, data):
    name = data["branch"]
    separate = data.get("action") == "worktree"
    create = True if separate else data["create"]
    if (not isinstance(name, str) or not name or name.startswith("-") or type(create) is not bool
            or name in ("HEAD", "@") or "\0" in name):
        raise ValueError("invalid branch")
    state = branch_status(root)
    if not state or state["head"] in ("", "(initial)") or (state["dirty"] and not separate) or state["head"] != data["head"]:
        raise Conflict("请先提交或收起改动，刷新工作区后再切换")
    if create == (name in state["branches"]):
        raise Conflict("分支列表有变化，请刷新工作区")
    git(root, "check-ref-format", "refs/heads/" + name)
    if separate:
        tree = root.parent / (root.name + "-work-" + uid()[:10])
        git(root, "worktree", "add", "-b", name, str(tree), state["head"])
        check_repository(tree)
        return tree
    git(root, "switch", "--no-guess", "--no-overwrite-ignore", *(["-c"] if create else []), name)


class WorkspaceHub:
    def __init__(self, store, root, catalog=None):
        self.db = store.db
        self.store = store
        self.root = root.resolve()
        self._environment_until = 0
        self.catalog = Catalog(catalog) if catalog else None
        if self.catalog:
            self.catalog.remember(self.root)
            self.observe()
        self.db.execute("CREATE TABLE IF NOT EXISTS workspace_defaults(id INTEGER PRIMARY KEY CHECK(id=1), value TEXT)")
        self.db.execute("CREATE TABLE IF NOT EXISTS project_instructions(id INTEGER PRIMARY KEY CHECK(id=1), text TEXT)")

        self.db.execute("CREATE TABLE IF NOT EXISTS upstream_project(id INTEGER PRIMARY KEY CHECK(id=1), project TEXT, head TEXT)")

    def dependency(self):
        row = self.db.execute("SELECT project, head FROM upstream_project WHERE id=1").fetchone()
        return {"id": row[0], "head": row[1]} if row else None

    def dependency_status(self, dep):
        if not dep:
            return None
        try:
            status = branch_status(self.catalog.resolve(dep["id"])) if self.catalog else None
        except (OSError, ValueError):
            status = None
        if not status or status["head"] in ("", "(initial)"):
            return {"state": "unavailable", "head": ""}
        state = "dirty" if status["dirty"] else "ready" if status["head"] == dep["head"] else "changed"
        return {"state": state, "head": status["head"]}

    def dependency_head(self, key):
        if not self.catalog:
            raise Conflict("项目目录不可用")
        try:
            other = self.catalog.resolve(key)
        except (OSError, ValueError) as exc:
            raise Conflict("找不到上游工作区，请重新选择") from exc
        status = branch_status(other)
        if other == self.root or not status or status["dirty"] or status["head"] in ("", "(initial)"):
            raise Conflict("请选择其他已提交且干净的 Git 工作区")
        return status["head"]

    def verify_dependency(self):
        dep = self.dependency()
        if dep and self.dependency_head(dep["id"]) != dep["head"]:
            raise Conflict("上游工作区提交已变化，请重新固定依赖或解除关联")
        return dep

    def observe(self):
        if self.catalog:
            count = self.db.execute("SELECT count(*) FROM runs WHERE state IN ('waiting','unknown','paused')").fetchone()[0]
            self.catalog.observe(self.root, count)

    def instructions(self):
        row = self.db.execute("SELECT text FROM project_instructions WHERE id=1").fetchone()
        return row[0] if row else ""

    def preferences(self):
        row = self.db.execute("SELECT value FROM workspace_defaults WHERE id=1").fetchone()
        return json.loads(row[0]) if row else DEFAULTS.copy()

    def environment(self):
        # Advisory badges only. Running a tool still resolves its actual executable.
        if time.monotonic() >= self._environment_until:
            self._environment = {name: bool(shutil.which(name))
                                 for name in ("python", "git", "go", "node", "cargo")}
            self._environment_until = time.monotonic() + 30
        return [{"name": key, "available": value} for key, value in self._environment.items()]

    def change(self, data):
        if data["action"] == "preferences":
            from .test_profiles import PROFILES
            prefs = data["preferences"]
            if (not isinstance(prefs, dict) or prefs.keys() != DEFAULTS.keys()
                    or type(prefs["isolated"]) is not bool or prefs["test_profile"] not in PROFILES
                    or type(prefs["max_reworks"]) is not int or not 0 <= prefs["max_reworks"] <= 2):
                raise ValueError("invalid workspace preferences")
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO workspace_defaults VALUES (1, ?)", (json.dumps(prefs),))
        elif data["action"] == "instructions":
            text = data["instructions"]
            if not isinstance(text, str) or len(text) > 2000 or "\0" in text:
                raise ValueError("invalid project instructions")
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO project_instructions VALUES (1, ?)", (text.strip(),))
        elif data["action"] == "pin":
            head = self.dependency_head(data["id"])
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO upstream_project VALUES(1, ?, ?)", (data["id"], head))
        elif data["action"] == "unpin":
            with self.db:
                self.db.execute("DELETE FROM upstream_project")
        elif data["action"] == "worktree":
            tree = switch_branch(self.root, data)
            if self.catalog:
                self.catalog.remember(tree)
        elif data["action"] == "branch":
            if self.store.workspace_counts():
                raise Conflict("项目有未结束的任务")
            switch_branch(self.root, data)
        elif self.catalog:
            self.catalog.update(data)
        else:
            raise ValueError("no workspace catalog")

    def view(self, *, git_status=None, upstream=None):
        dep = self.dependency()
        status = upstream[1] if upstream and upstream[0] == dep else self.dependency_status(dep)
        rows = self.db.execute("""SELECT r.id, r.session, substr(r.original,1,88) AS title, r.state,
            (SELECT at FROM events WHERE run_id=r.id ORDER BY seq DESC LIMIT 1) AS updated_at
            FROM runs r WHERE state IN ('waiting','unknown','paused')
            ORDER BY CASE state WHEN 'waiting' THEN 0 WHEN 'unknown' THEN 1 ELSE 2 END, updated_at, r.rowid""")
        inbox = [dict(row) for row in rows]
        return {"inbox": inbox, "preferences": self.preferences(),
                "instructions": self.instructions(), "git": git_status, "dependency": dep, "dependency_status": status,
                "environment": self.environment(),
                "recent": self.catalog.recent(self.root, current_count=len(inbox)) if self.catalog else []}
