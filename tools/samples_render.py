"""Studio product shots from the same checked-in triangles as each sample.

Requires Blender 4.3.2. Run from the repository root after tools/samples.py:
blender -b --factory-startup --python-exit-code 1 --python tools/samples_render.py
Optionally append -- helix hero, or another subset of image names.
"""

import json
import math
import os
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / "samples"
IMAGES = ROOT / "static/gallery"

# Facing angle from front, elevation, longest image dimension.
POSES = {
    "hero": (32, 23, 0.958),
    "helix": (32, 23, 0.815),
    "arc": (-41, 22, 0.792),
    "comb": (32, 36, 0.814),
    "axis": (43, 28, 0.788),
    "orbit": (20, 24, 0.768),
    "loft": (20, 34, 0.788),
}


def linear(hexcode):
    return tuple((int(hexcode[i : i + 2], 16) / 255.0) ** 2.2 for i in (1, 3, 5)) + (1,)


def material(name, color, layer_height=None, rough=0.32):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    link = mat.node_tree.links.new
    p = nodes.get("Principled BSDF")
    p.inputs["Base Color"].default_value = linear(color)
    p.inputs["Roughness"].default_value = rough
    if not layer_height:
        p.inputs["Specular IOR Level"].default_value = 0.04
        return mat
    p.inputs["Specular IOR Level"].default_value = 0.40
    # Fine FDM relief in real-world scale. Material stays matte, even at the rim.
    pos = nodes.new("ShaderNodeTexCoord")
    axis = nodes.new("ShaderNodeSeparateXYZ")
    link(pos.outputs["Object"], axis.inputs[0])
    mul = nodes.new("ShaderNodeMath")
    mul.operation = "MULTIPLY"
    mul.inputs[1].default_value = 2 * math.pi / layer_height
    link(axis.outputs["Y" if name in ("arc", "comb") else "Z"], mul.inputs[0])
    sin = nodes.new("ShaderNodeMath")
    sin.operation = "SINE"
    link(mul.outputs[0], sin.inputs[0])
    bump = nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.16
    bump.inputs["Distance"].default_value = layer_height * 0.11
    link(sin.outputs[0], bump.inputs["Height"])
    link(bump.outputs[0], p.inputs["Normal"])
    return mat


def lamp(name, location, power, size, color):
    lamp_data = bpy.data.lights.new(name, "AREA")
    lamp_data.energy = power
    lamp_data.shape = "DISK"
    lamp_data.size = size
    lamp_data.color = color
    ob = bpy.data.objects.new(name, lamp_data)
    bpy.context.collection.objects.link(ob)
    ob.location = location
    ob.rotation_euler = (-ob.location).to_track_quat("-Z", "Y").to_euler()


def load_mesh(rec):
    name = rec["id"]
    bpy.ops.wm.stl_import(filepath=str(DIRECTORY / rec["filename"]))
    obj = bpy.context.object
    mesh = obj.data
    # Assembly poses only. STLs remain in their flat printing orientation.
    for vert in mesh.vertices:
        p = vert.co
        if name in ("arc", "comb"):
            p.y, p.z = -p.z, p.y
        if name == "orbit":
            if p.x < 0:
                p.x += 36
            else:
                p.x -= 36
                p.z = 44.85 - p.z
                p.y *= -1
    xs, ys, zs = zip(*(v.co for v in mesh.vertices))
    center = Vector([(min(a) + max(a)) / 2 for a in (xs, ys, zs)])
    factor = 2 / max(max(a) - min(a) for a in (xs, ys, zs))
    for v in mesh.vertices:
        v.co = (v.co - center) * factor
    mesh.update()
    bm = bmesh.new()
    bm.from_mesh(mesh)
    assert all(edge.is_manifold and edge.is_contiguous for edge in bm.edges)
    assert bm.calc_volume(signed=True) > 0
    tree = BVHTree.FromBMesh(bm)
    bm.faces.ensure_lookup_table()
    collisions = [
        (i, j)
        for i, j in tree.overlap(tree)
        if not set(bm.faces[i].verts).intersection(bm.faces[j].verts)
    ]
    assert not collisions, (name, collisions[:5])
    for face in bm.faces:
        face.smooth = name != "axis"
    for edge in bm.edges:
        edge.smooth = edge.calc_face_angle() < math.radians(43 if name == "helix" else 23)
    bm.to_mesh(mesh)
    bm.free()
    mat = material(name, rec["color"], factor * 0.20)
    obj.data.materials.append(mat)
    return obj


def render(rec, name):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = 0.015
    scene.cycles.adaptive_min_samples = 16
    scene.cycles.samples = int(os.environ.get("SAMPLES", 96))
    scene.cycles.use_denoising = False
    scene.cycles.max_bounces = 4
    scene.cycles.diffuse_bounces = 2
    scene.cycles.glossy_bounces = 2
    scene.render.film_transparent = hero = name == "hero"
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
    scene.world = bpy.data.worlds.new("Studio")
    scene.world.use_nodes = True
    scene.world.node_tree.nodes["Background"].inputs[0].default_value = (0.80, 0.88, 1, 1)
    scene.world.node_tree.nodes["Background"].inputs[1].default_value = 0.20

    obj = load_mesh(rec)
    az, el, framing = POSES[name]
    az = math.radians(az)
    el = math.radians(el)
    direction = Vector([math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el)])
    cam = bpy.data.cameras.new("Camera")
    camera = bpy.data.objects.new("Camera", cam)
    scene.collection.objects.link(camera)
    scene.camera = camera
    cam.type = "ORTHO"
    rot = (-direction).to_track_quat("-Z", "Y")
    camera.rotation_euler = rot.to_euler()
    camera.location = direction * 10
    verts = [rot.inverted() @ v.co for v in obj.data.vertices]
    xs, ys, _ = zip(*verts)
    camera.location += rot @ Vector(((max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2, 0))
    side = max(max(xs) - min(xs), max(ys) - min(ys))
    cam.ortho_scale = side / framing
    bpy.ops.mesh.primitive_plane_add(
        size=120, location=(0, 0, min(v.co.z for v in obj.data.vertices) - 0.001)
    )
    floor = bpy.context.object
    floor.data.materials.append(material("Base", "#2b2c30", rough=0.85))
    floor.visible_camera = not hero

    # Light positions relative to the lens. A narrow backlight defines edges.
    def light(label, x, y, z, *settings):
        lamp(
            label,
            (x * math.cos(az) - y * math.sin(az), x * math.sin(az) + y * math.cos(az), z),
            *settings,
        )

    light("Key", -3.2, -2.6, 3.0, 300, 2.77, (1, 0.93, 0.86))
    light("Fill", 3, -3, 2.2, 80, 3, (0.79, 0.90, 1))
    light("Edge", 3.75, 2.2, 1.5, 565, 1.75, (0.95, 0.95, 1))
    light("Top", 0, 0.6, 6.0, 175, 3.4, (1, 0.96, 0.9))
    width = int(os.environ.get("SIZE", 1024 if hero else 512))
    scene.render.resolution_x = width
    scene.render.resolution_y = width
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "WEBP"
    scene.render.image_settings.color_mode = "RGBA" if hero else "RGB"
    scene.render.image_settings.quality = 96
    scene.render.filepath = str(IMAGES / (name + ".webp"))
    bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    selected = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else None
    IMAGES.mkdir(exist_ok=True, parents=True)
    records = {r["id"]: r for r in json.loads((DIRECTORY / "index.json").read_text())}
    for name in selected or POSES:
        render(records["helix" if name == "hero" else name], name)
