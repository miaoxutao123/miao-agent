"""Fixed, local media integrations. Requests cannot choose commands, paths or service addresses."""
import asyncio
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from .media import PNG

HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _environment():
    return {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "ProgramFiles", "PROCESSOR_ARCHITECTURE")
            if k in os.environ}


async def gpu_status():
    empty = {"available": False, "name": "", "total_mib": 0, "used_mib": 0, "free_mib": 0}
    exe = (str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/nvidia-smi.exe")
           if os.name == "nt" else shutil.which("nvidia-smi"))
    if not exe:
        return empty
    try:
        result = await asyncio.to_thread(subprocess.run, [exe, "--id=0",
            "--query-gpu=name,memory.total,memory.used,memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=3, check=True, env=_environment(), creationflags=HIDDEN)
        name, total, used, free = result.stdout.strip().split(",")
        total, used, free = int(total), int(used), int(free)
        if not (0 <= free <= total and 0 <= used <= total and total > 0):
            return empty
        return {"available": True, "name": name, "total_mib": total, "used_mib": used, "free_mib": free}
    except (ValueError, OSError, subprocess.SubprocessError):
        return empty


def blender_path():
    if os.name == "nt":
        parent = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Blender Foundation"
        return next(iter(sorted(parent.glob("Blender */blender.exe"), reverse=True)), None)
    return shutil.which("blender")


async def blender_scene(executable, seed, progress):
    script = Path(__file__).resolve().with_name("media_blender.py")
    with tempfile.TemporaryDirectory(prefix="miao-scene-") as work:
        env = _environment() | {k: work for k in ("HOME", "USERPROFILE", "TEMP", "TMP", "APPDATA",
                                                  "LOCALAPPDATA", "BLENDER_USER_CONFIG")}
        progress(8)
        proc = await asyncio.create_subprocess_exec(str(executable), "--background", "--factory-startup",
            "--disable-autoexec", "--offline-mode", "--threads", "4", "--python-exit-code", "1",
            "--python", str(script), "--", str(seed), cwd=work, env=env, creationflags=HIDDEN,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            progress(22)
            if await asyncio.wait_for(proc.wait(), timeout=150):
                raise ValueError("Blender process failed")
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        progress(95)
        root = Path(work)
        return (root / "preview.png").read_bytes(), (root / "orrery.blend").read_bytes()


async def render_scene(spec, progress=lambda value: None):
    from .media_render import landscape
    return await landscape(spec, progress)


def comfy_config(root):
    try:
        config = json.loads((root / "comfyui.json").read_bytes())
        if (isinstance(config, dict) and set(config) == {"checkpoint", "vram_mib"}
                and isinstance(config["checkpoint"], str)
                and re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._ -]{0,127}\.safetensors", config["checkpoint"])
                and type(config["vram_mib"]) is int and 1024 <= config["vram_mib"] <= 131072):
            return config
    except (OSError, ValueError):
        pass


def _workflow(config, recipe):
    def node(name, **inputs):
        return {"class_type": name, "inputs": inputs}
    return {
        "1": node("CheckpointLoaderSimple", ckpt_name=config["checkpoint"]),
        "2": node("CLIPTextEncode", text=recipe["prompt"], clip=["1", 1]),
        "3": node("CLIPTextEncode", text="", clip=["1", 1]),
        "4": node("EmptyLatentImage", width=512, height=512, batch_size=1),
        "5": node("KSampler", seed=recipe["seed"], steps=20, cfg=7.0, sampler_name="euler",
                  scheduler="normal", denoise=1.0, model=["1", 0], positive=["2", 0],
                  negative=["3", 0], latent_image=["4", 0]),
        "6": node("VAEDecode", samples=["5", 0], vae=["1", 2]),
        "7": node("PreviewImage", images=["6", 0])}


async def comfy_image(config, recipe, progress):
    import httpx
    async with asyncio.timeout(240), httpx.AsyncClient(base_url="http://127.0.0.1:8188",
            trust_env=False, follow_redirects=False, timeout=15) as client:
        progress(5)
        request = await client.post("/prompt", json={"prompt": _workflow(config, recipe)})
        ident = request.raise_for_status().json()["prompt_id"]
        if not re.fullmatch("[a-zA-Z0-9_-]{1,80}", ident):
            raise ValueError("invalid workflow id")
        progress(15)
        while True:
            response = await client.get("/history/" + ident)
            info = response.raise_for_status().json().get(ident)
            if info:
                break
            await asyncio.sleep(1)
        progress(90)
        image = info["outputs"]["7"]["images"][0]
        if (image.get("type") != "temp" or image.get("subfolder") or
                not re.fullmatch(r"[\w-]{1,180}\.png", image["filename"])):
            raise ValueError("unexpected temporary image")
        async with client.stream("GET", "/view", params={"filename": image["filename"], "type": "temp"}) as reply:
            reply.raise_for_status()
            data = bytearray()
            async for block in reply.aiter_bytes():
                data.extend(block)
                if len(data) > 8 * 1024 * 1024:
                    raise ValueError("oversize generated image")
        if not data.startswith(PNG):
            raise ValueError("unexpected image")
        return bytes(data)
