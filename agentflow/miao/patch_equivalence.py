"""Match a proposal to independently generated, reviewed bytes before an isolated test.

Only trusted Python code can supply variants or a probe. A receipt never grants the
right to edit a worktree, run a project command or publish a result.
"""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from . import test_profiles
from .clients import Runner


def queue_proposal(store, rid, source, edits):
    """Queue read-only context windows and one ordinary reviewable, version-bound edit.

    This entry point belongs to the owner of a new isolated run. It cannot execute edits.
    Any unrecognized operation, extra field or preapproved binding is excluded by construction.
    """
    from . import milestones
    from .store import uid

    if (store.mode(rid) != "isolated" or store.last(rid, "plan") or store.pending(rid)
            or store.run(rid)["state"] != "ready" or store.auto(rid)):
        raise ValueError("expected a fresh manual isolated run")
    reads, changes, versions = [], [], {}
    for edit in edits:
        name, line, old, new = (edit[k] for k in ("path", "line", "old", "new"))
        text = source[name]
        if (name in versions or not old or old == new or text.find(old) != text.rfind(old)
                or text.find(old) < 0 or line != text.count("\n", 0, text.index(old)) + 1):
            raise ValueError("location not unique or changed")
        versions[name] = digest(text)
        reads.append(dict(id=uid(), name="read_file", arguments=dict(path=name, offset=max(0, line-7), limit=13)))
        changes.append(dict(path=name, old=old, new=new, expected_sha256=versions[name]))
    if not changes:
        raise ValueError("empty proposal")
    call = dict(id=uid(), name="edit_files", arguments=dict(edits=changes))
    with store.db:
        store.event(rid, "plan", milestones.plan(store.run(rid), "EDIT 核实源码并提交已组装的修改"))
        request = uid()
        store.event(rid, "prepared_proposal", {"versions":versions, "request_id":request})
        store._queue(rid, request, dict(role="assistant", content="", tool_calls=reads + [call]), None)
    return versions


def digest(text):
    return sha256(text.encode("utf8", "surrogateescape")).hexdigest()


def tree_digest(tree):
    names = sorted(tree)
    return digest("".join(digest(path) + digest(tree[path]) for path in names))


@dataclass(frozen=True)
class Variant:
    """A reviewed source template and, optionally, a finite-domain discrimination test."""
    before: str
    after: str
    kind: str
    count: int = 0
    witness: dict | None = None

    @classmethod
    def compare(cls, before, after, kind, inputs, reference, alternative):
        count = 0
        for count, value in enumerate(inputs, 1):
            expected, actual = reference(value), alternative(value)
            if type(expected) is not type(actual) or expected != actual:
                return cls(before, after, kind, count, dict(input=value, expected=expected, actual=actual))
        if not count:
            raise ValueError("empty comparison domain")
        return cls(before, after, kind, count)

    def image(self, source):
        if not self.before or self.before == self.after or source.count(self.before) != 1:
            raise ValueError("ambiguous or empty variant")
        return source.replace(self.before, self.after, 1)


class VerifiedImages:
    """Seal the base tree, approved edits and local tests before any inference."""

    def __init__(self, base, variants, profile):
        self.base = base.copy()
        self.profile = profile
        self.choices = {}
        for path, items in variants.items():
            entries = {}
            for item in items:
                result = item.image(base[path])
                if result in entries and entries[result] != item:
                    raise ValueError("conflicting attestations for one image")
                entries[result] = item
            if not entries:
                raise ValueError("empty variant list")
            self.choices[path] = entries
        self.fingerprint = tree_digest(base)
        self.scope = tree_digest({path: "".join(sorted(digest(text) for text, item in files.items()
                                                       if item.witness is None))
                                  for path, files in self.choices.items()})

    def match(self, path, proposed):
        """Return ONLY a source reconstructed before inference and a read-only diagnostic."""
        item = self.choices[path].get(proposed)
        if item is None:
            return None, {"kind": "outside_reviewed_scope"}
        info = dict(kind=item.kind, count=item.count, sha256=digest(proposed))
        if item.witness is not None:
            return None, info | {"example": item.witness}
        return item.image(self.base[path]), info

    async def verify(self, candidate, binary, probe):
        """Test in a fresh runner. The owner-supplied probe receives only reconstructed files."""
        reviewed = self.base.copy()
        for path in self.choices:
            text, _ = self.match(path, candidate[path])
            if text is None:
                raise ValueError("candidate not verified")
            reviewed[path] = text
        if reviewed != candidate:
            raise ValueError("candidate tree changed")
        proof = dict(seed_sha256=self.fingerprint, scope_sha256=self.scope,
                     image_sha256=tree_digest(reviewed), profile=self.profile)
        with TemporaryDirectory(prefix="eq-") as tmp:
            base = Path(tmp).resolve()
            work = base / "work"
            work.mkdir()
            runner = Runner(binary, work, base / "jobs")
            test_profiles.configure(runner)
            try:
                result = await probe(runner, reviewed)
            finally:
                await runner.close()
        return result, proof
