"""No hardware, model, media library or network required."""
import asyncio
from contextlib import closing
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import wave
import zlib

from miao.media import Adapter, MediaQueue, MediaStore, PNG

ROOT = Path(__file__).resolve().parents[2]


def pcm(value=100):
    data = io.BytesIO()
    with wave.open(data, "wb") as f:
        f.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        f.writeframes(value.to_bytes(2, "little") * 800)
    return data.getvalue()


class MediaTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = self.enterContext(closing(MediaStore(self.root)))
        self.source = self.store.add(pcm())

    async def test_dedup_lineage_and_real_png(self):
        self.assertEqual(self.source, self.store.add(pcm()))
        self.assertEqual(self.store.asset(self.source)["preview"]["duration_ms"], 100)
        queue = MediaQueue(self.store)
        ids = [queue.submit(self.source) for _ in range(2)]
        await queue.drain()
        self.assertEqual(len(self.store.assets()), 2)
        output = self.store.job(ids[0])["output"]
        info = self.store.asset(output)
        self.assertEqual(info["preview"], {"width": 320, "height": 96})
        self.assertEqual(info["sources"], [{"id": i, "adapter": "waveform.v1", "input": self.source} for i in ids])
        self.assertFalse(self.store.cancel(ids[0]))
        with self.assertRaises(ValueError):
            queue.submit(output)
        with closing(MediaStore(self.root)) as other:
            data = other.data(output)
            self.assertEqual(sha256(data).hexdigest(), info["sha256"])
            self.assertTrue(data.startswith(PNG))
            self.assertEqual(len(zlib.decompress(data[data.index(b"IDAT")+4:])), 96 * (1 + 320 * 3))

    async def test_corrupt_data_and_invalid_outputs_never_publish(self):
        for invalid in (b"", b"<svg/>", b"plain text", b"RIFF"):
            with self.assertRaises(ValueError):
                self.store.add(invalid)

        async def invalid_result(data, progress):
            progress(60)
            return b"no supported signature"

        async def regression(data, progress):
            progress(40)
            progress(20)

        queue = MediaQueue(self.store, adapters={"bad": Adapter("audio/wav", 0, invalid_result),
                                                "back": Adapter("audio/wav", 0, regression)})
        ids = [queue.submit(self.source, name) for name in ("bad", "back")]
        await queue.drain()
        for ident in ids:
            self.assertEqual(self.store.job(ident)["state"], "failed")
            self.assertIsNone(self.store.job(ident)["output"])
        self.assertEqual(len(self.store.assets()), 1)
        with self.store.db as db:
            db.execute("UPDATE assets SET data=?", (pcm(333),))
        with self.assertRaises(ValueError):
            self.store.data(self.source)

    async def test_vram_parallelism_and_running_cancel(self):
        gate = asyncio.Event()
        ready = asyncio.Event()
        current = []
        peak = []

        def adapter(mib):
            async def run(data, progress):
                current.append(mib)
                try:
                    peak.append((len(current), sum(current)))
                    progress(25)
                    if len(current) == 2:
                        ready.set()
                    await gate.wait()
                    return pcm(200)
                finally:
                    current.remove(mib)
            return Adapter("audio/wav", mib, run)

        adapters = {"large": adapter(5), "small": adapter(2), "over": adapter(9), "cpu": adapter(0)}
        queue = MediaQueue(self.store, parallel=2, vram_mib=8, adapters=adapters)
        with self.assertRaises(ValueError):
            queue.submit(self.source, "over")
        a, b, c, d, e = [queue.submit(self.source, key) for key in ("large", "large", "small", "cpu", "small")]
        self.assertTrue(self.store.cancel(e))
        worker = asyncio.create_task(queue.drain())
        try:
            await asyncio.wait_for(ready.wait(), 3)
            with closing(MediaStore(self.root)) as peer:
                self.assertEqual([peer.job(i)["state"] for i in (a, b, c, d, e)],
                                 ["running", "queued", "running", "queued", "cancelled"])
                self.assertEqual(peer.job(a)["progress"], 25)
                with self.assertRaises(RuntimeError):
                    await MediaQueue(peer).drain()
                self.assertTrue(peer.cancel(a))
            async with asyncio.timeout(3):
                while self.store.job(b)["state"] != "running":
                    await asyncio.sleep(0.01)
        finally:
            gate.set()
            await asyncio.wait_for(worker, 3)
        self.assertEqual(self.store.job(a)["state"], "cancelled")
        self.assertIsNone(self.store.job(a)["output"])
        self.assertTrue(all(n <= 2 and total <= 8 for n, total in peak))
        self.assertTrue(all(self.store.job(i)["state"] == "completed" for i in (b, c, d)))

    async def test_declared_cost_change_fails_closed(self):
        queue = MediaQueue(self.store)
        ident = queue.submit(self.source)
        await MediaQueue(self.store, vram_mib=4, adapters={"waveform.v1": Adapter("audio/wav", 4, None)}).drain()
        self.assertEqual(self.store.job(ident)["error"], "adapter_unavailable")

    async def test_real_worker_crash_queued_resumes_running_never_replays(self):
        code = """
import asyncio, os, sys
from miao.media import MediaStore, MediaQueue, Adapter
async def crash(data, progress):
    progress(35)
    os._exit(47)
store = MediaStore(sys.argv[1])
queue = MediaQueue(store, parallel=1, adapters={'interrupt.v1': Adapter('audio/wav', 0, crash)})
queue.submit(sys.argv[2], 'interrupt.v1')
MediaQueue(store).submit(sys.argv[2])
asyncio.run(queue.drain())
"""
        child = await asyncio.to_thread(subprocess.run, [sys.executable, "-S", "-c", code, self.root, self.source],
                                        cwd=ROOT / "agentflow", timeout=10)
        self.assertEqual(child.returncode, 47)
        self.assertEqual([j["state"] for j in self.store.jobs()], ["running", "queued"])
        queue = MediaQueue(self.store)
        await queue.drain()
        await queue.drain()
        first, second = self.store.jobs()
        self.assertEqual((first["state"], first["progress"], first["output"]), ("unknown", 35, None))
        self.assertEqual(second["state"], "completed")

    def test_cli_demo_export_and_no_overwrite(self):
        cmd = [sys.executable, "-S", ROOT / "scripts/media_b4.py", "--root", self.root / "demo"]
        result = json.loads(subprocess.check_output([*cmd, "demo"], timeout=10))
        self.assertTrue(result["passed"] and result["deduplicated"])
        path = self.root / "wave.png"
        export = [*cmd, "export", result["output"]["id"], path]
        subprocess.check_output(export, timeout=10)
        self.assertEqual(sha256(path.read_bytes()).hexdigest(), result["output"]["sha256"])
        self.assertNotEqual(subprocess.run(export, capture_output=True, timeout=10).returncode, 0)
