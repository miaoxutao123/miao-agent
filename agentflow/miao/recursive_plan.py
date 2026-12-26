"""Deterministic evidence tree and resumable, dependency-aware local work queue."""
from bisect import bisect_left, bisect_right
from collections import Counter
from hashlib import sha256
from pathlib import Path
import posixpath
import re

from . import repo_plan
from .isolation import link
from .project_index import regular
from .store import Conflict

SCHEMA = "miao.recursive-plan.v1"
LIMITS = {"budget": (256, repo_plan.SLICE_BYTES, 4096), "max_depth": (0, 6, 3), "max_splits": (0, 4096, 256)}
MIN_FRAGMENT = 64


def _options(data):
    if not isinstance(data, dict):
        raise ValueError("expected planning options")
    previous = data.get("checkpoint")
    if previous is not None and (not isinstance(previous, dict) or previous.get("schema") != SCHEMA
                                 or not isinstance(previous.get("events"), list)
                                 or not isinstance(previous.get("policy"), dict)):
        raise ValueError("invalid recursive checkpoint")
    saved = previous["policy"] if previous else {}
    policy = {}
    for name, (lower, upper, default) in LIMITS.items():
        value = data.get(name, saved.get(name, default))
        if type(value) is not int or not lower <= value <= upper:
            raise ValueError(f"{name} must be an integer in {lower}..{upper}")
        policy[name] = value
    if previous and saved != policy:
        raise Conflict("checkpoint uses different planning limits")
    return policy, previous


def _sources(root, report):
    # A cached graph is a server-side optimization. Never accept paths from request JSON.
    contents = {}
    if report is None or report["omitted"]:
        fresh = repo_plan.plan(root, contents=contents)
        if report is not None and fresh["snapshot"] != report["snapshot"]:
            raise Conflict("source inventory changed, refresh the repository plan")
        return fresh, contents
    files, makefiles = [], {}
    try:
        for path, item, lang, _ in repo_plan.Inventory(root).entries():
            data = item.read_bytes()
            if lang == "build":
                makefiles[path] = data.decode("utf-8-sig").splitlines()
            else:
                contents[path] = data
                files.append({"path": path, "sha256": sha256(data).hexdigest()})
    except (OSError, UnicodeError) as exc:
        raise Conflict("cannot verify saved project inventory") from exc
    if repo_plan.snapshot_hash(files, makefiles) != report["snapshot"]:
        raise Conflict("source inventory changed, refresh the repository plan")
    return report, contents


def verify_inventory(root: Path, report: dict):
    """Verify the cached dependency graph against every current source and build rule."""
    _sources(root, report)


def read_leaf(root: Path, leaf: dict) -> str:
    """Read a leaf issued by the local planner. Check the exact byte range before use."""
    name, offset, size = leaf["path"], leaf["offset"], leaf["bytes"]
    key = Path(name)
    if (key.anchor or ".." in key.parts or key.as_posix() != name or not key.parts
            or type(offset) is not int or offset < 0 or type(size) is not int or not 0 <= size <= repo_plan.SLICE_BYTES):
        raise ValueError("invalid leaf range or path")
    index = repo_plan.Inventory(root)
    path = index.root
    try:
        for i, part in enumerate(key.parts):
            path /= part
            if link(path) or index._excluded_name(path, part.casefold(), i < len(key.parts)-1):
                raise Conflict("leaf is no longer readable")
        meta = path.lstat()
        if not regular(meta) or offset + size > meta.st_size or (not size and meta.st_size):
            raise Conflict("source fragment changed")
        with path.open("rb") as file:
            file.seek(offset)
            block = file.read(size)
    except OSError as exc:
        raise Conflict("leaf is no longer readable") from exc
    if len(block) != size or sha256(block).hexdigest() != leaf["sha256"]:
        raise Conflict("source fragment changed")
    return block.decode("utf8")


class _Source:
    def __init__(self, info, data):
        self.data = data
        self.lines = [0, *(m.end() for m in re.finditer(rb"\r\n?|\n", data))]
        self.symbols = sorted(info["symbols"], key=lambda s: s["line"])
        self.starts = sorted({self.lines[s["line"] - 1] for s in self.symbols if 0 < s["line"] <= len(self.lines)})

    def boundary(self, start, end):
        """Prefer a definition, then a line, near the middle. Avoid tiny unbalanced children."""
        mid = (start + end) // 2
        margin = max(MIN_FRAGMENT, (end - start) // 3)
        for positions, kind in ((self.starts, "symbol"), (self.lines, "line")):
            i = bisect_left(positions, mid)
            valid = [p for p in positions[max(0, i-1):i+1] if start + margin <= p <= end - margin]
            if valid:
                return min(valid, key=lambda p: abs(p - mid)), kind
        # Only split at a UTF-8 character boundary, never between CR and LF.
        for delta in (0, 1, -1, 2, -2, 3, -3):
            pos = mid + delta
            if (start + MIN_FRAGMENT <= pos <= end - MIN_FRAGMENT and self.data[pos] & 0xC0 != 0x80
                    and self.data[pos-1:pos+1] != b"\r\n"):
                return pos, "byte"
        return None, "minimum"

    def span(self, path, start, end):
        first = bisect_right(self.lines, start)
        last = bisect_right(self.lines, max(0, end - 1))
        names = [s["name"] for s in self.symbols if s["line"] <= last and s.get("end_line", s["line"]) >= first]
        return {"path": path, "offset": start, "bytes": end - start, "start_line": first, "end_line": last,
                "sha256": sha256(self.data[start:end]).hexdigest(), "symbols": names}


class _Tree:
    def __init__(self, report, contents, policy):
        self.snapshot = report["snapshot"]
        self.policy = policy
        self.sources = {f["path"]: _Source(f, contents[f["path"]]) for f in report["files"]}
        self.tasks, self.active, self.history, self.splits = {}, {}, {}, []
        self.pending = Counter()
        self.retries = 0
        covered = {}
        owners = {path: row["id"] for row in report["tasks"] for path in row["files"]}
        expected = {row["id"]: set() for row in report["tasks"]}
        for edge in report["edges"]:
            src, dst = owners.get(edge["from"]), owners.get(edge["to"])
            if src is None or dst is None:
                raise Conflict("static edge outside task inventory")
            if src != dst:
                expected[src].add(dst)
        for row in report["tasks"]:
            deps = expected[row["id"]]
            if (row["id"] in self.tasks or row["depends_on"] != sorted(deps)
                    or not deps <= self.tasks.keys()):
                raise Conflict("static tasks must preserve dependencies in topological order")
            folders = [posixpath.dirname(key) for key in row["files"]]
            subsystem = posixpath.commonpath(folders) or "."
            task = {k: row[k] for k in ("id", "files", "lines", "cyclic", "depends_on", "text")}
            task.update(subsystem=subsystem, sources=[])
            self.tasks[row["id"]] = task
            groups = {}
            for part in row["slices"]:
                path = part["path"]
                if path not in groups:
                    if path not in self.sources or path in covered:
                        raise Conflict("invalid static task ownership")
                    groups[path] = []
                    task["sources"].append({"path": path, "groups": groups[path]})
                start = part["offset"]
                end = start + part["bytes"]
                size = len(self.sources[path].data)
                if start != covered.get(path, 0) or end > size or (end <= start and (size or path in covered)):
                    raise Conflict("invalid static source range")
                group = self.sources[path].span(path, start, end)
                if any(group[k] != part[k] for k in ("sha256", "start_line", "end_line")):
                    raise Conflict("invalid static source slice")
                covered[path] = end
                group["root"] = self.grow(task, path, start, end, 0)
                groups[path].append(group)
            if set(groups) != set(row["files"]):
                raise Conflict("invalid static task coverage")
        if covered != {key: len(data) for key, data in contents.items()}:
            raise Conflict("incomplete static source coverage")

    def grow(self, task, path, start, end, depth, retry=0, parent=None, diagnostic=""):
        key = "L" + sha256(f"{self.snapshot}\0{task['id']}\0{path}\0{start}\0{end}".encode()).hexdigest()[:20]
        leaf = self.sources[path].span(path, start, end)
        leaf.update(id=key, task=task["id"], depends_on=task["depends_on"], parent=parent,
                    depth=depth, retry_depth=retry)
        if end - start > self.policy["budget"]:
            self.split(leaf, "budget", "")
        else:
            symbols = "、".join(leaf["symbols"][:4])
            leaf["text"] = (f"核对 {path} 第 {leaf['start_line']}–{leaf['end_line']} 行"
                            f" {symbols}，列出接口、依赖和可测试行为，附源码依据。")
            if diagnostic:
                leaf["diagnostic"] = diagnostic
            self.active[key] = leaf
            self.pending[task["id"]] += 1
        return key

    def split(self, leaf, reason, diagnostic):
        path, start = leaf["path"], leaf["offset"]
        end = start + leaf["bytes"]
        pos, kind = self.sources[path].boundary(start, end)
        if pos is None:
            return False
        retry = leaf["retry_depth"] + int(reason == "feedback")
        node = {k: leaf[k] for k in ("id", "task", "offset", "bytes", "path", "sha256", "depth", "parent")}
        node.update(reason=reason, boundary=kind, children=[])
        self.splits.append(node)
        for a, b in ((start, pos), (pos, end)):
            child = self.grow(self.tasks[leaf["task"]], path, a, b, leaf["depth"] + 1, retry, leaf["id"], diagnostic)
            node["children"].append(child)
        return True

    def blocked(self, task):
        return any(self.pending[p] for p in task["depends_on"])

    def apply(self, events, *, replay=False):
        if not isinstance(events, list):
            raise ValueError("expected a feedback array")
        # One worker wave may only acknowledge leaves that were already ready.
        # A persisted journal spans multiple waves, so replay it in original order.
        ready = None
        if events and not replay:
            ready = {key for key, leaf in self.active.items() if not self.blocked(self.tasks[leaf["task"]])}
        for event in events:
            if (not isinstance(event, dict) or not isinstance(event.get("id"), str)
                    or event.get("status") not in ("ok", "failed")
                    or not isinstance(event.get("result", ""), str)):
                raise ValueError("expected leaf id, status ok/failed and optional result text")
            key, status, result = event["id"], event["status"], event.get("result", "")
            record = {"id": key, "status": status}
            if result:
                record["result"] = result
            if key in self.history:
                if self.history[key] != record:
                    raise Conflict("conflicting feedback for a finished leaf")
                continue
            leaf = self.active.get(key)
            if not leaf or (ready is not None and key not in ready) or self.blocked(self.tasks[leaf["task"]]):
                raise Conflict("feedback requires a ready leaf")
            self.history[key] = record
            if status == "ok":
                leaf["status"] = "completed"
                self.pending[leaf["task"]] -= 1
            elif leaf["retry_depth"] >= self.policy["max_depth"]:
                leaf.update(status="failed", stop="max_depth")
            elif self.retries >= self.policy["max_splits"]:
                leaf.update(status="failed", stop="max_splits")
            elif not self.split(leaf, "feedback", result):
                leaf.update(status="failed", stop="minimum")
            else:
                del self.active[key]
                self.pending[leaf["task"]] -= 1
                self.retries += 1
                continue
            if result:
                leaf["result"] = result

    def render(self, report, reused):
        by_task = {key: [] for key in self.tasks}
        for leaf in self.active.values():
            by_task[leaf["task"]].append(leaf)
        subsystems = {}
        leaves = []
        for key, task in self.tasks.items():
            group = subsystems.setdefault(task["subsystem"], {"name": task["subsystem"], "tasks": [], "requires": set()})
            group["tasks"].append(key)
            group["requires"].update(task["depends_on"])
            default = "blocked" if self.blocked(task) else "ready"
            items = sorted(by_task[key], key=lambda row: (row["path"], row["offset"]))
            for leaf in items:
                leaf.setdefault("status", default)
            leaves.extend(items)
            task["leaves"] = [leaf["id"] for leaf in items]
            task["status"] = ("completed" if not self.pending[key] else
                              "failed" if any(l["status"] == "failed" for l in items) else default)
        for group in subsystems.values():
            group["requires"] = sorted(group["requires"].difference(group["tasks"]))
        counts = Counter(leaf["status"] for leaf in leaves)
        summary = {k: report["summary"][k] for k in (
            "files", "lines", "tasks", "cycles", "bytes", "symbols", "skipped_entries", "omitted", "unresolved")}
        summary.update(subsystems=len(subsystems), leaves=len(leaves), ready=counts["ready"], blocked=counts["blocked"],
                       completed=counts["completed"], failed=counts["failed"], reused=reused,
                       depth=max((l["depth"] for l in leaves), default=0), splits=len(self.splits),
                       feedback_splits=self.retries, max_leaf_bytes=max((l["bytes"] for l in leaves), default=0))
        checkpoint = {"schema": SCHEMA, "policy": self.policy, "snapshot": self.snapshot,
                      "events": list(self.history.values())}
        return {"schema": SCHEMA, "snapshot": self.snapshot, "summary": summary, "policy": self.policy,
                "subsystems": list(subsystems.values()), "tasks": list(self.tasks.values()), "splits": self.splits,
                "leaves": leaves, "ready": [l["id"] for l in leaves if l["status"] == "ready"],
                "checkpoint": checkpoint}


def plan(root: Path, options=None, *, report=None) -> dict:
    """Rebuild from a verified static graph. A checkpoint records outcomes, never permissions."""
    data = {} if options is None else options
    policy, previous = _options(data)
    report, contents = _sources(root, report)
    if previous and previous.get("snapshot") != report["snapshot"]:
        raise Conflict("checkpoint source changed")
    tree = _Tree(report, contents, policy)
    if previous:
        tree.apply(previous["events"], replay=True)
    reused = sum(event["status"] == "ok" for event in tree.history.values())
    tree.apply(data.get("feedback", []))
    return tree.render(report, reused)
