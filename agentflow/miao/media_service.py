"""Owner HTTP facade. Never start a worker or probe hardware during normal chat startup."""
import asyncio
import base64
import binascii
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import wave

from .clients import GatewayFailure
from .media import Adapter, BLEND, MediaDispatchError, MediaQueue, MediaStore, RECIPE, describe, jpeg_preview, waveform
from .media_adapters import blender_path, blender_scene, comfy_config, comfy_image, gpu_status, render_scene

MAX_IMPORT = 8 * 1024 * 1024
PREVIEW = {"image/png", "image/jpeg", "image/gif", "audio/wav", "video/mp4"}
PIE_IMAGE = "pie-image.v1"
LABELS = {PIE_IMAGE: "云端图片 · pie-xian", "waveform.v1": "音频波形", "pattern.v1": "程序绘图 · 远山", "blender.v1": "Blender · 行星仪",
          "comfyui.v1": "本机 ComfyUI · 扩散模型", "qwen-art.v1": "Qwen4 · 参数风景画"}
MARGIN = 512
GPU_DISPLAY_SECONDS = 8


class MediaService:
    def __init__(self, root, *, scene_model=None, gateway=None):
        self.root = Path(root)
        self.model = scene_model
        self.gateway = gateway
        self.image_models = []
        self._jpeg_sizes = {}
        self.store = self.worker = None
        self.accepted = set()
        self.lock = asyncio.Lock()
        self._gpu_lock = asyncio.Lock()
        self._gpu = {"available": False}
        self._gpu_until = 0
        self.closed = False

    async def _open(self):
        if self.store:
            return
        self.blender = blender_path()
        self.comfy = comfy_config(self.root)
        cost = self.comfy["vram_mib"] if self.comfy else 6144
        adapters = {"waveform.v1": Adapter("audio/wav", 0, waveform),
                    "pattern.v1": Adapter(RECIPE, 0, self._pattern),
                    "qwen-art.v1": Adapter(RECIPE, 0, self._model),
                    "blender.v1": Adapter(RECIPE, 0, self._blender),
                    "comfyui.v1": Adapter(RECIPE, cost, self._comfy)}
        if self.gateway is not None:
            self.image_models = await self.gateway.image_models()
            if self.image_models:
                adapters[PIE_IMAGE] = Adapter(RECIPE, 0, self._cloud_image)
        self.store = MediaStore(self.root)
        self.store.db.execute("CREATE TABLE IF NOT EXISTS image_policy(id INTEGER PRIMARY KEY CHECK(id=1),cap INTEGER)")
        self.queue = MediaQueue(self.store, parallel=2, vram_mib=cost, adapters=adapters, admit=self._admit)
        try:
            # Reconcile interrupted operations without dispatching any old queue entries.
            await self.queue.drain(set())
            with self.store.db as db:
                db.execute("UPDATE jobs SET state='cancelled',error='not_dispatched' "
                           "WHERE adapter=? AND state='queued'", (PIE_IMAGE,))
        except BaseException:
            self.store.close()
            self.store = None
            raise

    async def _admit(self, cost):
        gpu = await gpu_status()
        return gpu["available"] and gpu["free_mib"] >= cost + MARGIN

    async def _display_gpu(self):
        # Only presentation uses this sample. Never grant a job based on cached VRAM.
        loop = asyncio.get_running_loop()
        async with self._gpu_lock:
            if loop.time() >= self._gpu_until:
                self._gpu = await gpu_status()
                self._gpu_until = loop.time() + GPU_DISPLAY_SECONDS
            return self._gpu

    async def embedding_asset(self, ident):
        """Read one existing content-addressed asset. Do not probe the GPU or run a job."""
        def read():
            if not (self.root / "media.sqlite").is_file():
                raise ValueError("missing media store")
            with closing(MediaStore(self.root)) as store:
                item = store.asset(ident)
                if (item["mime"] not in {"image/png", "image/jpeg", "video/mp4", "audio/wav"}
                        or item["size"] > MAX_IMPORT or ident != "media_" + item["sha256"]):
                    raise ValueError("unsupported embedding asset")
                return item["mime"], store.data(ident)

        async with self.lock:
            if self.closed:
                raise ValueError("media service stopped")
            return await asyncio.to_thread(read)

    async def _pattern(self, data, progress):
        return await render_scene(json.loads(data), progress)

    async def _model(self, data, progress):
        recipe = json.loads(data)
        progress(5)
        spec = await asyncio.wait_for(self.model(recipe["prompt"], recipe["seed"]), timeout=180)
        return await render_scene(spec, lambda n: progress(40 + n // 2))

    async def _cloud_image(self, data, progress):
        recipe = json.loads(data)
        progress(5)
        try:
            reply = await self.gateway.generate_image(recipe["request_id"], recipe["model"], recipe["prompt"],
                                                      allow_cloud=True)
            progress(90)
            image = base64.b64decode(reply["b64_json"], validate=True)
            if (len(image) > MAX_IMPORT or reply["mime"] not in ("image/png", "image/jpeg")
                    or describe(image)[0] != reply["mime"] or sha256(image).hexdigest() != reply["sha256"]):
                raise ValueError("bad image receipt")
        except GatewayFailure as exc:
            raise MediaDispatchError(rejected=exc.info["reason"] in ("http_rejected","not_connected")) from exc
        except (KeyError, TypeError, ValueError) as exc:
            raise MediaDispatchError(rejected=False) from exc
        return image

    async def _blender(self, data, progress):
        return await blender_scene(self.blender, json.loads(data)["seed"], progress)

    async def _comfy(self, data, progress):
        return await comfy_image(self.comfy, json.loads(data), progress)

    def _adapters(self, gpu):
        items = []
        for key, spec in self.queue.adapters.items():
            reason = ""
            if key == "blender.v1" and not self.blender:
                reason = "未找到独立 Blender"
            elif key == "qwen-art.v1" and self.model is None:
                reason = "当前服务未接入本机 Qwen4"
            elif key == "comfyui.v1":
                if not self.comfy:
                    reason = "未配置本机 ComfyUI"
                elif not gpu["available"] or gpu["free_mib"] < spec.vram_mib + MARGIN:
                    reason = "无法读取 GPU 或可用显存不足"
            items.append({"id": key, "label": LABELS[key], "available": not reason, "reason": reason,
                          "input_mime": spec.mime if spec.mime != RECIPE else None, "vram_mib": spec.vram_mib})
            if key == PIE_IMAGE:
                items[-1].update(models=self.image_models, cloud=True)
        return items

    def _snapshot(self, gpu, adapters):
        assets = []
        recipes = self.store.recipes()
        previews = {}
        for item in reversed(self.store.assets()):
            if item["mime"] == RECIPE:
                continue
            if item["mime"] == "image/jpeg" and "width" not in item["preview"]:
                # Old catalogs stored only a JPEG type hint. Read the header once per asset.
                ident = item["id"]
                if ident not in self._jpeg_sizes:
                    self._jpeg_sizes[ident] = jpeg_preview(self.store.data(ident))
                item["preview"] = self._jpeg_sizes[ident]
            previews[item["id"]] = item["preview"]
            sources = item["sources"]
            title = LABELS.get(sources[-1]["adapter"], "生成") if sources else "导入"
            item["label"] = title + " · " + item["sha256"][:8]
            assets.append(item)
        native = dict(self.store.db.execute("SELECT job,asset FROM native_files"))
        jobs = self.store.jobs()[::-1]
        for j in jobs:
            params = recipes.get(j["input"], {})
            j.update(prompt=params.get("prompt",""), seed=params.get("seed"), native=native.get(j["id"]))
            if params:
                j["input"] = None
            if j["adapter"] == PIE_IMAGE:
                j.update(model=params["model"], request_id=j["id"])
                meta = previews.get(j["output"], {})
                if "width" in meta:
                    j.update(width=meta["width"], height=meta["height"])
                    if (meta["width"], meta["height"]) != (1024, 1024):
                        j["warning"] = "size_mismatch"
        return {"gpu": gpu, "assets": assets, "jobs": jobs, "adapters": adapters,
                "image_budget":self._budget()}

    def _budget(self):
        # Count every newly accepted cloud job, even when its billing outcome is unknown.
        db=self.store.db
        cap=db.execute("SELECT cap FROM image_policy WHERE id=1").fetchone()
        used=db.execute("SELECT count(*) FROM jobs WHERE adapter=? AND created>unixepoch()-86400",
                        (PIE_IMAGE,)).fetchone()[0]
        return {"limit":cap[0] if cap else None,"used":used,"window_hours":24}

    async def remaining_images(self):
        async with self.lock:
            if self.closed:
                raise ValueError("media service stopped")
            await self._open()
            budget=self._budget()
            if budget["limit"] is not None:
                return max(0,budget["limit"]-budget["used"])
            return None

    def _submit(self, data, adapters):
        adapter = data["adapter"]
        if not any(a["id"] == adapter and a["available"] for a in adapters):
            raise ValueError("unavailable adapter")
        prompt, seed = data.get("prompt", ""), data.get("seed", 0)
        if type(seed) is not int or not 0 <= seed < 2**31 or not isinstance(prompt, str):
            raise ValueError("invalid media parameters")
        if adapter in ("qwen-art.v1", "comfyui.v1", PIE_IMAGE):
            from .variables import detect
            if not prompt.strip() or len(prompt) > 512 or detect(prompt) or "{{secret:" in prompt:
                raise ValueError("invalid media prompt")
        elif prompt:
            raise ValueError("unexpected media prompt")
        if adapter == PIE_IMAGE:
            ident, model = data.get("request_id"), data.get("model")
            if (model not in self.image_models or data.get("allow_cloud") is not True or seed != 0
                    or not isinstance(ident, str) or not re.fullmatch("[a-f0-9]{32}", ident)
                    or data.get("input") or data.keys() - {"action","adapter","request_id","prompt",
                                                          "model","allow_cloud","input","seed"}):
                raise ValueError("explicit image permission, model and request id required")
            recipe = dict(request_id=ident, model=model, prompt=prompt)
            previous = self.store.db.execute("SELECT adapter,input FROM jobs WHERE id=?", (ident,)).fetchone()
            if previous:
                if previous["adapter"] != adapter or json.loads(self.store.data(previous["input"])) != recipe:
                    raise ValueError("media request conflict")
                return ident
            budget=self._budget()
            if budget["limit"] is not None and budget["used"]>=budget["limit"]:
                raise ValueError("project image limit reached")
            self.queue.submit(None, adapter, recipe=recipe, request_id=ident)
        elif adapter == "waveform.v1":
            if not isinstance(data.get("input"), str):
                raise ValueError("missing waveform input")
            ident = self.queue.submit(data["input"], adapter)
        else:
            if data.get("input"):
                raise ValueError("unexpected asset input")
            ident = self.queue.submit(None, adapter, recipe={"seed": seed, "prompt": prompt})
        self.accepted.add(ident)
        if self.worker is None or self.worker.done():
            self.worker = asyncio.create_task(self._run())
        return ident

    async def _run(self):
        # Submissions may arrive while the worker awaits its GPU probe.
        while self.accepted:
            await self.queue.drain(self.accepted)
            queued = {row[0] for row in self.store.db.execute("SELECT id FROM jobs WHERE state='queued'")}
            self.accepted.intersection_update(queued)

    async def _review_image(self, data):
        if data.keys() != {"action","id"} or not isinstance(data["id"], str) or self.gateway is None:
            raise ValueError("select an image job")
        async with self.lock:
            if self.closed:
                raise ValueError("media service stopped")
            await self._open()
            job = self.store.job(data["id"])
            if job["adapter"] != PIE_IMAGE or job["state"] != "completed":
                raise ValueError("completed cloud image required")
            prompt = json.loads(self.store.data(job["input"]))["prompt"]
            mime = self.store.asset(job["output"])["mime"]
            raw = self.store.data(job["output"])
        # Do not hold the media lock during model inference.
        from .media_review import review_image
        return await review_image(self.gateway, prompt, mime, raw)

    async def handle(self, data):
        if data.get("action") in ("refine_image","compare_images","prepare_variants"):
            from .media_review import assist
            return await assist(self,data)
        if data.get("action") == "review_image":
            return await self._review_image(data)
        action = data.get("action", "list")
        # A slow hardware probe must not block preview, download or cancellation.
        if action == "submit" and data.get("adapter") == "comfyui.v1":
            gpu = await gpu_status()
        elif action in ("list", "submit", "import", "image_limit"):
            gpu = await self._display_gpu()
        else:
            gpu = self._gpu
        async with self.lock:
            if self.closed:
                raise ValueError("media service stopped")
            await self._open()
            if action in ("preview", "download", "cancel") and not isinstance(data.get("id"), str):
                raise ValueError("missing media id")
            if action in ("preview", "download"):
                item = self.store.asset(data["id"])
                mime = item["mime"]
                if mime not in PREVIEW and not (action == "download" and mime == BLEND):
                    raise ValueError("unsupported media action")
                encoded = base64.b64encode(self.store.data(item["id"])).decode("ascii")
                return {"id": item["id"], "mime": mime, "data_url": f"data:{mime};base64,{encoded}"}
            if action == "image_limit":
                cap=data.get("limit")
                if data.keys()!={"action","limit"} or cap is not None and (type(cap) is not int or not 0<=cap<=10000):
                    raise ValueError("invalid project image limit")
                with self.store.db as db:
                    db.execute("INSERT OR REPLACE INTO image_policy VALUES(1,?)",(cap,))
            elif action == "cancel":
                self.store.cancel(data["id"])
            elif action == "import":
                raw = data["data_base64"]
                if not isinstance(raw, str) or len(raw) > (MAX_IMPORT + 2) // 3 * 4:
                    raise ValueError("oversize media")
                try:
                    contents = base64.b64decode(raw, validate=True)
                    if len(contents) > MAX_IMPORT or describe(contents)[0] not in PREVIEW:
                        raise ValueError("unsupported import")
                    self.store.add(contents)
                except (binascii.Error, wave.Error, EOFError) as exc:
                    raise ValueError("invalid media") from exc
            elif action not in ("list", "submit"):
                raise ValueError("unsupported media action")
            adapters = self._adapters(gpu)
            if action == "submit":
                ident = self._submit(data, adapters)
                return self._snapshot(gpu, adapters) | {"submitted_id": ident}
            return self._snapshot(gpu, adapters)

    async def close(self):
        async with self.lock:
            self.closed = True
            if self.worker:
                self.worker.cancel()
                await asyncio.gather(self.worker, return_exceptions=True)
            if self.store:
                self.store.close()
