"""Run in Blender with --background --factory-startup --disable-autoexec. No user scenes."""
import json
import math
from hashlib import sha256
from pathlib import Path
import re
import sys

import bpy
import bmesh
from mathutils import Vector


def verified(folder):
    data=json.loads((folder/"browser.json").read_bytes())
    office=json.loads((folder/"office.json").read_bytes())
    code=data["proof"]["observed"]
    if (not data["passed"] or not data["proof"]["preview_verified"] or office["code"]!=code
            or sha256((folder/"Panel.vsdx").read_bytes()).hexdigest()!=office["sha256"]):
        raise ValueError("drawing or preview changed")
    match=re.fullmatch(r"PANEL-(\d+)x(\d+)-P(\d+)x(\d+)-T(\d+)",code)
    dims=list(map(int,match.groups())) if match else []
    if dims!=office["mm"] or dims!=[120,80,90,50,4] or office["diameter_mm"]!=6:
        raise ValueError("unexpected test geometry")
    return code,dims


def material(name,color,metal,roughness):
    m=bpy.data.materials.new(name)
    if not m.node_tree:m.use_nodes=True
    m.diffuse_color=(*color,1)
    shader=m.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value=(*color,1)
    shader.inputs["Metallic"].default_value=metal
    shader.inputs["Roughness"].default_value=roughness
    return m


def build(folder,code,dims):
    w,h,px,py,z=dims
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene=bpy.context.scene
    scene.unit_settings.system="METRIC"
    scene.unit_settings.scale_length=.001
    scene.unit_settings.length_unit='MILLIMETERS'
    bpy.ops.mesh.primitive_cube_add(size=1)
    plate=bpy.context.object
    plate.name="Panel"
    plate.dimensions=(w,h,z)
    bpy.ops.object.transform_apply(location=False,rotation=False,scale=True)
    for x in (-px/2,px/2):
        for y in (-py/2,py/2):
            bpy.ops.mesh.primitive_cylinder_add(vertices=96,radius=3,depth=3*z,location=(x,y,0))
            tool=bpy.context.object
            boolean=plate.modifiers.new("Through bore","BOOLEAN")
            boolean.operation="DIFFERENCE"
            boolean.solver="EXACT"
            boolean.object=tool
            bpy.context.view_layer.objects.active=plate
            bpy.ops.object.modifier_apply(modifier=boolean.name)
            bpy.data.objects.remove(tool,do_unlink=True)
    plate["part_number"]=code
    # Boolean operations may introduce an unassigned slot. Use the same finish on every face.
    plate.data.materials.clear()
    plate.data.materials.append(material("Anodized teal",(.025,.22,.225),.48,.37))
    for face in plate.data.polygons:face.material_index=0
    bpy.ops.object.select_all(action="DESELECT")
    plate.select_set(True)
    bpy.context.view_layer.objects.active=plate
    bpy.ops.wm.stl_export(filepath=str(folder/"Panel.stl"),export_selected_objects=True,use_scene_unit=False)
    # Render-only bevel leaves the mechanical mesh unchanged.
    edge=plate.modifiers.new("Display edge","BEVEL")
    edge.width=.32
    edge.segments=3
    edge.limit_method="ANGLE"
    edge.show_viewport=False
    bpy.ops.mesh.primitive_plane_add(size=3000,location=(0,0,-z/2-.05))
    plane=bpy.context.object
    plane.name="Backdrop"
    plane.hide_select=True
    plane.data.materials.append(material("Porcelain",(.76,.78,.73),.0,.85))
    world=bpy.data.worlds.new("Soft sky")
    scene.world=world
    if not world.node_tree:world.use_nodes=True
    world.node_tree.nodes["Background"].inputs["Color"].default_value=(.67,.73,.81,1)
    world.node_tree.nodes["Background"].inputs["Strength"].default_value=.85
    def point(o):
        o.rotation_euler=(-o.location).to_track_quat("-Z","Y").to_euler()
    bpy.ops.object.camera_add(location=(88,-141,161))
    scene.camera=bpy.context.object
    point(scene.camera)
    scene.camera.data.type="ORTHO"
    scene.camera.data.ortho_scale=175
    scene.camera.data.clip_end=3000
    for loc,power,size in [((-50,-80,145),490000,105),((40,100,90),320000,66)]:
        bpy.ops.object.light_add(type="AREA",location=loc)
        light=bpy.context.object
        light.data.energy=power
        light.data.size=size
        point(light)
    bpy.ops.object.select_all(action="DESELECT")
    plate.select_set(True)
    bpy.context.view_layer.objects.active=plate
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type=="VIEW_3D":
                area.spaces.active.region_3d.view_distance=175
                area.spaces.active.region_3d.view_rotation=scene.camera.rotation_euler.to_quaternion()
                area.spaces.active.shading.color_type="MATERIAL"
    scene.render.engine="CYCLES"
    scene.cycles.device="CPU"
    scene.cycles.samples=12
    scene.render.resolution_x=1000
    scene.render.resolution_y=680
    scene.render.resolution_percentage=100
    scene.render.use_stamp_filename=False
    scene.render.filepath="//Panel.png"
    bpy.ops.wm.save_as_mainfile(filepath=str(folder/"Panel.blend"))


def inspect(folder,code,dims):
    bpy.ops.wm.open_mainfile(filepath=str(folder/"Panel.blend"),load_ui=False,use_scripts=False)
    panel=bpy.data.objects["Panel"]
    w,h,px,py,z=dims
    extents=[round(v,4) for v in panel.dimensions]
    if any(panel.data.materials[p.material_index] is None for p in panel.data.polygons):raise ValueError("unassigned surface")
    if extents!=[w,h,z] or panel["part_number"]!=code:raise ValueError("extent mismatch")
    mesh=bmesh.new()
    mesh.from_mesh(panel.data)
    try:
        volume=mesh.calc_volume()
        topology=len(mesh.verts)-len(mesh.edges)+len(mesh.faces)
        if not all(e.is_manifold for e in mesh.edges) or topology!=-6:raise ValueError("unexpected topology")
    finally:mesh.free()
    theory=(w*h-4*math.pi*9)*z
    if abs(volume-theory)>.5:raise ValueError("volume outside tessellation tolerance")
    centres=[]
    for x in (-px/2,px/2):
        for y in (-py/2,py/2):
            for height in (-z/2,z/2):
                ring=[v.co for v in panel.data.vertices if abs(v.co.z-height)<.0001 and
                      abs(math.hypot(v.co.x-x,v.co.y-y)-3)<.001]
                if len(ring)!=96:raise ValueError("incomplete bore rim")
            centres.append([x,y])
    bpy.ops.render.render(write_still=True)
    return dict(schema="miao.engineering.b9",app="Blender",version=bpy.app.version_string,code=code,
        extents_mm=extents,centres_mm=centres,diameter_mm=6,vertices_per_ring=96,euler=topology,
        volume_mm3=round(volume,4),theoretical_mm3=round(theory,4),manifold=True,reopened=True,
        sha256={name:sha256((folder/name).read_bytes()).hexdigest() for name in ["Panel.blend","Panel.stl","Panel.png"]})


if __name__=="__main__":
    root=Path(sys.argv[sys.argv.index("--")+1]).resolve(strict=True)
    if any((root/n).exists() for n in ["Panel.blend","Panel.png","Panel.stl","engineering.json"]):
        raise SystemExit("choose a fresh output directory")
    code,dimensions=verified(root)
    build(root,code,dimensions)
    receipt=inspect(root,code,dimensions)
    (root/"engineering.json").write_text(json.dumps(receipt,indent=2),encoding="utf8")
    print("PASS",receipt["code"],receipt["extents_mm"],receipt["volume_mm3"])
