"""Private Git worktrees for review. Only publish through approved, versioned edits."""
import asyncio
import difflib
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile

from .store import Conflict


MAX_FILE = 2 * 1024 * 1024
MAX_TOTAL = 128 * 1024 * 1024
MAX_DIFF = 8192
SKIP_DIRS = {".venv", "venv", "node_modules", "__pycache__", ".tox", ".pytest_cache",
             ".mypy_cache", ".ruff_cache", "target", "build", "dist", "vendor", ".next",
             "coverage", "htmlcov", ".gradle", ".cache", "site-packages", ".eggs"}
PRIVATE = {".env", ".ssh", ".aws", ".gnupg", ".npmrc", ".pypirc", ".netrc", ".git-credentials",
           "id_rsa", "id_ed25519", "credentials", "secrets", "private_key", "api-key", "token"}


async def inspect_worktree(fn, *args):
    """Let a Git process release its working directory before cancelling its owner."""
    check = asyncio.create_task(asyncio.to_thread(fn, *args))
    try:
        return await asyncio.shield(check)
    except asyncio.CancelledError:
        await asyncio.gather(check, return_exceptions=True)
        raise


def sha(data):
    return hashlib.sha256(data).hexdigest() if data is not None else None


def link(path):
    try:
        meta = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    return stat.S_ISLNK(meta.st_mode) or (stat.S_ISREG(meta.st_mode) and meta.st_nlink != 1) or bool(
        getattr(meta, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def check_repository(root, private_repo=None):
    dotgit = root / ".git"
    if not link(dotgit) and root.resolve() == root:
        if private_repo is None and dotgit.is_dir():
            return
        if dotgit.is_file():
            text = dotgit.read_text(encoding="utf-8").strip()
            if text.startswith("gitdir: "):
                remote = (root / text[8:]).resolve()
                back = remote / "gitdir"
                expected = private_repo / ".git/worktrees" if private_repo is not None else remote.parent
                if (remote.parent.name == "worktrees" and remote.parent == expected and back.is_file()
                        and (remote / back.read_text(encoding="utf-8").strip()).resolve() == dotgit):
                    return
    raise Conflict("isolation requires a registered Git workspace root")


def exclude(root, name):
    current = root
    for part in name.split("/"):
        lower = part.lower()
        if (not part or lower in (".", "..", ".git") or part.endswith((" ", "."))
                or any(c in part for c in "\0\r\n\\:")):
            return "unsafe_path"
        if (lower.split(".")[0] in PRIVATE or lower in PRIVATE or lower.startswith(".env.")
                or lower.endswith((".key", ".pem", ".pfx", ".p12", ".kdbx"))
                or lower.startswith(("credentials.", "secrets.", "service-account"))):
            return "private"
        if lower in SKIP_DIRS or lower.endswith((".pyc", ".pyo", ".egg-info", ".class")):
            return "dependency_or_build"
        current /= part
        if link(current):
            return "link"
        if current.is_dir() and os.path.lexists(current / ".git"):
            return "nested_repository"
    if current.is_dir():
        return "directory"
    if current.exists() and not current.is_file():
        return "special_file"
    if current.is_file() and current.stat().st_size > MAX_FILE:
        return "too_large"


def content(root, name):
    try:
        with (root / name).open("rb") as stream:
            data = stream.read(MAX_FILE + 1)
    except (FileNotFoundError, NotADirectoryError):
        return None
    if len(data) > MAX_FILE:
        raise Conflict("isolation file too large")
    return data


def git(cwd, *args, data=b"", optional=False):
    exe = shutil.which("git", path=os.environ.get("PATH", ""))
    if not exe:
        raise Conflict("git unavailable")
    env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "TEMP", "TMP"}}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_NO_LAZY_FETCH="1",
               GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1")
    command = [exe, "--no-optional-locks", "--no-pager", "-c", "core.hooksPath=/dev/null",
               "-c", "core.fsmonitor=false", "-c", "maintenance.auto=false", "-c", "gc.auto=0",
               "-c", "core.longpaths=true",
               "-c", "user.name=Miao", "-c", "user.email=miao@localhost"]
    if args[0] != "init":
        command.extend(["--git-dir=.git", "--work-tree=."])
    try:
        out = subprocess.run([*command, *args], cwd=cwd, env=env, input=data,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Conflict(f"git {args[0]} unavailable") from exc
    if out.returncode and not (optional and out.returncode == 1):
        raise Conflict(f"git {args[0]} failed")
    return out.stdout


def names(root, *options):
    return {os.fsdecode(item).rstrip("/") for item in git(root, "ls-files", "-z", *options).split(b"\0") if item}


def ignored_additions(root, additions):
    # Local .git/info/exclude was intentionally not copied to the private repository.
    paths = [os.fsencode(p) for p in additions if not exclude(root, p)]
    if not paths:
        return set()
    result = git(root, "check-ignore", "--stdin", "-z", data=b"\0".join(paths) + b"\0", optional=True)
    return {os.fsdecode(p) for p in result.split(b"\0") if p}


def records(root, *args):
    items = {}
    for line in git(root, *args).split(b"\0"):
        if not line:
            continue
        meta, path = line.split(b"\t", 1)
        mode, middle, last = meta.split()
        if args[0] == "ls-files" and last != b"0":
            raise Conflict("resolve unmerged Git index entries first")
        items[os.fsdecode(path)] = (mode, last if middle in (b"blob", b"commit") else middle)
    return items


def objects(root, repo, head, index, skipped):
    # Read raw blobs only. No checkout, filters, history, remotes or object alternates.
    ids = {oid for table in (head, index) for p, (_, oid) in table.items() if p not in skipped}
    if not ids:
        return
    sizes = {}
    for row in git(root, "cat-file", "--batch-check", data=b"\n".join(ids) + b"\n").splitlines():
        fields = row.split()
        if len(fields) != 3 or fields[1] != b"blob":
            raise Conflict("missing local Git object")
        sizes[fields[0]] = int(fields[2])
    for table in (head, index):
        for path, (_, oid) in table.items():
            if path not in skipped and sizes[oid] > MAX_FILE:
                skipped[path] = "too_large"
    ids = sorted({oid for table in (head, index) for p, (_, oid) in table.items() if p not in skipped})
    if not ids:
        return
    if sum(sizes[oid] for oid in ids) > MAX_TOTAL:
        raise Conflict("isolation Git snapshot exceeds 128 MiB")
    raw = git(root, "cat-file", "--batch", data=b"\n".join(ids) + b"\n")
    with tempfile.TemporaryDirectory(dir=repo) as temp:
        offset, paths = 0, []
        for oid in ids:
            start = raw.index(b"\n", offset) + 1
            blob = Path(temp) / oid.decode()
            blob.write_bytes(raw[start:start + sizes[oid]])
            paths.append(os.fsencode(blob.relative_to(repo).as_posix()))
            offset = start + sizes[oid] + 1
        copied = git(repo, "hash-object", "-w", "--no-filters", "--stdin-paths",
                     data=b"\n".join(paths) + b"\n")
        if copied.splitlines() != ids:
            raise Conflict("inconsistent Git snapshot")


def write_index(directory, table, skipped):
    entries = b"".join(mode + b" " + oid + b"\t" + os.fsencode(path) + b"\0"
                       for path, (mode, oid) in table.items() if path not in skipped)
    git(directory, "update-index", "-z", "--index-info", data=entries)


def capture(root, directory):
    repo, work, base = (directory / name for name in ("repo", "work", "base"))
    repo.mkdir()
    base.mkdir()
    original = git(root, "rev-parse", "--verify", "--quiet", "HEAD", optional=True).strip().decode()
    head = records(root, "ls-tree", "-r", "-z", original) if original else {}
    index = records(root, "ls-files", "--stage", "-z")
    untracked = names(root, "--others", "--exclude-standard")
    ignored = names(root, "--others", "--ignored", "--exclude-standard", "--directory")
    skipped = {name: "ignored" for name in ignored}
    candidates = set(head) | set(index) | untracked
    if len(candidates) > 10000:
        raise Conflict("isolation exceeds 10000 files")
    for name in candidates:
        if reason := exclude(root, name):
            skipped[name] = reason
        for table in (head, index):
            if name in table and table[name][0] not in (b"100644", b"100755"):
                skipped[name] = "link" if table[name][0] == b"120000" else "nested_repository"

    algo = git(root, "rev-parse", "--show-object-format").strip().decode()
    git(repo, "init", "-q", "--template=", "--object-format=" + algo)
    objects(root, repo, head, index, skipped)
    write_index(repo, head, skipped)
    tree = git(repo, "write-tree").strip().decode()
    commit = git(repo, "commit-tree", tree, "-m", "Isolation baseline").strip().decode()
    git(repo, "update-ref", "HEAD", commit)
    git(repo, "worktree", "add", "--detach", "--no-checkout", "-q", str(work), commit)
    write_index(work, index, skipped)

    files, total = {}, 0
    for name in sorted(candidates - skipped.keys()):
        data = content(root, name)
        if data is None:
            continue
        total += len(data)
        if total > MAX_TOTAL:
            raise Conflict("isolation working files exceed 128 MiB")
        files[name] = sha(data)
        for folder in (base, work):
            dest = folder / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        if os.name != "nt" and (root / name).stat().st_mode & 0o111:
            (work / name).chmod(0o755)
    return {"head": original or None, "files": files, "file_count": len(files),
            "skipped": [{"path": k, "reason": v} for k, v in sorted(skipped.items())]}


def diff_text(path, before, after):
    old = before.decode().splitlines(True) if before is not None else []
    new = after.decode().splitlines(True) if after is not None else []
    lines = difflib.unified_diff(old, new, fromfile="a/" + path if before is not None else "/dev/null",
                                 tofile="b/" + path if after is not None else "/dev/null")
    return "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in lines)


class Isolation:
    def __init__(self, root, state):
        self.root = Path(root).resolve()
        self.home = Path(state).resolve() / "isolations"
        if self.home.is_relative_to(self.root) or self.root.is_relative_to(self.home):
            raise Conflict("unsafe isolation directory")

    def _dir(self, key):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", key):
            raise Conflict("invalid isolation id")
        folder = self.home / key
        if link(self.home) or link(folder) or folder.resolve() != folder:
            raise Conflict("unsafe isolation directory")
        return folder

    def _manifest(self, key):
        folder = self._dir(key)
        marker = folder / "manifest.json"
        try:
            if link(marker):
                raise Conflict("invalid isolation manifest")
            meta = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise Conflict("isolation unavailable") from exc
        if (not isinstance(meta, dict) or meta.get("format") != "miao.isolation.v1"
                or meta.get("id") != key or meta.get("source") != str(self.root)
                or meta.get("workspace") != str(folder / "work")):
            raise Conflict("isolation identity changed")
        return folder, meta

    def _remove(self, key):
        folder = self._dir(key)

        # Windows sets the read-only attribute on loose Git objects.
        def retry(fn, path, error):
            item = Path(path)
            if (os.name != "nt" or fn is not os.unlink or link(item)
                    or not item.resolve().is_relative_to(folder) or item.stat().st_nlink != 1):
                raise error if isinstance(error, Exception) else error[1]
            item.chmod(stat.S_IREAD | stat.S_IWRITE)
            fn(path)

        try:
            shutil.rmtree(folder, **{"onexc" if sys.version_info >= (3, 12) else "onerror": retry})
        except OSError as exc:
            raise Conflict("could not remove isolation") from exc

    def create(self, key, *, origin=None, seeds=None):
        check_repository(self.root)
        # Create the shared parent first. Resolving a missing child while another
        # thread creates its parent can produce a different Windows path.
        try:
            self.home.mkdir(parents=True, exist_ok=True)
            folder = self._dir(key)
            folder.mkdir()
        except OSError as exc:
            raise Conflict("isolation already exists or unavailable") from exc
        try:
            source = self.workspace(origin) if origin else self.root
            meta = capture(source, folder)
            if origin:
                _, common = self._manifest(origin)
                if meta["files"] != common["files"]:
                    raise Conflict("parallel baseline changed")
                meta.update(head=common["head"], origin=origin, inherited={})
                # Approved predecessor bytes become this child's starting point, not a new edit.
                for path, text in (seeds or {}).items():
                    data = text.encode()
                    meta["inherited"][path] = meta["files"].get(path)
                    for name in ("base", "work"):
                        root = folder / name
                        if exclude(root, path):
                            raise Conflict("invalid inherited file")
                        (root / path).write_bytes(data)
                    meta["files"][path] = sha(data)
                meta["file_count"] = len(meta["files"])
            meta.update(format="miao.isolation.v1", id=key, source=str(self.root), workspace=str(folder / "work"))
            (folder / "manifest.json").write_text(json.dumps(meta), encoding="utf-8")
            return self.info(key)
        except (OSError, ValueError, Conflict) as exc:
            self._remove(key)
            if isinstance(exc, Conflict):
                raise
            raise Conflict("could not capture isolation") from exc

    def workspace(self, key):
        folder, _ = self._manifest(key)
        work = folder / "work"
        if any(link(p) or not p.is_dir() for p in (folder / "repo", folder / "base", work)):
            raise Conflict("isolation directory changed")
        check_repository(work, folder / "repo")
        return work

    def info(self, key):
        _, meta = self._manifest(key)
        return {k: v for k, v in meta.items() if k not in ("files", "format", "inherited")}

    def verify(self, key, allowed):
        """Require the captured baseline plus exactly the acknowledged edits."""
        work = self.workspace(key)
        folder, meta = self._manifest(key)
        initial = meta["files"]
        expected = initial | allowed
        for path in names(work, "--cached", "--others", "--exclude-standard") - expected.keys():
            if exclude(work, path) != "dependency_or_build" and (work / path).exists():
                raise Conflict("checkpoint has unrecorded files")
        for root, versions in ((folder / "base", initial), (work, expected)):
            for path, digest in versions.items():
                if exclude(root, path) or sha(content(root, path)) != digest:
                    raise Conflict(f"checkpoint file changed: {path}")

    def baseline(self, key, path):
        folder, meta = self._manifest(key)
        root = folder / "base"
        if link(root) or exclude(root, path):
            raise Conflict("invalid parallel baseline")
        data = content(root, path)
        if sha(data) != meta["files"].get(path):
            raise Conflict("parallel baseline changed")
        return data

    def list(self):
        if not self.home.exists() or link(self.home):
            return []
        rows = []
        for folder in sorted(self.home.iterdir()):
            try:
                rows.append(self.info(folder.name))
            except Conflict:
                continue
        return rows

    def _review(self, key, allowed, publish, recorded_only=False, measure=None):
        check_repository(self.root)
        work = self.workspace(key)
        base = work.parent / "base"
        _, meta = self._manifest(key)
        initial = meta["files"]
        visible = names(work, "--cached", "--others", "--exclude-standard")
        files, edits, diffs, skipped = [], [], bytearray(), list(meta["skipped"])
        paths = allowed.keys() if publish or recorded_only else initial.keys() | visible | allowed.keys()
        ignored = ignored_additions(self.root, paths - initial.keys())
        for path in sorted(paths):
            reason = exclude(work, path)
            if reason or path in ignored or (path not in visible and path not in initial):
                if publish:
                    raise Conflict(f"cannot publish excluded file: {path}")
                skipped.append({"path": path, "reason": reason or "ignored"})
                continue
            before = None
            if path in initial:
                if exclude(base, path):
                    raise Conflict("isolation baseline changed")
                before = content(base, path)
                if sha(before) != initial[path]:
                    raise Conflict("isolation baseline changed")
            after = content(work, path)
            version = sha(after)
            if path not in allowed:
                reason = "unrecorded"
            elif version != allowed[path] or after is None:
                reason = "version_changed"
            elif exclude(self.root, path) or sha(content(self.root, path)) != meta.get("inherited", {}).get(
                    path, initial.get(path)):
                reason = "source_changed"
            elif not (self.root / path).parent.is_dir():
                reason = "missing_parent"
            elif before == b"":
                reason = "empty_original"
            if publish and reason:
                raise Conflict(f"cannot publish {path}: {reason}")
            if before == after:
                # A test can restore a file to baseline, hiding a change to the approved version.
                if path in allowed and reason:
                    skipped.append({"path": path, "reason": reason})
                continue
            status = "added" if before is None else "deleted" if after is None else "modified"
            try:
                if b"\0" in (before or b"") or b"\0" in (after or b""):
                    raise ValueError()
                if publish:
                    edits.append({"path": path, "old": (before or b"").decode(), "new": after.decode(),
                                  "expected_sha256": initial.get(path, "new")})
                elif measure is not None:
                    measure((before or b"").decode(), (after or b"").decode())
                elif len(diffs) <= MAX_DIFF:
                    diff = diff_text(path, before, after).encode()
                    diffs.extend(diff[:MAX_DIFF + 1 - len(diffs)])
            except ValueError:
                if publish:
                    raise Conflict(f"cannot publish binary file: {path}") from None
                reason = "binary"
            files.append({"path": path, "status": status, "eligible": reason is None, "reason": reason,
                          "before_sha256": initial.get(path), "sha256": version})
        if publish:
            if len(edits) > 16 or len(json.dumps({"edits": edits}, ensure_ascii=False, separators=(",", ":")).encode()) > 65536:
                raise Conflict("publication exceeds one edit_files batch")
            return edits
        return {"id": key, "files": files, "diff": diffs[:MAX_DIFF].decode(errors="ignore"),
                "truncated": len(diffs) > MAX_DIFF, "skipped": skipped}

    def preview(self, key, allowed, recorded_only=False, *, measure=None):
        """An optional metric consumes the same checked texts in place of rendering a diff."""
        return self._review(key, allowed, False, recorded_only, measure)

    def edits(self, key, allowed):
        return self._review(key, allowed, True)

    def discard(self, key, *, missing_ok=False):
        if not missing_ok or self._dir(key).exists():
            self._manifest(key)
            self._remove(key)
        return {"id": key, "discarded": True}
