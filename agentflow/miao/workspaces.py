"""Bind index, edits, test jobs and publication to a single working directory."""
import asyncio
from functools import lru_cache

from . import recovery, test_profiles
from .clients import Runner
from .isolation import Isolation
from .lsp import LanguageServices
from .project_index import ProjectIndex
from .store import Conflict, uid


class Workspaces:
    def __init__(self, store, runner):
        self.store, self.main = store, runner
        self.isolated = Isolation(runner.root, runner.jobs_dir.parent)
        self.active = {}
        self.lock = asyncio.Lock()
        self.index = lru_cache(maxsize=4)(ProjectIndex)
        self.lsp = LanguageServices()
        self.parallel = None

    def root(self, rid=None):
        if rid is None:
            return self.main.root
        if not self.store.last(rid, "isolation") or self.store.last(rid, "discarded"):
            raise Conflict("isolation unavailable")
        return self.isolated.workspace(rid)

    def _private(self, root):
        runner = Runner(self.main.binary, root, root.parent / "jobs")
        test_profiles.configure(runner)
        return runner

    async def open(self, rid):
        if not self.store.last(rid, "isolation"):
            # Capture has no cancellable subprocess API. Finish recording it even on cancel.
            if group := self.store.last(rid, "parallel"):
                task = asyncio.create_task(self.parallel.prepare(rid, group))
            else:
                task = asyncio.create_task(asyncio.to_thread(self.isolated.create, rid))
            try:
                await asyncio.shield(task)
            finally:
                info = await task
                with self.store.db:
                    self.store.event(rid, "isolation", info)
        self.active[rid] = await asyncio.to_thread(self._private, self.root(rid))

    async def close(self, rid):
        if runner := self.active.pop(rid, None):
            await runner.close()

    def jobs(self, rid):
        if self.store.last(rid, "isolation"):
            return self.isolated.home / rid / "jobs"
        return self.main.jobs_dir

    async def status(self, rid, job_id):
        call = {"name": "bg_status", "arguments": {"job_id": job_id}}
        if rid in self.active or not self.store.last(rid, "isolation"):
            return await self.active.get(rid, self.main).execute(uid(), call, False)
        if self.store.last(rid, "discarded"):
            return {"status": "failed", "error": "job_not_found"}
        runner = await asyncio.to_thread(self._private, self.root(rid))
        try:
            return await runner.execute(uid(), call, False)
        finally:
            await runner.close()

    async def query(self, rid, kind, query="", path="", line=1, column=1):
        index = self.index(self.root(rid))
        if kind == "lsp":
            return await self.lsp.query(index, path, line, column)
        if kind == "index":
            return await asyncio.to_thread(index.refresh)
        if kind in ("tree", "file"):
            return await asyncio.to_thread(index.browse, kind, path, line)
        if kind == "symbols":
            return await asyncio.to_thread(index.lookup, query, path)
        return await asyncio.to_thread(index.context, query)

    async def reconcile(self, rid):
        op = self.store.pending(rid)
        if self.store.run(rid)["state"] != "unknown" or not op or op["state"] != "unknown":
            raise Conflict("no interrupted operation")
        root = self.root(rid if self.store.mode(rid) == "isolated" else None)
        return await asyncio.to_thread(recovery.reconcile, root, self.jobs(rid).parent / "changes", op)

    async def preview(self, rid, recorded_only=False):
        self.root(rid)
        preview = await asyncio.to_thread(self.isolated.preview, rid, self.store.allowed_files(rid), recorded_only)
        return self.store.last(rid, "isolation") | preview | {"published": bool(self.store.last(rid, "published"))}

    async def edits(self, rid):
        if (self.store.last(rid, "parallel") or {}).get("task"):
            raise Conflict("publish through the parallel integration")
        if self.store.last(rid, "published") or self.store.last(rid, "discarded"):
            raise Conflict("isolation already published or discarded")
        if (self.store.run(rid)["state"] != "completed"
                or (self.store.last(rid, "review") or {}).get("verdict") != "pass"):
            raise Conflict("complete validation and review before publishing")
        edits = await asyncio.to_thread(self.isolated.edits, rid, self.store.allowed_files(rid))
        if not edits:
            raise Conflict("no recorded changes to publish")
        return edits

    async def owner_action(self, rid, discard):
        async with self.lock:
            self.root(rid)
            if discard and self.store.last(rid, "parallel"):
                raise Conflict("discard the whole parallel group")
            if rid in self.active or self.store.run(rid)["state"] not in ("completed", "cancelled", "blocked"):
                raise Conflict("finish the isolated run first")
            previous = self.store.last(rid, "publication")
            if previous and self.store.run(previous)["state"] not in ("completed", "cancelled", "blocked"):
                raise Conflict("resolve the pending publication first")
            if discard:
                root = self.root(rid)
                await self.lsp.close(root)
                await self.lsp.close(root.parent / "base")
                result = await asyncio.to_thread(self.isolated.discard, rid)
                with self.store.db:
                    self.store.event(rid, "discarded", True)
                self.index.cache_clear()
                return result
            action = {"name": "edit_files", "arguments": {"edits": await self.edits(rid)},
                      "binding": {"source_run": rid}}
            run_id, _ = self.store.create("local_" + uid()[:12], uid(), "回写隔离变更 " + rid,
                                          "local", "code", action=action)
            return run_id
