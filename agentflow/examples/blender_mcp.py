"""Local stdio MCP bridge for read-only inspection of trusted Blender projects."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.server import Settings

Settings.model_rebuild()
app = FastMCP("blender-inspection", log_level="WARNING")


def find_blender():
    if binary := shutil.which("blender"):
        return binary
    installs = sorted(Path("C:/Program Files/Blender Foundation").glob("Blender */blender.exe"))
    if installs:
        return str(installs[-1])
    raise FileNotFoundError("set --blender in the MCP configuration")


def project(root, path):
    file = (root / path).resolve(strict=True)
    if Path(path).is_absolute() or not file.is_relative_to(root) or file.suffix.lower() != ".blend":
        raise ValueError("expected a workspace-relative .blend file")
    return file


@app.tool()
def inspect_scene(path: str) -> dict[str, object]:
    """只读检查工作区中的 Blender .blend 相对路径，返回对象名、网格统计、帧范围和渲染分辨率。"""
    file = project(workspace, path)
    script = Path(__file__).with_name("inspect_blend.py").resolve()
    with tempfile.TemporaryDirectory(prefix="miao-blender-") as tmp:
        result = Path(tmp) / "report.json"
        try:
            proc = subprocess.run([binary, "--background", "--factory-startup", "--disable-autoexec",
                                   str(file), "--python-exit-code", "1", "--python", str(script),
                                   "--", str(result)], cwd=tmp, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=25)
        except subprocess.TimeoutExpired:
            raise ValueError("Blender inspection timed out") from None
        if proc.returncode or not result.is_file():
            raise ValueError("Blender could not inspect the project")
        return json.loads(result.read_text(encoding="utf-8"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--blender")
    options = parser.parse_args()
    workspace = options.workspace.resolve(strict=True)
    binary = options.blender or find_blender()
    app.run(transport="stdio")
