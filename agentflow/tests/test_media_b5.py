"""Offline workbench tests. All GPU, external inference and Blender calls are mocked."""
import asyncio
import base64
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
import wave

import httpx

from miao.media import BLEND, PNG
from miao.media_adapters import comfy_config, comfy_image, gpu_status, render_scene
from miao.media_service import MediaService

GPU = {"available": True, "name": "Synthetic", "total_mib": 12288, "free_mib": 8192, "used_mib": 4096}
CONFIG = {"checkpoint": "demo.safetensors", "vram_mib": 6144}


class Workbench(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "catalog"
        self.gpu = self.enterContext(patch("miao.media_service.gpu_status", return_value=GPU))
        self.enterContext(patch("miao.media_service.blender_path", return_value="mock"))
        self.model = AsyncMock(return_value={"palette": "ocean", "seed": 10})
        self.service = MediaService(self.root, scene_model=self.model)
        self.addAsyncCleanup(self.service.close)

    async def submit(self, adapter, **params):
        state = await self.service.handle(dict(action="submit", adapter=adapter, **params))
        await self.service.worker
        snapshot = await self.service.handle({})
        return next(j for j in snapshot["jobs"] if j["id"] == state["submitted_id"])

    async def test_lazy_seeded_and_local_scene(self):
        self.assertFalse(self.root.exists())
        self.gpu.assert_not_awaited()
        first = await self.submit("pattern.v1", seed=4)
        again = await self.submit("pattern.v1", seed=4)
        self.assertEqual(first["output"], again["output"])
        self.assertEqual(first["progress"], 100)
        self.model.assert_not_awaited()
        model = await self.submit("qwen-art.v1", prompt="蓝色夜空", seed=10)
        self.model.assert_awaited_once_with("蓝色夜空", 10)
        self.assertEqual(model["state"], "completed")
        self.assertNotEqual(model["output"], first["output"])
        state = await self.service.handle({})
        self.assertEqual(len(state["assets"]), 2)
        self.assertEqual(state["assets"][0]["preview"], {"width": 800, "height": 500})
        image = await self.service.handle({"action":"preview", "id":first["output"]})
        self.assertTrue(image["data_url"].startswith("data:image/png;base64,"))
        duplicate = await self.service.handle({"action":"import", "data_base64":image["data_url"].split(",")[1]})
        self.assertEqual(len(duplicate["assets"]), 2)

    async def test_wav_import_preview_and_generation(self):
        out = io.BytesIO()
        with wave.open(out, "wb") as f:
            f.setparams((1, 2, 8000, 0, "NONE", "raw"))
            f.writeframes(b"\0\0" * 800)
        payload = base64.b64encode(out.getvalue()).decode()
        current = await self.service.handle({"action":"import", "data_base64":payload})
        ident = current["assets"][0]["id"]
        item = await self.service.handle({"action":"preview", "id":ident})
        self.assertEqual(item["data_url"], "data:audio/wav;base64," + payload)
        job = await self.submit("waveform.v1", input=ident)
        self.assertEqual(job["state"], "completed")
        self.assertEqual(job["input"], ident)

    async def test_native_preview_and_export(self):
        png = await render_scene({"seed": 22})
        with patch("miao.media_service.blender_scene", return_value=(png, b"BLENDER-fake")):
            job = await self.submit("blender.v1", seed=123)
        self.assertEqual(job["state"], "completed")
        native = await self.service.handle({"action":"download", "id":job["native"]})
        self.assertEqual(native["mime"], BLEND)
        with self.assertRaises(ValueError):
            await self.service.handle({"action":"preview", "id":job["native"]})
        for ident in (job["output"], job["native"]):
            self.assertEqual(self.service.store.asset(ident)["sources"][0]["id"], job["id"])

    async def test_invalid_media_seeds_and_credentials(self):
        for data in ({"action":"import", "data_base64":"!"},
                     {"action":"import", "data_base64":base64.b64encode(b"<svg/>").decode()},
                     {"action":"submit", "adapter":"pattern.v1", "seed":True},
                     {"action":"submit", "adapter":"blender.v1", "seed":-1},
                     {"action":"submit", "adapter":"qwen-art.v1", "prompt":"password=synthetic-value"},
                     {"action":"submit", "adapter":"comfyui.v1", "prompt":"unconfigured"}):
            with self.assertRaises(ValueError):
                await self.service.handle(data)
        self.model.assert_not_awaited()
        self.assertEqual((await self.service.handle({}))["jobs"], [])

    async def test_gpu_preflight_and_dispatch_recheck(self):
        self.root.mkdir()
        (self.root / "comfyui.json").write_text(json.dumps(CONFIG))
        small = GPU | {"free_mib": 6655}
        with patch("miao.media_service.comfy_image") as render:
            self.gpu.side_effect = [small, GPU, small, GPU]
            with self.assertRaises(ValueError):
                await self.service.handle({"action":"submit", "adapter":"comfyui.v1", "prompt":"sun"})
            job = await self.submit("comfyui.v1", prompt="sun")
            self.assertEqual((job["state"], job["error"]), ("failed", "insufficient_vram"))
            render.assert_not_called()

    async def test_no_replay_and_cancel_while_running(self):
        await self.service.handle({})
        old = self.service.queue.submit(None, "pattern.v1", recipe={"seed": 0})
        await self.service.close()
        self.service = MediaService(self.root, scene_model=self.model)
        self.addAsyncCleanup(self.service.close)
        started = asyncio.Event()

        async def delayed(prompt, seed):
            started.set()
            await asyncio.sleep(10)
        self.model.side_effect = delayed
        snapshot = await self.service.handle({"action":"submit", "adapter":"qwen-art.v1", "prompt":"ocean"})
        ident = snapshot["submitted_id"]
        await asyncio.wait_for(started.wait(), 2)
        await self.service.handle({"action":"cancel", "id":ident})
        await asyncio.wait_for(self.service.worker, 2)
        self.assertEqual(self.service.store.job(ident)["state"], "cancelled")
        self.assertEqual(self.service.store.job(old)["state"], "queued")

    async def test_gpu_csv_and_missing_device(self):
        with patch("miao.media_adapters.shutil.which", return_value="/mock"), patch("subprocess.run") as run:
            run.return_value.stdout = "Synthetic, 12288, 4096, 8192\n"
            self.assertEqual(await gpu_status(), GPU)
            run.return_value.stdout = "gpu, unknown, unknown, unknown"
            self.assertFalse((await gpu_status())["available"])
            run.side_effect = FileNotFoundError
            self.assertFalse((await gpu_status())["available"])

    async def test_local_comfy_workflow_no_arbitrary_endpoint(self):
        self.root.mkdir()
        for config in (CONFIG | {"url": "https://invalid.invalid"}, CONFIG | {"checkpoint": "../x.safetensors"}):
            (self.root / "comfyui.json").write_text(json.dumps(config))
            self.assertIsNone(comfy_config(self.root))
        original = httpx.AsyncClient
        seen = []

        def handle(req):
            self.assertEqual((req.url.host, req.url.port), ("127.0.0.1", 8188))
            seen.append(req.url.path)
            if req.url.path == "/prompt":
                workflow = json.loads(req.content)["prompt"]
                self.assertEqual(workflow["7"]["class_type"], "PreviewImage")
                self.assertEqual(workflow["5"]["inputs"]["seed"], 9)
                return httpx.Response(200, json={"prompt_id":"one"})
            if req.url.path == "/history/one":
                image = {"type":"temp", "subfolder":"", "filename":"preview_001.png"}
                return httpx.Response(200, json={"one":{"outputs":{"7":{"images":[image]}}}})
            return httpx.Response(200, content=PNG + b"test")

        def transport(**options):
            self.assertFalse(options["trust_env"] or options["follow_redirects"])
            return original(transport=httpx.MockTransport(handle), **options)
        with patch("httpx.AsyncClient", transport):
            result = await comfy_image(CONFIG, {"seed":9,"prompt":"sky"}, lambda n: None)
        self.assertEqual(result, PNG + b"test")
        self.assertEqual(seen, ["/prompt","/history/one","/view"])
