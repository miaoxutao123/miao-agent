"""Local, content-addressed media and an asyncio worker for trusted in-process adapters."""
import asyncio
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
import io
import json
from pathlib import Path
import sqlite3
import struct
from typing import Awaitable, Callable
from uuid import uuid4
import wave
import zlib

MAX_BYTES = 32 * 1024 * 1024
PNG = b"\x89PNG\r\n\x1a\n"
RECIPE = "application/vnd.miao.recipe+json"
BLEND = "application/x-blender"
DDL = """
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS assets(
 id TEXT PRIMARY KEY, sha256 TEXT NOT NULL UNIQUE, mime TEXT NOT NULL, size INTEGER NOT NULL,
 preview TEXT NOT NULL, data BLOB NOT NULL, created INTEGER DEFAULT(unixepoch()));
CREATE TABLE IF NOT EXISTS jobs(
 id TEXT PRIMARY KEY, adapter TEXT NOT NULL, input TEXT NOT NULL REFERENCES assets(id),
 vram_mib INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'queued', progress INTEGER NOT NULL DEFAULT 0,
 output TEXT REFERENCES assets(id), error TEXT, created INTEGER DEFAULT(unixepoch()));
CREATE INDEX IF NOT EXISTS media_jobs_state ON jobs(state);
CREATE INDEX IF NOT EXISTS media_jobs_output ON jobs(output);
CREATE TABLE IF NOT EXISTS native_files(
 job TEXT PRIMARY KEY REFERENCES jobs(id), asset TEXT NOT NULL REFERENCES assets(id));
"""


def jpeg_preview(data):
    """Read SOF dimensions without a second image decoder or pixel allocation."""
    pos = 2
    while pos + 4 <= len(data) and data[pos] == 0xff:
        pos += 1
        while pos < len(data) and data[pos] == 0xff:
            pos += 1
        if pos + 3 > len(data) or data[pos] in (0xda, 0xd9):
            break
        marker = data[pos]
        pos += 1
        size = int.from_bytes(data[pos:pos+2], "big")
        if size < 2 or pos + size > len(data):
            break
        if marker in (0xc0, 0xc1, 0xc2) and size >= 8:
            height, width = struct.unpack_from(">HH", data, pos + 3)
            if width and height:
                return {"width": width, "height": height}
        pos += size
    return {"kind":"image"}


def describe(data):
    """Record preview hints from bytes, never file extensions or user-supplied markup."""
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_BYTES:
        raise ValueError("media must be 1 byte to 32 MiB")
    if data.startswith(b"RIFF") and data[8:12] == b"WAVE":
        with wave.open(io.BytesIO(data)) as src:
            frames, rate = src.getnframes(), src.getframerate()
            if not frames or not rate or frames * src.getnchannels() * src.getsampwidth() > len(data):
                raise ValueError("invalid PCM length")
            return "audio/wav", {"duration_ms": round(frames * 1000 / rate), "sample_rate": rate,
                                 "channels": src.getnchannels(), "bits": 8 * src.getsampwidth()}
    if data.startswith(PNG + b"\x00\x00\x00\rIHDR") and len(data) >= 33:
        width, height = struct.unpack_from(">II", data, 16)
        if width and height:
            return "image/png", {"width": width, "height": height}
    if data.startswith((b"GIF87a", b"GIF89a")) and len(data) >= 13:
        width, height = struct.unpack_from("<HH", data, 6)
        return "image/gif", {"width": width, "height": height}
    if data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9"):
        return "image/jpeg", jpeg_preview(data)
    if data[4:8] == b"ftyp" and data[8:12] in (b"isom", b"iso2", b"mp41", b"mp42", b"avc1"):
        return "video/mp4", {"kind": "video"}
    raise ValueError("unsupported media signature")


class MediaStore:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.root / "media.sqlite")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(DDL)

    def close(self):
        self.db.close()

    def _add(self, data, internal=None):
        if internal is None:
            mime, preview = describe(data)
        elif internal == RECIPE and len(data) <= 16384:
            mime, preview = internal, {"kind": "recipe"}
        elif internal == BLEND and data.startswith(b"BLENDER") and len(data) <= MAX_BYTES:
            mime, preview = internal, {"kind": "scene"}
        else:
            raise ValueError("invalid internal media")
        digest = sha256(data).hexdigest()
        ident = "media_" + digest
        self.db.execute("""INSERT INTO assets(id,sha256,mime,size,preview,data)
            VALUES(?,?,?,?,?,?) ON CONFLICT(sha256) DO NOTHING""",
            (ident, digest, mime, len(data), json.dumps(preview), data))
        return ident

    def add(self, data):
        with self.db:
            return self._add(data)

    def asset(self, ident):
        row = self.db.execute("SELECT id,sha256,mime,size,preview,created FROM assets WHERE id=?", (ident,)).fetchone()
        if not row:
            raise KeyError(ident)
        sources = self.db.execute("""SELECT id,adapter,input FROM jobs
            WHERE output=? OR id IN (SELECT job FROM native_files WHERE asset=?) ORDER BY rowid""", (ident,ident))
        return dict(row) | {"preview": json.loads(row["preview"]), "sources": [dict(s) for s in sources]}

    def assets(self):
        # A list view needs metadata and provenance, but never the binary content.
        rows = self.db.execute("SELECT id,sha256,mime,size,preview,created FROM assets ORDER BY rowid")
        items = {row["id"]: dict(row) | {"preview": json.loads(row["preview"]), "sources": []}
                 for row in rows}
        links = self.db.execute("""SELECT j.id,j.adapter,j.input,j.output,n.asset FROM jobs j
            LEFT JOIN native_files n ON n.job=j.id ORDER BY j.rowid""")
        for row in links:
            for ident in {row["output"], row["asset"]} - {None}:
                items[ident]["sources"].append({k: row[k] for k in ("id","adapter","input")})
        return list(items.values())

    def recipes(self):
        rows = self.db.execute("SELECT id,data,sha256 FROM assets WHERE mime=?", (RECIPE,))
        recipes = {}
        for row in rows:
            if sha256(row["data"]).hexdigest() != row["sha256"]:
                raise ValueError("missing or corrupt media")
            recipes[row["id"]] = json.loads(row["data"])
        return recipes

    def data(self, ident):
        row = self.db.execute("SELECT data,sha256 FROM assets WHERE id=?", (ident,)).fetchone()
        if not row or sha256(row["data"]).hexdigest() != row["sha256"]:
            raise ValueError("missing or corrupt media")
        return row["data"]

    def job(self, ident):
        row = self.db.execute("SELECT * FROM jobs WHERE id=?", (ident,)).fetchone()
        if not row:
            raise KeyError(ident)
        return dict(row)

    def jobs(self):
        return [dict(row) for row in self.db.execute("SELECT * FROM jobs ORDER BY rowid")]

    def cancel(self, ident):
        with self.db:
            return bool(self.db.execute("""UPDATE jobs SET state='cancelled'
                WHERE id=? AND state IN ('queued','running')""", (ident,)).rowcount)


@dataclass(frozen=True)
class Adapter:
    mime: str
    vram_mib: int
    run: Callable[[bytes, Callable[[int], None]], Awaitable[bytes | tuple[bytes, bytes]]]


def png_rgb(width, height, pixels):
    def chunk(kind, payload):
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return PNG + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"")


async def waveform(data, progress):
    """Generate a compact RGB PNG waveform from mono 16-bit PCM with no external codec."""
    width, height = 320, 96
    peaks = [0] * width
    with wave.open(io.BytesIO(data)) as src:
        if src.getnchannels() != 1 or src.getsampwidth() != 2:
            raise ValueError("requires signed mono 16-bit PCM")
        total = src.getnframes()
        for x in range(width):
            start, end = total * x // width, total * (x + 1) // width
            samples = src.readframes(end - start)
            if len(samples) != (end - start) * 2:
                raise ValueError("truncated PCM")
            peaks[x] = max((abs(v) for v, in struct.iter_unpack("<h", samples)), default=0)
            if x % 32 == 0:
                progress(5 + x // 4)
                await asyncio.sleep(0)
    progress(85)
    pixels = bytearray()
    for y in range(height):
        pixels.append(0)
        for x, peak in enumerate(peaks):
            if abs(y - height // 2) <= peak * 44 // 32768:
                pixels.extend(b"\x62\xe2\xc0")
            else:
                pixels.extend(b"\x1e\x34\x4a" if x % 40 == 0 or y % 24 == 0 else b"\x10\x1c\x2c")

    return png_rgb(width, height, pixels)


class MediaDispatchError(Exception):
    """A provider may have charged for a lost response. Do not retry it."""
    def __init__(self, *, rejected):
        self.rejected = rejected


class MediaQueue:
    """One explicit drain per catalog. A job reserves its adapter's declared capacity until it exits."""
    def __init__(self, store, *, parallel=2, vram_mib=0, adapters=None, admit=None):
        if type(parallel) is not int or parallel < 1 or type(vram_mib) is not int or vram_mib < 0:
            raise ValueError("invalid media limits")
        self.store = store
        self.parallel = parallel
        self.vram_mib = vram_mib
        self.admit = admit
        self.adapters = {"waveform.v1": Adapter("audio/wav", 0, waveform)} if adapters is None else dict(adapters)
        if any(type(a.vram_mib) is not int or a.vram_mib < 0 for a in self.adapters.values()):
            raise ValueError("invalid adapter reservation")

    def submit(self, source, adapter="waveform.v1", *, recipe=None, request_id=None):
        spec = self.adapters[adapter]
        ident = request_id or uuid4().hex
        with self.store.db as db:
            if recipe is not None:
                if source is not None or spec.mime != RECIPE:
                    raise ValueError("unexpected recipe")
                source = self.store._add(json.dumps(recipe, sort_keys=True, ensure_ascii=False).encode(), RECIPE)
            if spec.mime != self.store.asset(source)["mime"] or spec.vram_mib > self.vram_mib:
                raise ValueError("incompatible media or insufficient VRAM budget")
            db.execute("INSERT INTO jobs(id,adapter,input,vram_mib) VALUES(?,?,?,?)",
                       (ident, adapter, source, spec.vram_mib))
        return ident

    async def _execute(self, job, spec):
        ident, db = job["id"], self.store.db

        def progress(value):
            if type(value) is not int or not 0 <= value < 100:
                raise ValueError("invalid progress")
            with db:
                changed = db.execute("""UPDATE jobs SET progress=?
                    WHERE id=? AND state='running' AND progress<=?""", (value, ident, value))
                if not changed.rowcount:
                    raise ValueError("stale progress")
        try:
            result = await spec.run(self.store.data(job["input"]), progress)
            # Commit the output, provenance and final state in the same transaction.
            with db:
                if db.execute("""UPDATE jobs SET state='completed',progress=100
                                  WHERE id=? AND state='running'""", (ident,)).rowcount:
                    if isinstance(result, tuple):
                        result, native = result
                        db.execute("INSERT INTO native_files VALUES(?,?)", (ident, self.store._add(native, BLEND)))
                    output = self.store._add(result)
                    db.execute("UPDATE jobs SET output=? WHERE id=?", (output, ident))
        except MediaDispatchError as exc:
            state, code = ("failed", "provider_rejected") if exc.rejected else ("unknown", "provider_unconfirmed")
            with db:
                db.execute("UPDATE jobs SET state=?,error=? WHERE id=? AND state='running'", (state, code, ident))
        except Exception:
            with db:
                db.execute("""UPDATE jobs SET state='failed',error='adapter_failed'
                              WHERE id=? AND state='running'""", (ident,))

    async def drain(self, accepted=None):
        # A separate SQLite lock is released by the OS even on process death.
        with closing(sqlite3.connect(self.store.root / "worker.lock", timeout=0)) as lock:
            try:
                lock.execute("BEGIN EXCLUSIVE")
            except sqlite3.OperationalError as exc:
                raise RuntimeError("media worker already active") from exc
            db = self.store.db
            with db:
                db.execute("UPDATE jobs SET state='unknown',error='worker_interrupted' WHERE state='running'")
            active = {}
            try:
                while True:
                    for ident, (task, _) in list(active.items()):
                        if task.done():
                            del active[ident]
                            if not task.cancelled():
                                task.result()
                        elif self.store.job(ident)["state"] == "cancelled":
                            task.cancel()
                    reserved = sum(cost for _, cost in active.values())
                    for job in db.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY rowid").fetchall():
                        if accepted is not None and job["id"] not in accepted:
                            continue
                        if len(active) == self.parallel:
                            break
                        ident, cost = job["id"], job["vram_mib"]
                        spec = self.adapters.get(job["adapter"])
                        if (not spec or spec.vram_mib != cost or cost > self.vram_mib
                                or spec.mime != self.store.asset(job["input"])["mime"]):
                            with db:
                                db.execute("""UPDATE jobs SET state='failed',error='adapter_unavailable'
                                              WHERE id=? AND state='queued'""", (ident,))
                            continue
                        if cost + reserved > self.vram_mib:
                            continue
                        if cost and self.admit:
                            if reserved:
                                continue
                            if not await self.admit(cost):
                                with db:
                                    db.execute("""UPDATE jobs SET state='failed',error='insufficient_vram'
                                                  WHERE id=? AND state='queued'""", (ident,))
                                continue
                        with db:
                            if not db.execute("UPDATE jobs SET state='running' WHERE id=? AND state='queued'",
                                              (ident,)).rowcount:
                                continue
                        active[ident] = asyncio.create_task(self._execute(job, spec)), cost
                        reserved += cost
                    if not active:
                        return
                    await asyncio.wait([t for t, _ in active.values()], timeout=0.05,
                                       return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task, _ in active.values():
                    task.cancel()
                await asyncio.gather(*(t for t, _ in active.values()), return_exceptions=True)
                with db:
                    db.execute("UPDATE jobs SET state='unknown',error='worker_interrupted' WHERE state='running'")
