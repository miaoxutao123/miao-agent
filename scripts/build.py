"""Build both native components into bin/. No system installation or API keys."""
from pathlib import Path
import os
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
suffix = ".exe" if os.name == "nt" else ""
out = ROOT / "bin"
out.mkdir(exist_ok=True)
subprocess.run(["go", "build", "-mod=readonly", "-ldflags=-s -w", "-o",
                str(out / ("miao-gateway" + suffix)), "./cmd/gateway"],
               cwd=ROOT / "gateway", check=True)
subprocess.run(["cargo", "build", "--locked", "--release", "--target-dir", "target"],
               cwd=ROOT / "tools", check=True)
shutil.copy2(ROOT / "tools" / "target" / "release" / ("miao-tools" + suffix), out)
print("Built", out)
