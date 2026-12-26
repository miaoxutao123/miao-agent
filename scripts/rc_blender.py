"""Isolated Blender background adapter. All model inputs are validated by rc_apps."""
import json
import math
from pathlib import Path
import sys

import bpy
import bmesh
from mathutils import Vector


def linear(q):
    c=q/255
    return c/12.92 if c<=.04045 else ((c+.055)/1.055)**2.4


def srgb(value):
    c=min(1,max(0,value))
    return round(255*(c*12.92 if c<=.0031308 else 1.055*c**(1/2.4)-.055))


def build_object(row):
    x,y,z,t=(row[i] for i in ("x","y","z","t"))
    if row["kind"]=="box":
        bpy.ops.mesh.primitive_cube_add(size=1,location=(x,y,z))
        obj=bpy.context.object
        obj.dimensions=(row["w"],row["h"],t)
        bpy.ops.object.transform_apply(location=False,rotation=False,scale=True)
    else:
        bpy.ops.mesh.primitive_cylinder_add(vertices=96,radius=row["d"]/2,depth=t,location=(x,y,z))
        obj=bpy.context.object
    obj.name=row["id"]
    if obj.name!=row["id"]:
        raise ValueError("Blender object name conflict")
    for bore in row.get("holes",[]):
        bpy.ops.mesh.primitive_cylinder_add(vertices=96,location=(bore["x"],bore["y"],z),
                                           radius=bore["d"]/2,depth=t*2)
        cutter=bpy.context.object
        effect=obj.modifiers.new("Through hole","BOOLEAN")
        effect.operation="DIFFERENCE"
        effect.solver="EXACT"
        effect.object=cutter
        bpy.context.view_layer.objects.active=obj
        bpy.ops.object.modifier_apply(modifier=effect.name)
        bpy.data.objects.remove(cutter,do_unlink=True)
    material=bpy.data.materials.new(row["id"])
    if not material.node_tree:
        material.use_nodes=True
    color=tuple(linear(c) for c in bytes.fromhex(row["color"][1:]))+(1,)
    material.diffuse_color=color
    shader=material.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value=color
    shader.inputs["Roughness"].default_value=.45
    shader.inputs["Metallic"].default_value=.1
    obj.data.materials.clear()
    obj.data.materials.append(material)
    for face in obj.data.polygons:
        face.material_index=0


def configure_scene(scene):
    meshes=[o for o in scene.objects if o.type=="MESH"]
    corners=[o.matrix_world@Vector(p) for o in meshes for p in o.bound_box]
    lo=Vector(tuple(map(min,zip(*corners))))
    hi=Vector(tuple(map(max,zip(*corners))))
    centre=(lo+hi)/2
    span=max((hi-lo).length,1)
    def point(obj):
        obj.rotation_euler=(centre-obj.location).to_track_quat("-Z","Y").to_euler()
    world=bpy.data.worlds.new("Studio")
    scene.world=world
    if not world.node_tree:
        world.use_nodes=True
    background=world.node_tree.nodes["Background"]
    background.inputs["Color"].default_value=(.76,.83,.90,1)
    background.inputs["Strength"].default_value=.76
    bpy.ops.object.camera_add(location=centre+span*Vector((.78,-1.2,1.5)))
    camera=bpy.context.object
    scene.camera=camera
    point(camera)
    camera.data.type="ORTHO"
    camera.data.clip_end=span*10
    axes=camera.rotation_euler.to_quaternion().inverted()
    projected=[axes@(p-centre) for p in corners]
    camera.data.ortho_scale=2.32*max(max(abs(p.x),abs(p.y)*1.5) for p in projected)
    for offset,power in [((-.65,-.6,1.3),15),((.35,.70,.68),8)]:
        bpy.ops.object.light_add(type="AREA",location=centre+span*Vector(offset))
        lamp=bpy.context.object
        lamp.data.energy=power*span**2
        lamp.data.size=.85*span
        point(lamp)
    bpy.ops.object.select_all(action="DESELECT")
    for obj in meshes:
        obj.select_set(True)
    bpy.context.view_layer.objects.active=meshes[0]
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type=="VIEW_3D":
                view=area.spaces.active
                view.region_3d.view_distance=span*1.25
                view.region_3d.view_location=centre
                view.region_3d.view_rotation=camera.rotation_euler.to_quaternion()
                view.clip_end=span*50
                view.shading.color_type="MATERIAL"
    scene.render.engine="CYCLES"
    scene.cycles.device="CPU"
    scene.cycles.samples=8
    scene.render.resolution_x=900
    scene.render.resolution_y=600
    scene.render.resolution_percentage=100
    scene.render.use_stamp_filename=False


def rings(mesh):
    # Join only vertical faces in XY, ignoring triangulation on caps.
    groups={}
    for f in mesh.faces:
        if abs(f.normal.z)>.05:
            continue
        pts={tuple(v.co[:2]) for v in f.verts}
        merged=pts.union(*(groups[p] for p in pts if p in groups))
        for p in merged:
            groups[p]=merged
    seen=set()
    for p,points in groups.items():
        if p in seen:
            continue
        seen.update(points)
        xs,ys=zip(*points)
        w,h=max(xs)-min(xs),max(ys)-min(ys)
        x,y=(max(xs)+min(xs))/2,(max(ys)+min(ys))/2
        if len(points)==4:
            yield dict(kind="box",x=x,y=y,w=w,h=h)
        elif len(points)>=90 and all(abs(math.hypot(a-x,b-y)-w/2)<.002 for a,b in points):
            yield dict(kind="cylinder",x=x,y=y,d=w)
        else:
            raise ValueError("irregular vertical contour")


def inspect_object(obj):
    mesh=bmesh.new()
    try:
        mesh.from_mesh(obj.data)
        mesh.transform(obj.matrix_world)
        mesh.normal_update()
        if not all(edge.is_manifold for edge in mesh.edges):
            raise ValueError("open mesh in "+obj.name)
        euler=len(mesh.verts)-len(mesh.edges)+len(mesh.faces)
        contours=sorted(rings(mesh),key=lambda r:r.get("w",r.get("d")),reverse=True)
        outer=contours[0]
        holes=[{k:round(h[k],4) for k in ("x","y","d")} for h in contours[1:]]
        z=[v.co.z for v in mesh.verts]
        color=obj.data.materials[0].diffuse_color
        row={k:round(v,4) if type(v) is float else v for k,v in outer.items()}
        row.update(id=obj.name,z=round((min(z)+max(z))/2,4),t=round(max(z)-min(z),4),
                   color="#%02X%02X%02X"%tuple(srgb(v) for v in color[:3]))
        if holes:
            row["holes"]=sorted(holes,key=lambda h:(h["x"],h["y"]))
        if euler!=2-2*len(holes):
            raise ValueError("bore topology mismatch in "+obj.name)
        return row,dict(id=obj.name,manifold=True,euler=euler,volume_mm3=round(mesh.calc_volume(),5))
    finally:
        mesh.free()


def execute(folder,spec):
    path=folder/(spec["name"]+".blend")
    if spec["write"]:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene=bpy.context.scene
        scene.unit_settings.system="METRIC"
        scene.unit_settings.scale_length=.001
        scene.unit_settings.length_unit="MILLIMETERS"
        for row in spec["items"]:
            build_object(row)
        bpy.context.view_layer.update()
        configure_scene(scene)
        scene.render.filepath="//"+spec["name"]+".png"
        bpy.ops.wm.save_as_mainfile(filepath=str(path))
    bpy.ops.wm.open_mainfile(filepath=str(path),load_ui=False,use_scripts=False)
    scene=bpy.context.scene
    meshes=[o for o in scene.objects if o.type=="MESH"]
    items,solids=zip(*(inspect_object(o) for o in meshes))
    if spec["stl"]:
        bpy.ops.object.select_all(action="DESELECT")
        for obj in meshes:
            obj.select_set(True)
        bpy.ops.wm.stl_export(filepath=str(path.with_suffix(".stl")),export_selected_objects=True,use_scene_unit=False)
    if spec["preview"]:
        scene.render.filepath=str(path.with_suffix(".png"))
        bpy.ops.render.render(write_still=True)
    return dict(app="Blender",version=bpy.app.version_string,units="mm",reopened=True,items=items,solids=solids)


if __name__=="__main__":
    job=Path(sys.argv[sys.argv.index("--")+1]).resolve(strict=True)
    try:
        result=execute(job.parent,json.loads(job.read_bytes()))
    except ValueError as exc:
        result={"error":str(exc)}
    (job.parent/"readback.json").write_text(json.dumps(result,ensure_ascii=False),encoding="utf8")
