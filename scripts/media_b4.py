"""Manage a trusted local media catalog or run a disposable offline demonstration."""
import argparse
import asyncio
from contextlib import closing, ExitStack
import io
import json
from pathlib import Path
import random
import struct
import sys
import tempfile
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agentflow"))
from miao.media import MAX_BYTES, MediaQueue, MediaStore


def sample():
    """One second of deterministic, non-musical test pulses."""
    rng = random.Random(42)
    out = io.BytesIO()
    with wave.open(out, "wb") as target:
        target.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        values = [rng.randint(-30, 30) * min(i % 2000, 2000 - i % 2000) for i in range(8000)]
        target.writeframes(struct.pack("<8000h", *values))
    return out.getvalue()


async def demo(store, queue):
    raw = sample()
    source = store.add(raw)
    repeat = store.add(raw)
    ident = queue.submit(source)
    cancelled = queue.submit(source)
    store.cancel(cancelled)
    await queue.drain()
    job = store.job(ident)
    if (job["state"] != "completed" or job["progress"] != 100 or store.job(cancelled)["state"] != "cancelled"
            or source != repeat or store.asset(job["output"])["mime"] != "image/png"):
        raise RuntimeError("media demonstration failed")
    return {"passed": True, "deduplicated": source == repeat, "jobs": [job, store.job(cancelled)],
            "input": store.asset(source), "output": store.asset(job["output"])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, help="dedicated local catalog directory")
    parser.add_argument("--parallel", type=int, default=2)
    parser.add_argument("--vram-mib", type=int, default=0)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("demo", "list", "run"):
        sub.add_parser(name)
    sub.add_parser("add").add_argument("path", type=Path)
    for name in ("submit", "status", "cancel", "export"):
        item = sub.add_parser(name)
        item.add_argument("id")
        if name == "export":
            item.add_argument("path", type=Path)
    args = parser.parse_args()
    if args.root is None and args.command != "demo":
        parser.error("specify --root before the command")
    with ExitStack() as stack:
        root = args.root or stack.enter_context(tempfile.TemporaryDirectory(prefix="miao-media-"))
        store = stack.enter_context(closing(MediaStore(root)))
        queue = MediaQueue(store, parallel=args.parallel, vram_mib=args.vram_mib)
        if args.command == "demo":
            if store.jobs() or store.assets():
                parser.error("demo requires a new empty catalog")
            result = asyncio.run(demo(store, queue))
        elif args.command == "add":
            with args.path.open("rb") as f:
                result = store.asset(store.add(f.read(MAX_BYTES + 1)))
        elif args.command == "submit":
            result = store.job(queue.submit(args.id))
        elif args.command == "status":
            result = store.job(args.id)
        elif args.command == "cancel":
            result = {"cancelled": store.cancel(args.id), "job": store.job(args.id)}
        elif args.command == "export":
            data = store.data(args.id)
            with args.path.open("xb") as f:
                f.write(data)
            result = store.asset(args.id)
        else:
            if args.command == "run":
                asyncio.run(queue.drain())
            result = {"assets": store.assets(), "jobs": store.jobs()}
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
