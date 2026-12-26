"""Own async work for the daemon lifetime. Clients follow SQLite by durable cursor."""
import asyncio

from . import checkpoints
from .clients import encode
from .store import Conflict


class Dispatch:
    def __init__(self, engine):
        self.engine = engine
        self.store = engine.store
        self.tasks = {}
        self.signals = {}
        self.closing = False
        self.on_finish = None
        self.changed = asyncio.Event()
        self.store.notify = self.wake

    def wake(self, rid):
        if rid in self.signals:
            self.signals[rid].set()
            self.signals[rid] = asyncio.Event()

    async def prepare_resume(self, rid, checkpoint_seq=None, verify_receipt=False):
        if (checkpoint_seq is not None and type(checkpoint_seq) is not int) or type(verify_receipt) is not bool:
            raise ValueError()
        await checkpoints.prepare(self, rid, checkpoint_seq, verify_receipt)

    def schedule(self, rid, approval=None):
        if self.closing:
            raise Conflict("daemon stopping")
        if rid in self.tasks:
            raise Conflict("run is active")
        if approval:
            self.store.decide(rid, *approval)
            self.store.reopened.discard(rid)
        elif self.store.run(rid)["state"] == "paused":
            with self.store.db:
                self.store.event(rid, "pause_requested", False)
                self.store.state(rid, "ready")
        self.signals[rid] = asyncio.Event()
        task = asyncio.create_task(self.engine.advance(rid), name="run-" + rid)
        self.tasks[rid] = task
        task.add_done_callback(lambda done: self.finished(rid, done))
        return task

    def cancel(self, rid):
        self.store.cancel(rid)
        self.stop_cancelled(rid)
        return self.store.view(rid)

    def stop_cancelled(self, rid):
        # An external operation already in progress owns its receipt until it returns.
        if rid in self.tasks and self.store.run(rid)["state"] == "cancelled":
            self.tasks[rid].cancel()

    def finished(self, rid, task):
        self.tasks.pop(rid)
        if not task.cancelled() and (error := task.exception()):
            # A remote query can reject a changed binding. Leave that receipt unknown.
            if self.store.run(rid)["state"] not in ("blocked", "unknown", "completed", "cancelled"):
                with self.store.db:
                    self.store.unknown(rid, None, type(error).__name__)
        self.signals.pop(rid).set()
        if self.on_finish and not self.closing:
            self.on_finish(rid)
        self.changed.set()

    async def stream(self, rid, cursor):
        while True:
            signal = self.signals.get(rid)
            events = self.store.events(rid, cursor)
            for event in events:
                cursor = event["seq"]
                yield f"id: {cursor}\nevent: {event['kind']}\ndata: {encode(event)}\n\n"
            if events:
                continue
            if signal is None:
                return
            try:
                await asyncio.wait_for(signal.wait(), 10)
            except TimeoutError:
                yield ": keepalive\n\n"

    async def close(self, drain=0):
        self.closing = True
        pending = list(self.tasks.values())
        if pending and drain:
            _, pending = await asyncio.wait(pending, timeout=drain)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        self.store.notify = None
