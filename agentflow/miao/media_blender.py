"""Run only in a disposable, factory-startup Blender background process."""
import math
from pathlib import Path
import random
import sys


def build(seed):
    import bpy
    from mathutils import Vector

    if not bpy.app.background or bpy.data.filepath:
        raise RuntimeError("requires a fresh background scene")
    rng = random.Random(seed)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 12
    scene.cycles.use_denoising = True
    scene.render.resolution_percentage = 100
    scene.render.resolution_x, scene.render.resolution_y = 720, 576
    scene.world = bpy.data.worlds.new("Blue hour")
    scene.world.color = (0.075, 0.09, 0.15)

    def finish(name, color, metal, roughness):
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        shader = mat.node_tree.nodes.get("Principled BSDF")
        shader.inputs["Base Color"].default_value = (*color, 1)
        shader.inputs["Metallic"].default_value = metal
        shader.inputs["Roughness"].default_value = roughness
        return mat

    brass = finish("Brushed champagne", (0.76, 0.4, 0.115), 0.79, 0.25)
    marine = finish("Midnight enamel", (0.018, 0.06, 0.095), 0.4, 0.22)
    ivory = finish("Porcelain", (0.82, 0.69, 0.48), 0.16, 0.28)
    coral = finish("Vermilion", (0.95, 0.105, 0.022), 0.18, 0.21)
    aqua = finish("Turquoise", (0.012, 0.43, 0.4), 0.28, 0.2)
    floor = finish("Slate", (0.025, 0.04, 0.065), 0.05, 0.39)

    def assign(name, material):
        obj = bpy.context.object
        obj.name = name
        obj.data.materials.append(material)
        return obj

    def cylinder(name, radius, depth, z, material):
        bpy.ops.mesh.primitive_cylinder_add(vertices=96, radius=radius, depth=depth, location=(0, 0, z))
        obj = assign(name, material)
        bevel = obj.modifiers.new("Machined edge", "BEVEL")
        bevel.width, bevel.segments = min(0.045, depth / 4), 3

    def sphere(name, center, radius, material):
        bpy.ops.mesh.primitive_uv_sphere_add(segments=48, ring_count=24, location=center, radius=radius)
        assign(name, material)
        bpy.ops.object.shade_smooth()

    bpy.ops.mesh.primitive_plane_add(size=200, location=(0, 0, -0.01))
    assign("Studio floor", floor)
    cylinder("Plinth", 1.57, 0.24, 0.12, marine)
    cylinder("Base inlay", 1.59, 0.045, 0.19, brass)
    cylinder("Raised dial", 1.36, 0.1, 0.27, brass)
    cylinder("Dial face", 1.31, 0.05, 0.33, marine)
    cylinder("Axis mount", 0.27, 0.16, 0.4, brass)
    cylinder("Axis", 0.058, 2.2, 1.46, brass)
    for i in range(36):
        angle = i * math.tau / 36
        bpy.ops.mesh.primitive_cube_add(size=1, location=(1.18*math.cos(angle), 1.18*math.sin(angle), 0.36))
        mark = assign("Hour marker", ivory if i % 3 == 0 else brass)
        mark.scale = (0.18 if i % 3 == 0 else 0.075, 0.027, 0.012)
        mark.rotation_euler.z = angle
    center = Vector((0, 0, 2.18))
    sphere("Solar core", center, 0.65, brass)
    for i, (tilt, phase, mat) in enumerate(((0.26, 2.9, coral), (-0.81, -0.2, aqua),
                                           (1.18, 1.6, ivory), (0.67, 3.7, coral))):
        radius = 1.01 + i * 0.27
        bpy.ops.mesh.primitive_torus_add(major_radius=radius, minor_radius=0.024,
                                        major_segments=112, minor_segments=12, location=center)
        orbit = assign(f"Orbit {i+1}", brass if i != 1 else ivory)
        orbit.rotation_euler = (tilt, 0.15 * i, i * 0.24)
        a = phase + rng.uniform(-0.22, 0.22)
        delta = orbit.rotation_euler.to_matrix() @ Vector((radius*math.cos(a), radius*math.sin(a), 0))
        sphere(f"Planet {i+1}", center + delta, (0.19, 0.29, 0.2, 0.16)[i], mat)
    target = Vector((0, 0, 1.83))
    for pos, power, size, tint in [((-4, -3, 7), 1050, 4, (1, .79, .61)),
                                    ((3, 3, 5), 1300, 3, (.44, .72, 1)), ((4, -4, 3), 400, 2, (1, .9, .75))]:
        bpy.ops.object.light_add(type="AREA", location=pos)
        light = bpy.context.object
        light.data.energy, light.data.size, light.data.color = power, size, tint
        light.rotation_euler = (target - light.location).to_track_quat("-Z", "Y").to_euler()
    bpy.ops.object.camera_add(location=(5.5, -9, 6.3))
    cam = scene.camera = bpy.context.object
    cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
    cam.data.type, cam.data.ortho_scale = "ORTHO", 5.65
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = "//preview.png"
    bpy.ops.wm.save_as_mainfile(filepath=str(Path.cwd() / "orrery.blend"), compress=False)
    bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    build(int(sys.argv[sys.argv.index("--") + 1]))
