"""Run from any working directory after scripts/build.py."""
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
for cwd, args in [
    (".", [sys.executable, "scripts/verify_contracts.py"]),
    ("gateway", ["go", "test", "-mod=readonly", "./..."]),
    ("gateway", ["go", "vet", "./..."]),
    ("tools", ["cargo", "test", "--locked"]),
    ("agentflow", [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"]),
    (".", [sys.executable, "scripts/state_check.py"]),
    (".", [sys.executable, "scripts/demo.py"]),
    (".", [sys.executable, "scripts/demo.py", "--approve-demo-write"]),
]:
    print(f"[{cwd}] {' '.join(args)}", flush=True)
    subprocess.run(args, cwd=root / cwd, check=True)
