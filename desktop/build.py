"""Build a standalone Windows executable with embedded web assets and app icon."""
from pathlib import Path
import os
import shutil
import struct
import sys
import subprocess
import zlib

root = Path(__file__).resolve().parent


def icon():
    # Miao cat mark on a transparent background, stored as PNG inside an ICO.
    def pixel(x, y):
        if ((x - 31.5) / 27) ** 2 + ((y - 34) / 22) ** 2 > 1 and not (
                5 <= x <= 58 and 7 + abs(min(x, 63 - x) - 6) * .66 <= y <= 33):
            return bytes(4)
        if (abs(min(x, 63 - x) - 20) < 2.5 and 28 <= y <= 35) or (
                abs(y - (43 - .12 * (x - 31.5) ** 2)) < 1.8 and abs(x - 31.5) <= 5):
            return b"\xff\xff\xff\xff"
        return b"\x13\x64\x4e\xff"

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    pixels = b"".join(b"\0" + b"".join(pixel(x, y) for x in range(64)) for y in range(64))
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 64, 64, 8, 6, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))
    data = struct.pack("<HHHBBBBHHII", 0, 1, 1, 64, 64, 0, 0, 1, 32, len(png), 22) + png
    (root/"assets").mkdir(exist_ok=True)
    (root/"assets/icon.ico").write_bytes(data)


if __name__ == "__main__":
    icon()
    npm = "npm.cmd" if os.name == "nt" else "npm"
    if "--skip-install" not in sys.argv:
        subprocess.run([npm, "ci", "--no-audit", "--no-fund"], cwd=root, check=True)
    subprocess.run([npm, "run", "build"], cwd=root, check=True)
    subprocess.run(["cargo", "build", "--locked", "--release"], cwd=root, check=True)
    filename = "miao-app.exe" if os.name == "nt" else "miao-app"
    target = Path(os.getenv("CARGO_TARGET_DIR", "target"))
    out = root.parent/"bin"
    out.mkdir(exist_ok=True)
    shutil.copy2(root/target/"release"/filename, out/filename)
    if "windows-gnu" in subprocess.check_output(["rustc", "-vV"], text=True):
        release = root/target/"release"
        loader = release/"WebView2Loader.dll"
        if not loader.exists():
            loader = next(release.glob("build/webview2-com-sys*/**/out/x64/WebView2Loader.dll"))
        shutil.copy2(loader, out/"WebView2Loader.dll")
    print("Built", out/filename)
