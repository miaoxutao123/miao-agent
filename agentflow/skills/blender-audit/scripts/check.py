"""List top-level Blender candidates without opening project files."""
import json
from pathlib import Path

projects = [{"file": p.name, "bytes": p.stat().st_size}
            for p in sorted(Path.cwd().glob("*.blend"))
            if not p.is_symlink() and p.is_file()]
print(json.dumps({"files": projects}, ensure_ascii=False))
