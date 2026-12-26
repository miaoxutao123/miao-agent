"""Compare an interrupted file operation with its original Rust change images. Read only."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat


WRITES = {"edit_files", "write_file", "apply_patch", "rollback_changes"}
MAX_FILE = 2 * 1024 * 1024


def _regular(path, *, directory=False):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if (not kind(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not directory and info.st_nlink != 1):
        raise ValueError("unsafe file")
    return info


def _read(path, limit):
    original = _regular(path)
    if original.st_size > limit:
        raise ValueError("too large")
    with path.open("rb") as source:
        if not os.path.samestat(os.fstat(source.fileno()), original):
            raise ValueError("file changed")
        data = source.read(limit + 1)
    if len(data) > limit:
        raise ValueError("too large")
    return data


def _marker(path, operation):
    try:
        return _read(path, 128) == operation.encode()
    except FileNotFoundError:
        return False


def _snapshot(text):
    return sha256(text.encode()).hexdigest() if text is not None else None


def _same_edit(edit, image):
    before = image["before"]
    old, new = edit["old"], edit["new"]
    if edit["path"] != image["path"] or edit["expected_sha256"] != (image["before_sha256"] or "new"):
        return False
    if before is None:
        return old == "" and new == image["after"]
    # Match workspace/changes.rs when a model uses LF hunks on a CRLF file.
    if "\n" in old and "\r" not in old and "\r\n" in before and "\n" not in before.replace("\r\n", ""):
        old = old.replace("\n", "\r\n")
        if "\r" not in new:
            new = new.replace("\n", "\r\n")
    return old and before.find(old) == before.rfind(old) != -1 and before.replace(old, new, 1) == image["after"]


def _matches(body, images):
    if not isinstance(images, list) or not 1 <= len(images) <= 16:
        return False
    seen = set()
    for file in images:
        path = os.path.normcase(file["path"])
        if (path in seen or _snapshot(file["before"]) != file["before_sha256"]
                or not isinstance(file["after"], str) or _snapshot(file["after"]) != file["sha256"]):
            return False
        seen.add(path)
    args, name = body["arguments"], body["name"]
    if name == "rollback_changes":
        return body["binding"]["files"] == [
            {"path": f["path"], "before_sha256": f["before_sha256"], "sha256": f["sha256"],
             "bytes": len(f["after"].encode())} for f in images]
    if name == "write_file":
        return len(images) == 1 and images[0]["before"] is None and (
            args["path"], args["content"]) == (images[0]["path"], images[0]["after"])
    edits = args["edits"] if name == "edit_files" else [args]
    return len(edits) == len(images) and all(_same_edit(e, f) for e, f in zip(edits, images))


def _inspect(root, file):
    relative = file["path"]
    item = {"path": relative, "state": "unavailable", "actual_sha256": None,
            "bytes": len(file["after"].encode()),
            "before_sha256": file["before_sha256"], "sha256": file["sha256"]}
    path = root
    try:
        parts = relative.split("/")
        for index, part in enumerate(parts):
            if (not part or part.startswith(".") or part.endswith((" ", ".")) or "\\" in part or ":" in part
                    or os.name == "nt" and (os.path.isreserved(part) if hasattr(os.path, "isreserved")
                                             else Path(part).is_reserved())):
                return item
            path = path / part
            if index < len(parts) - 1:
                _regular(path, directory=True)
        try:
            actual = sha256(_read(path, MAX_FILE)).hexdigest()
        except FileNotFoundError:
            actual = None
    except (OSError, ValueError):
        return item
    item["actual_sha256"] = actual
    item["state"] = ("after" if actual == file["sha256"] else
                     "before" if actual == file["before_sha256"] else "diverged")
    return item


def reconcile(root: Path, changes_dir: Path, op):
    """Read a pending Store row or view. States always refer to the forward edit."""
    body = json.loads(op["body"]) if isinstance(op["body"], str) else op["body"]
    name, operation = body["name"], op["id"]
    change = body["arguments"].get("change_id") if name == "rollback_changes" else operation
    result = {"name": name, "operation_id": operation, "change_id": change, "state": "unavailable",
              "applied": False, "rolled_back": False, "files": []}
    if name not in WRITES or not isinstance(change, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", change):
        return result | {"reason": "unsupported_operation"}
    try:
        folder = changes_dir / change
        for path in (root, changes_dir, folder):
            _regular(path, directory=True)
        manifest = json.loads(_read(folder / "manifest.json", 16 * MAX_FILE * 12 + 65536))
        # Rust canonicalizes the Windows path using the extended-length prefix.
        saved = Path(manifest["root"].removeprefix("\\\\?\\") if os.name == "nt" else manifest["root"])
        if saved != root.resolve(strict=True):
            return result | {"reason": "wrong_workspace"}
        if not _matches(body, manifest["files"]):
            return result | {"reason": "manifest_mismatch"}
        result["applied"] = _marker(folder / "applied", change)
        rollback = folder / "rolled_back"
        result["rolled_back"] = (_marker(rollback, operation) if name == "rollback_changes"
                                 else os.path.lexists(rollback))
    except FileNotFoundError:
        return result | {"reason": "manifest_missing"}
    except (KeyError, OSError, AttributeError, TypeError, ValueError, RecursionError):
        return result | {"reason": "invalid_manifest"}
    result["files"] = [_inspect(root, f) for f in manifest["files"]]
    states = {f["state"] for f in result["files"]}
    if "unavailable" in states:
        return result | {"reason": "file_unavailable"}
    if "diverged" in states:
        result["state"] = "diverged"
    else:
        result["state"] = next(iter(states)) if len(states) == 1 else "mixed"
    return result
