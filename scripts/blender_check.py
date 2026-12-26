"""Generate one synthetic project with the local Blender executable for acceptance tests."""
import asyncio
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

from demo import ROOT

sys.path.insert(0, str(ROOT / "agentflow"))
from examples.blender_mcp import find_blender  # noqa: E402
from miao.extensions import Extensions  # noqa: E402

BLENDER_CONFIG = ROOT / "agentflow/mcp.blender.json"
SKILLS = ROOT / "agentflow/skills"
CREATE = """
import sys, bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(size=3)
bpy.context.object.name = sys.argv[-1]
bpy.context.scene.frame_end = 72
bpy.ops.wm.save_as_mainfile(filepath=sys.argv[-2], check_existing=False)
"""


def create_fixture(root):
    marker = "Mesh_" + secrets.token_hex(4)
    subprocess.run([find_blender(), "--background", "--factory-startup", "--disable-autoexec",
                    "--python-exit-code", "1", "--python-expr", CREATE, "--",
                    str(root / "sample.blend"), marker], cwd=root, check=True, timeout=40)
    return marker


async def main():
    with tempfile.TemporaryDirectory(prefix="miao-blender-") as folder:
        work = Path(folder)
        marker = create_fixture(work)
        ext = Extensions(mcp=BLENDER_CONFIG, root=work, skills=SKILLS)
        try:
            await ext.reload()
            call = {"name": "mcp__blender__inspect_scene", "arguments": {"path": "sample.blend"}}
            assert ext.binding(call, ext.pool)
            response = await ext.execute("inspection", call, True)
            print(response)
            assert response["status"] == "ok"
            item = response["result"]
            assert item["objects"] == [marker] and item["faces"] == 6 and item["triangles"] == 12
        finally:
            await ext.close()


if __name__ == "__main__":
    asyncio.run(main())
