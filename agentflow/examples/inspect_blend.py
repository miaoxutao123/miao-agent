"""Run inside Blender in background mode. Inspect the current scene without saving it."""
import json
from pathlib import Path
import sys

import bpy

scene = bpy.context.scene
meshes = [ob for ob in scene.objects if ob.type == "MESH"]
report = {"blender": bpy.app.version_string, "scene": scene.name,
          "object_count": len(scene.objects), "mesh_count": len(meshes),
          "vertices": sum(len(ob.data.vertices) for ob in meshes),
          "faces": sum(len(ob.data.polygons) for ob in meshes),
          "triangles": sum(len(ob.data.loop_triangles) for ob in meshes),
          "objects": [ob.name for ob in list(scene.objects)[:50]],
          "frame_range": [scene.frame_start, scene.frame_end],
          "resolution": [scene.render.resolution_x, scene.render.resolution_y],
          "resolution_percent": scene.render.resolution_percentage}
Path(sys.argv[-1]).write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
