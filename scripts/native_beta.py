"""Build and compare the reviewed Windows x64 native RGB batch processors."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
from random import Random
import shutil
from statistics import median
from struct import pack, unpack_from
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "ports/native"
CACHE = ROOT / ".runtime"
BLOOD = CACHE / "blood20/bin/blood.exe"
BLOOD_PIN = "f009f586d0c457d8cb13039a31ac25a3c4f589fbf1a258297eeae4cd4766e3a9"
SOURCE_PIN = "c30df2d2da6763bfe7341a9f5ea89815970f0f962caa695a4c7b4bfcba728901"
IMAGE = "src/image/testdata/video-001.png"
IMAGE_PIN = "e3ad8f29d2adf538bc077fcdb6528d76c36e70b238ee32b5982273eeb65ddc36"
W, H = 128, 96
STRIDE = 8 + W * H * 3
GO_FLAGS = ["build", "-trimpath", "-buildvcs=false"]
RUST_FLAGS = ["--edition=2021", "-C", "opt-level=2", "-C", "link-arg=-Wl,--no-insert-timestamp"]
BLOOD_FLAGS = ["build", "tiles.main", "--release", "--emit", "ir", "-o", "ir"]
CC_FLAGS = ["-O2", "-Wno-override-module", "-c"]
LINK_FLAGS = ["-lsynchronization", "-Wl,--no-insert-timestamp"]


def digest(data):
    return sha256(data).hexdigest()


def fingerprint(files):
    return digest(b"".join(k.encode() + b"\0" + v + b"\0" for k, v in sorted(files.items())))


def stage(work):
    files = {p.relative_to(SRC).as_posix(): p.read_bytes().replace(b"\r\n", b"\n")
             for p in SRC.glob("*/*") if p.suffix in {".rs", ".blood", ".go"}}
    if fingerprint(files) != SOURCE_PIN:
        raise SystemExit("Review the changed port sources before updating SOURCE_PIN.")
    for name, data in files.items():
        path = work / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(data)
    return {k: digest(v) for k, v in files.items()}


def tool(name):
    path = shutil.which(name)
    if not path:
        raise SystemExit(f"Missing {name}. See docs/NATIVE_BETA.md.")
    return Path(path).resolve()


def command(cwd, env, *args):
    run = subprocess.run(args, cwd=cwd, env=env, capture_output=True, timeout=180)
    if run.returncode:
        raise RuntimeError(f"{Path(args[0]).name} exited {run.returncode}\n" +
                           (run.stdout + run.stderr).decode("utf8", "replace")[:2500])
    return run.stdout.decode("utf8", "replace").strip()


def build(work, env, clang):
    if digest(BLOOD.read_bytes()) != BLOOD_PIN:
        raise SystemExit("Expected the pinned Windows x64 Blood 0.0.23 compiler.")
    go = tool("go")
    rustc = Path(command(work, env, tool("rustc"), "--print", "sysroot")) / "bin/rustc.exe"
    if 'target_env="gnu"' not in command(work, env, rustc, "--print", "cfg"):
        raise SystemExit("Use the Windows x64 GNU Rust toolchain with MinGW-w64.")
    cc_env = env | {"BLOOD_CC": str(clang), "PATH": str(clang.parent) + os.pathsep + env["PATH"]}
    cc_version = command(work, cc_env, clang, "--version").splitlines()
    if "Target: x86_64-w64-windows-gnu" not in cc_version:
        raise SystemExit("Use LLVM-MinGW x64 clang.")
    versions = {"go": command(work, env, go, "version"),
                "rustc": command(work, env, rustc, "--version"),
                "blood": command(work, cc_env, BLOOD, "--version"), "clang": cc_version[:2]}
    compilers = {p.name: digest(p.read_bytes()) for p in (go, rustc, BLOOD, clang)}
    command(work / "go", env, go, *GO_FLAGS, "-o", work / "go.exe", "main.go", "render.go")
    command(work / "fixture", env, go, *GO_FLAGS, "-o", work / "decode.exe", "main.go")
    ir = {}
    mutants = {}
    for variant in ("clean", "mutant"):
        # Only alter disposable, isolated copies. There is no source translation.
        folder = work / variant
        folder.mkdir()
        for name, ext in (("rust", "rs"), ("blood", "blood")):
            base = shutil.copytree(work / name, folder / name)
            if variant == "mutant":
                source = base / f"render.{ext}"
                original = source.read_bytes()
                if original.count(b"day % 63 - 31") != 1:
                    raise RuntimeError("Mutation site moved")
                source.write_bytes(original.replace(b"day % 63 - 31", b"day % 63 - 30"))
                mutants[name] = digest(source.read_bytes())
        command(folder / "rust", env, rustc, *RUST_FLAGS, "main.rs", "-o", folder / "rust.exe")
        base = folder / "blood"
        command(base, cc_env, BLOOD, *BLOOD_FLAGS)
        shards = sorted((base / "ir").glob("*.ll"))
        ir[variant] = {"shards": len(shards),
                       "sha256": fingerprint({p.name: p.read_bytes() for p in shards})}

        def compile_one(path):
            command(base, cc_env, clang, *CC_FLAGS, path, "-o", path.with_suffix(".o"))

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(compile_one, shards))
        command(base, cc_env, clang, *(p.with_suffix(".o") for p in shards),
                *LINK_FLAGS, "-o", folder / "blood.exe")
    return {"versions": versions, "tools_sha256": compilers, "blood_ir": ir,
            "mutated_render_sha256": mutants, "flags": {"go": GO_FLAGS, "rustc": RUST_FLAGS,
            "blood": BLOOD_FLAGS, "clang": CC_FLAGS, "link": LINK_FLAGS}}


def frames(seed, count):
    """Reproducible RGB24 stream. Dates are valid civil dates, ROI edges can be reversed."""
    rng = Random(seed)
    chart = bytes((x * 255 // (W - 1), y * 255 // (H - 1), (x ^ y) * 2)[c]
                  for y in range(H) for x in range(W) for c in range(3))
    special = [date(1900, 3, 1), date(2000, 2, 29), date(2100, 3, 1),
               date(2400, 12, 31), date(2024, 1, 1), date(2024, 12, 31)]
    corners = [(0, 0, W, H), (W, H, 0, 0), (-24, -16, 150, 114),
               (W, 0, 190, H), (12, 16, 12, 50), (127, 95, W, H)]
    data = bytearray()
    for i in range(count):
        d = special[i] if i < len(special) else date(1600, 1, 1) + timedelta(days=rng.randrange(292194))
        if i < len(corners):
            box = corners[i]
        elif i % 5 == 0:
            box = [rng.randrange(-64, 192) for _ in range(4)]
        else:
            box = (rng.randrange(-32, 32), rng.randrange(-32, 32),
                   rng.randrange(96, 160), rng.randrange(64, 128))
        data.extend(pack(">H6B", d.year, d.month, d.day, *(x + 64 for x in box)))
        data.extend(chart if i % 4 == 0 else rng.randbytes(W * H * 3))
    return bytes(data)


def image_frames(work, build_env, env, headers):
    """Use all 23 x 8 possible origins under the same dates and ROIs as the synthetic batch."""
    goroot = Path(command(work, build_env, tool("go"), "env", "GOROOT"))
    png = (goroot / IMAGE).read_bytes()
    if digest(png) != IMAGE_PIN:
        raise ValueError(f"Unexpected Go standard library fixture: {IMAGE}")
    rgb, _ = run(work / "decode.exe", png, env)
    data = bytearray()
    for i, start in enumerate(range(0, len(headers), STRIDE)):
        data.extend(headers[start:start + 8])
        x, y = i % 23, (i // 23) % 8
        for row in range(y, y + H):
            pos = (row * 150 + x) * 3
            data.extend(rgb[pos:pos + W * 3])
    return bytes(data)


def check_layout(data, result):
    """Check the Go reference's civil date, geometry and payload length independently."""
    pos = pixels = 0
    for i in range(0, len(data), STRIDE):
        year, month, day, x, y, a, b = unpack_from(">H6B", data, i)
        ordinal = date(year, month, day).timetuple().tm_yday
        width = max(0, min(64 + W, max(x, a)) - max(64, min(x, a)))
        height = max(0, min(64 + H, max(y, b)) - max(64, min(y, b)))
        area = width * height
        if unpack_from(">HH", result, pos) != (ordinal, area):
            raise ValueError(f"Go metadata mismatch at frame {i // STRIDE}")
        pos += 4 + area * 3
        pixels += area
    if pos != len(result):
        raise ValueError(f"Expected {pos} output bytes, got {len(result)}")
    return pixels


def run(exe, data, env, exit_code=0):
    before = perf_counter_ns()
    proc = subprocess.run([exe], cwd=exe.parent, env=env, input=data,
                          capture_output=True, timeout=60)
    ns = perf_counter_ns() - before
    if proc.returncode != exit_code or proc.stderr:
        raise RuntimeError(f"{exe.name} returned {proc.returncode}, expected {exit_code}. " +
                           proc.stderr[:500].decode("utf8", "replace"))
    return proc.stdout, ns


def compare(name, expected, actual):
    if expected != actual:
        offset = next((i for i, (a, b) in enumerate(zip(expected, actual)) if a != b),
                      min(len(expected), len(actual)))
        raise ValueError(f"{name}: mismatch at byte {offset}, "
                         f"got {actual[offset:offset+8].hex()}, expected {expected[offset:offset+8].hex()}")


def executable(path):
    blob = path.read_bytes()
    offset = unpack_from("<I", blob, 60)[0]
    if blob[:2] != b"MZ" or blob[offset:offset + 6] != b"PE\0\0\x64\x86":
        raise ValueError(f"Expected an x64 PE executable: {path.name}")
    return {"sha256": digest(blob), "bytes": len(blob), "format": "PE x86-64"}


def workload(data, output):
    return {"frames": len(data) // STRIDE, "input_bytes": len(data),
            "input_sha256": digest(data), "output_bytes": len(output),
            "output_sha256": digest(output), "output_pixels": check_layout(data, output)}


def verify(work, env, clean):
    data = frames(206, 53)
    expected, _ = run(clean["go"], data, env)
    info = workload(data, expected)
    controls = {}
    for name, path in clean.items():
        actual, _ = run(path, data, env)
        compare(name, expected, actual)
        compare(name, b"", run(path, b"", env)[0])
        compare(name, b"", run(path, data[:-1], env, exit_code=2)[0])
        if name != "go":
            mutant = work / "mutant" / path.name
            wrong, _ = run(mutant, data, env)
            check_layout(data, wrong)
            changed = sum(a != b for a, b in zip(expected, wrong, strict=True))
            try:
                compare(name, expected, wrong)
            except ValueError as mismatch:
                controls[name] = {"executable": executable(mutant), "output_sha256": digest(wrong),
                                  "mismatched_bytes": changed, "rejected": True, "detail": str(mismatch)}
            else:
                raise ValueError(f"Undetected {name} mutation")
    return info | {"exact": list(clean), "empty_exit_0": list(clean),
                   "truncated_exit_2": list(clean), "mutants": controls}


def bench(clean, env, data, warmups=2, rounds=9):
    expected, _ = run(clean["go"], data, env)
    info = workload(data, expected)
    times = {name: [] for name in clean}
    order = list(clean)
    for i in range(-warmups, rounds):
        offset = i % len(order)
        for name in order[offset:] + order[:offset]:
            actual, ns = run(clean[name], data, env)
            compare(name, expected, actual)
            if i >= 0:
                times[name].append(ns)
    results = {}
    for name, taken in times.items():
        results[name] = {"samples_ns": taken, "median_ms": round(median(taken) / 1e6, 3),
                         "min_ms": round(min(taken) / 1e6, 3), "max_ms": round(max(taken) / 1e6, 3),
                         "output_mpix_per_s": round(info["output_pixels"] * 1000 / median(taken), 3),
                         "time_over_go": round(median(taken) / median(times["go"]), 4)}
    return info | {"boundary": "fresh process, stdin, processing, stdout and exit",
                   "warmups_per_engine": warmups, "rounds": rounds, "rotate_left": order,
                   "exact_all_runs": True, "results": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clang", type=Path, help="LLVM-MinGW x86_64 clang.exe")
    parser.add_argument("--output", type=Path, default=CACHE / "beta-native.json")
    args = parser.parse_args()
    clang = args.clang.resolve() if args.clang else tool("clang")
    CACHE.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=CACHE, prefix="native-") as folder:
        work = Path(folder)
        env = {k: v for k, v in os.environ.items() if k.upper() in
               {"SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE"}}
        env.update({k: folder for k in ("HOME", "USERPROFILE", "TEMP", "TMP", "APPDATA", "LOCALAPPDATA")})
        env["PATH"] = str(Path(os.environ["SYSTEMROOT"]) / "System32")
        build_env = env | {k: v for k, v in os.environ.items()
                           if k.upper() in {"PATH", "RUSTUP_HOME", "RUSTUP_TOOLCHAIN"}}
        build_env.setdefault("RUSTUP_HOME", str(Path.home() / ".rustup"))
        build_env.update(GOENV="off", GOTOOLCHAIN="local", GOPROXY="off", CGO_ENABLED="0",
                         GOCACHE=str(CACHE / "beta-native-gocache"), BLOOD_NO_VERDICT_CACHE="1")
        sources = stage(work)
        print("Building Go, Rust and Blood (full native, including negative controls)...", flush=True)
        tools = build(work, build_env, clang)
        clean = {"go": work / "go.exe", "rust": work / "clean/rust.exe", "blood": work / "clean/blood.exe"}
        artifacts = {name: executable(path) for name, path in clean.items()}
        print("Checking bytes, malformed inputs and compiled control programs...", flush=True)
        checks = verify(work, env, clean)
        batch = frames(1079, 384)
        image_batch = image_frames(work, build_env, env, batch)
        print("Timing rotating whole-process batches, synthetic and Go test image...", flush=True)
        benchmark = bench(clean, env, batch)
        image_benchmark = bench(clean, env, image_batch)
        image_benchmark.update(image=IMAGE, image_sha256=IMAGE_PIN, distinct_origins=184)
    report = {"version": "1.0.0-beta.1", "utc": datetime.now(timezone.utc).isoformat(),
              "host": {"os": platform.system(), "version": platform.version(), "arch": platform.machine(),
                       "logical_cpus": os.cpu_count(), "python": platform.python_version()},
              "source_sha256": SOURCE_PIN, "source_files": sources,
              "runner_sha256": digest(Path(__file__).read_bytes()), "build": tools,
              "executables": artifacts, "verification": checks, "benchmark": benchmark,
              "image_benchmark": image_benchmark}
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8", newline="\n")
    for label, result in [("synthetic", benchmark), ("video-001.png", image_benchmark)]:
        print(label, "median ms", {k: r["median_ms"] for k, r in result["results"].items()})
    print("Report:", args.output)


if __name__ == "__main__":
    main()
