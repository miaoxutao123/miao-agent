"""Run an isolated procedural render, optionally a separate factory-startup Blender process."""
import argparse
import asyncio
import base64
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agentflow"))
from miao.media_service import MediaService


async def demo(root, args):
    service = MediaService(root)
    try:
        state = await service.handle({})
        result = {"gpu": state["gpu"], "files": [], "jobs": []}
        for adapter in ["pattern.v1"] + (["blender.v1"] if args.blender else []):
            receipt = await service.handle({"action": "submit", "adapter": adapter, "seed": args.seed})
            await service.worker
            state = await service.handle({})
            job = next(j for j in state["jobs"] if j["id"] == receipt["submitted_id"])
            if job["state"] != "completed" or not job["output"] or (args.blender and adapter == "blender.v1"
                                                                   and not job["native"]):
                raise RuntimeError(f"failed adapter {adapter}: {job['error']}")
            result["jobs"].append(job)
            for key in ("output", "native"):
                if not job[key]:
                    continue
                item = next(i for i in state["assets"] if i["id"] == job[key])
                blob = await service.handle({"action": "download", "id": job[key]})
                name = ("landscape" if adapter == "pattern.v1" else "orrery") + (
                    ".png" if key == "output" else ".blend")
                data = base64.b64decode(blob["data_url"].split(",", 1)[1], validate=True)
                if args.output:
                    with (args.output / name).open("xb") as f:
                        f.write(data)
                result["files"].append({"name": name, "bytes": len(data), "sha256": item["sha256"]})
        return result
    finally:
        await service.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--blender", action="store_true")
    cli.add_argument("--seed", type=int, default=42)
    cli.add_argument("--output", type=Path, help="new export directory")
    args = cli.parse_args()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="miao-b5-media-") as folder:
        report = asyncio.run(demo(Path(folder), args))
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        (args.output / "report.json").write_text(text, encoding="utf-8")
    print(text)
