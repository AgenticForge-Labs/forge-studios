"""Build an offline Blender screen test from a seated Bambu Studio print plate."""

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

import bpy
import numpy as np
from mathutils import Matrix, Vector

FPS = 24
FRAMES = 192
UNIT = 0.027
FLOOR = -37.5
MODEL = "3D/Objects/object_1.model"
PAINT = {b"4": 0, b"8": 1, b"0C": 2, b"1C": 3, b"": 0}
PALETTE = ("#bd3827", "#a3adb5", "#e6d9b9", "#251b25")


def arguments():
    parser = argparse.ArgumentParser()
    parser.add_argument("--print", dest="source", required=True, type=Path)
    parser.add_argument("--background", required=True, type=Path)
    parser.add_argument("--stone", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    return parser.parse_args(sys.argv[sys.argv.index("--") + 1:])


def position(x, y, z):
    return Vector((UNIT * x, UNIT * y, UNIT * (z - FLOOR)))


def srgb(hex_color):
    channels = [int(hex_color.lstrip("#")[i:i+2], 16) / 255 for i in (0, 2, 4)]
    return tuple(c / 12.92 if c < 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)


def smooth(lo, hi, x):
    t = np.clip((x - lo) / (hi - lo), 0.0, 1.0)
    return t * t * (3 - 2 * t)


def print_mesh(path):
    vertices, triangles, material_slots = [], [], []
    mixed = 0
    with ZipFile(path) as archive:
        main = ElementTree.fromstring(archive.read("3D/3dmodel.model"))
        components = main.findall(".//{*}component")
        if len(components) != 1 or main.get("unit") != "millimeter":
            raise ValueError("Expected the original single-model millimeter dragon plate")
        component = components[0]
        model_path = next(str(value).lstrip("/") for key, value in component.attrib.items() if key.endswith("}path"))
        identity = "1 0 0 0 1 0 0 0 1 0 0 0"
        if model_path != MODEL or component.get("transform", identity) != identity:
            raise ValueError("The plate does not contain the expected untransformed dragon component")
        colors = json.loads(archive.read("Metadata/project_settings.config"))["filament_colour"]
        with archive.open(model_path) as model:
            for line in model:
                if b"<vertex " in line:
                    x, y, z = map(float, line.split(b'"')[1::2])
                    vertices.append((UNIT * x, UNIT * y, UNIT * (z - FLOOR)))
                if b"<triangle " in line:
                    fields = line.split(b'"')[1::2]
                    triangles.append(tuple(map(int, fields[:3])))
                    color = fields[3] if len(fields) > 3 else b""
                    if color not in PAINT:
                        mixed += 1
                    material_slots.append(PAINT.get(color, 0))
    mesh = bpy.data.meshes.new("Print-derived skin")
    mesh.from_pydata(vertices, [], triangles)
    mesh.update()
    dragon = bpy.data.objects.new("Ember · Print surface", mesh)
    bpy.context.collection.objects.link(dragon)
    for label, color, original in zip(("Copper", "Silver", "Ivory", "Eye"), PALETTE, colors, strict=True):
        material = bpy.data.materials.new(label)
        material.diffuse_color = (*srgb(color), 1)
        material.use_nodes = True
        surface = material.node_tree.nodes.get("Principled BSDF")
        surface.inputs["Base Color"].default_value = material.diffuse_color
        surface.inputs["Roughness"].default_value = 0.51 if label == "Copper" else 0.33
        surface.inputs["Metallic"].default_value = 0.32 if label == "Silver" else 0
        if label == "Copper":
            noise = material.node_tree.nodes.new("ShaderNodeTexNoise")
            noise.inputs["Scale"].default_value = 66
            bump = material.node_tree.nodes.new("ShaderNodeBump")
            bump.inputs["Strength"].default_value = 0.17
            bump.inputs["Distance"].default_value = 0.021
            material.node_tree.links.new(noise.outputs["Fac"], bump.inputs["Height"])
            material.node_tree.links.new(bump.outputs["Normal"], surface.inputs["Normal"])
        material["print_filament_hex"] = original
        mesh.materials.append(material)
    mesh.polygons.foreach_set("material_index", material_slots)
    mesh.polygons.foreach_set("use_smooth", np.ones(len(triangles), dtype=np.bool_))
    dragon["source_3mf"] = path.name
    with path.open("rb") as source_file:
        dragon["source_sha256"] = hashlib.file_digest(source_file, "sha256").hexdigest()
    dragon["original_triangles"] = len(triangles)
    dragon["mixed_paint_triangles_assigned_body"] = mixed
    bpy.context.view_layer.objects.active = dragon
    simplifier = dragon.modifiers.new("Print mesh reduction", "DECIMATE")
    simplifier.ratio = 0.046
    bpy.ops.object.modifier_apply(modifier=simplifier.name)
    print(f"Imported {len(triangles):,} print faces; {len(dragon.data.polygons):,} retained for animation.", flush=True)
    return dragon


def rig(dragon):
    data = bpy.data.armatures.new("Ember skeleton")
    arm = bpy.data.objects.new("Ember · Animation rig", data)
    bpy.context.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    arm.select_set(True)
    arm.show_in_front = True
    bpy.ops.object.mode_set(mode="EDIT")

    def add(name, head, tail, parent=None, deform=True):
        bone = data.edit_bones.new(name)
        bone.head = position(*head)
        bone.tail = position(*tail)
        bone.use_deform = deform
        if parent:
            bone.parent = data.edit_bones[parent]
            bone.use_connect = (bone.head - bone.parent.tail).length < 0.0001

    add("Body", (0, 6, -26), (0, -13, -12))
    add("Head", (0, -17, 0), (0, -21, 21), "Body")
    add("Tail", (0, 3, -26), (0, 29, -31), "Body")
    for side, sign in (("L", 1), ("R", -1)):
        add(f"Wing.{side}", (9 * sign, -4, -12), (13 * sign, 5, 6), "Body")
        for limb, hip, knee, ankle in (
            ("Front", (8, -17, -12), (8, -15, -25), (8, -22, -34.5)),
            ("Hind", (12, 1, -22), (16, -8, -24), (16, -10, -34.5)),
        ):
            h, k, a = [(x * sign, y, z) for x, y, z in (hip, knee, ankle)]
            toe = (a[0], a[1] - 6, a[2])
            upper = f"{limb}.Upper.{side}"
            lower = f"{limb}.Lower.{side}"
            add(upper, h, k, "Body")
            add(lower, k, a, upper)
            add(f"{limb}.Paw.{side}", a, toe, lower)
            add(f"{limb}.IK.{side}", a, toe, deform=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    for side in ("L", "R"):
        for limb in ("Front", "Hind"):
            ctrl = f"{limb}.IK.{side}"
            ik = arm.pose.bones[f"{limb}.Lower.{side}"].constraints.new("IK")
            ik.target, ik.subtarget, ik.chain_count = arm, ctrl, 2
            ik.use_stretch = False
            rotation = arm.pose.bones[f"{limb}.Paw.{side}"].constraints.new("COPY_ROTATION")
            rotation.target = arm
            rotation.subtarget = ctrl
            rotation.target_space = "POSE"
            rotation.owner_space = "POSE"

    paint_weights(dragon)
    deform = dragon.modifiers.new("Ember skeletal deformation", "ARMATURE")
    deform.object = arm
    deform.use_deform_preserve_volume = True
    dragon.parent = arm
    arm.rotation_euler.z = math.pi / 2
    return arm


def mark_character_asset(scene, arm, dragon):
    collection = bpy.data.collections.new("Ember · Print-derived character")
    scene.collection.children.link(collection)
    for obj in (arm, dragon):
        for previous in list(obj.users_collection):
            previous.objects.unlink(obj)
        collection.objects.link(obj)
    collection.asset_mark()
    collection.asset_data.description = (
        "Rigged Forge Born dragon made from the production print surface. Includes the Rune Stone approach action."
    )


def paint_weights(dragon):
    coords = np.empty(len(dragon.data.vertices) * 3, dtype=np.float32)
    dragon.data.vertices.foreach_get("co", coords)
    x, y, z = (coords.reshape(-1, 3) / UNIT).T
    z = z + FLOOR
    head = smooth(-3, 7, z) * (1 - smooth(-3, 8, y))
    tail = smooth(4, 19, y) * (1 - smooth(-18, -9, z))
    bone_weights = {"Head": head, "Tail": tail}
    for side, transverse in (("L", x), ("R", -x)):
        wing = smooth(4, 10, transverse) * smooth(-10, 1, y) * (1 - smooth(9, 17, y))
        wing *= smooth(-24, -13, z) * (1 - smooth(6, 12, z))
        bone_weights[f"Wing.{side}"] = wing * (1 - head)
        front = smooth(1.5, 5, transverse) * (1 - smooth(-17.5, -12.5, y)) * (1 - smooth(-26, -12, z))
        hind = smooth(8, 13, transverse) * smooth(-18.5, -13.5, y) * (1 - smooth(2, 7, y))
        hind *= 1 - smooth(-24, -14, z)
        lower = 1 - smooth(-33, -23, z)
        foot = 1 - smooth(-36, -32, z)
        for limb, influence in (("Front", front), ("Hind", hind)):
            bone_weights[f"{limb}.Upper.{side}"] = influence * (1 - lower)
            bone_weights[f"{limb}.Lower.{side}"] = influence * lower * (1 - foot)
            bone_weights[f"{limb}.Paw.{side}"] = influence * lower * foot

    other = np.sum(list(bone_weights.values()), axis=0)
    bone_weights["Body"] = np.maximum(0.0, 1.0 - other)
    total = np.maximum(1.0, other)
    for name, weights in bone_weights.items():
        group = dragon.vertex_groups.new(name=name)
        # Quantize to 1/1024 so assignments can be batched for dense print geometry.
        packed = np.rint(np.clip(weights / total, 0.0, 1.0) * 1024).astype(np.int16)
        for weight in np.unique(packed):
            if weight:
                group.add(np.flatnonzero(packed == weight).tolist(), float(weight) / 1024, "REPLACE")


def animate(arm):
    stride, stance = 0.42, 0.66
    for frame in range(1, FRAMES + 1):
        t = (frame - 1) / FPS
        p = float(np.clip((t - 0.76) / 4.13, 0, 1))
        step = 0.095
        if p < step:
            fraction = p * p / (2 * step * (1 - step))
        elif p > 1 - step:
            fraction = 1 - (1 - p) ** 2 / (2 * step * (1 - step))
        else:
            fraction = (p - step / 2) / (1 - step)
        travelled = 2.76 * fraction
        weight = float(smooth(0, step, p) * (1 - smooth(1 - step, 1, p)))
        attention = float(smooth(5.02, 5.87, t) * (1 - smooth(6.65, 7.42, t)))
        standing = float(smooth(0.32, 1.04, t) * (1 - smooth(4.69, 5.42, t)))
        phase = travelled / stride
        arm.location.x = -2.28 + travelled
        arm.keyframe_insert("location", frame=frame)
        for name, angles in {
            "Head": (-0.18 * attention - 0.16 * standing + 0.035 * weight * math.cos(math.tau * phase),
                     0, 0.082 * attention),
            "Tail": (0.20 * standing, 0.06 * math.sin(2.4 * t), 0.13 * weight * math.sin(math.tau * phase)),
            "Wing.L": (0.08 * attention, 0.07 * math.sin(3.2 * t), 0.03 * weight),
            "Wing.R": (0.08 * attention, -0.07 * math.sin(3.2 * t), -0.03 * weight),
        }.items():
            bone = arm.pose.bones[name]
            bone.rotation_mode = "XYZ"
            bone.rotation_euler = angles
            bone.keyframe_insert("rotation_euler", frame=frame)
        body = arm.pose.bones["Body"]
        basis = body.bone.matrix_local.to_3x3()
        bob = 0.108 * standing + 0.017 * math.cos(math.tau * phase * 2) * weight + 0.006 * math.sin(t * 4)
        body.location = basis.inverted() @ Vector((0, 0, bob))
        body.rotation_mode = "QUATERNION"
        lean = Matrix.Rotation(0.30 * standing, 3, "X")
        body.rotation_quaternion = (basis.inverted() @ lean @ basis).to_quaternion()
        body.keyframe_insert("location", frame=frame)
        body.keyframe_insert("rotation_quaternion", frame=frame)
        for limb, side, offset in (("Hind", "L", 0), ("Front", "L", 0.25),
                                   ("Hind", "R", 0.5), ("Front", "R", 0.75)):
            ctrl = arm.pose.bones[f"{limb}.IK.{side}"]
            cycle = (phase + offset) % 1.0
            swing = max(0, (cycle - stance) / (1 - stance))
            forward = stride * (0.5 * stance - cycle + smooth(0, 1, swing))
            lift = 0.14 * max(0, math.sin(math.pi * swing)) ** 1.45
            stance_offset = standing * (0.107 if limb == "Front" else -0.065)
            target = Vector((0, -forward * weight - stance_offset, lift * weight))
            ctrl.location = ctrl.bone.matrix_local.to_3x3().inverted() @ target
            ctrl.keyframe_insert("location", frame=frame)
    arm.animation_data.action.name = "Rune Stone Approach · planted quadruped steps"


def card(name, width, height, texture, alpha=False):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(-width/2, -height/2, 0), (width/2, -height/2, 0),
                      (width/2, height/2, 0), (-width/2, height/2, 0)], [], [(0, 1, 2, 3)])
    uv = mesh.uv_layers.new()
    for i, value in enumerate(((0, 0), (1, 0), (1, 1), (0, 1))):
        uv.data[i].uv = value
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    emission = nodes.new("ShaderNodeEmission")
    tex = nodes.new("ShaderNodeTexImage")
    tex.image = texture
    links.new(tex.outputs["Color"], emission.inputs["Color"])
    if alpha:
        mix = nodes.new("ShaderNodeMixShader")
        transparent = nodes.new("ShaderNodeBsdfTransparent")
        links.new(tex.outputs["Alpha"], mix.inputs[0])
        links.new(transparent.outputs[0], mix.inputs[1])
        links.new(emission.outputs[0], mix.inputs[2])
        links.new(mix.outputs[0], output.inputs["Surface"])
    else:
        links.new(emission.outputs[0], output.inputs["Surface"])
    mesh.materials.append(material)
    return obj


def set_stage(scene, arm, background, stone):
    camera_data = bpy.data.cameras.new("Clearing camera")
    camera = bpy.data.objects.new("Clearing camera", camera_data)
    bpy.context.collection.objects.link(camera)
    camera.location = (1.8, -7.0, 2.65)
    camera.rotation_euler = (Vector((0.15, 0, 1.04)) - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera_data.type = "ORTHO"
    camera_data.ortho_scale = 7.80
    scene.camera = camera
    backdrop = bpy.data.images.load(str(background.resolve()))
    backdrop.pack()
    plate = card("Painted clearing", 7.84, 7.84 * 9 / 16, backdrop)
    plate.parent = camera
    plate.location.z = -24.0
    rune = bpy.data.images.load(str(stone.resolve()))
    rune.pack()
    prop = card("Rune Stone · painted prop", 1.53, 1.83, rune, alpha=True)
    prop.location = (2.05, -0.09, 0.915)
    prop.rotation_euler = camera.rotation_euler
    shade = contact_shadow()
    shade.parent = arm
    shade.location.z = 0.009

    def area(name, location, target, power, color, size):
        data = bpy.data.lights.new(name, type="AREA")
        obj = bpy.data.objects.new(name, data)
        bpy.context.collection.objects.link(obj)
        obj.location = location
        obj.rotation_euler = (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()
        data.energy, data.color, data.shape, data.size = power, color, "DISK", size

    area("Warm clearing key", (1, -4, 5), (0, 0, 0.9), 475, (1, 0.79, 0.60), 4.4)
    area("Forest fill", (-4, -3, 2.5), (0, 0, 0.9), 275, (0.59, 0.75, 1.0), 4.5)
    area("Sunlit rim", (2.0, 3.6, 3.7), (0, 0, 1.15), 565, (1.0, 0.62, 0.28), 3.0)


def frame_camera(scene):
    lens = scene.camera.data
    for frame, scale, shift in ((1, 7.80, 0), (121, 7.80, 0), (122, 6.30, 0.105), (192, 6.07, 0.115)):
        lens.ortho_scale = scale
        lens.shift_x = shift
        lens.keyframe_insert("ortho_scale", frame=frame)
        lens.keyframe_insert("shift_x", frame=frame)


def contact_shadow():
    image = bpy.data.images.new("Soft ground contact", 96, 96, alpha=True)
    u = np.linspace(-1, 1, 96)
    x, y = np.meshgrid(u, u)
    mask = np.maximum(0, 1 - (x**2 + y**2)) ** 3
    rgba = np.empty((96, 96, 4), dtype=np.float32)
    rgba[:, :, :3] = (0.085, 0.049, 0.031)
    rgba[:, :, 3] = mask * 0.48
    image.pixels.foreach_set(rgba.ravel())
    image.pack()
    return card("Soft foot contact", 1.15, 1.95, image, alpha=True)


def main():
    args = arguments()
    if args.out.exists():
        raise FileExistsError(args.out)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_EEVEE"
    scene.eevee.taa_render_samples = 12
    scene.render.resolution_x = 960
    scene.render.resolution_y = 540
    scene.render.resolution_percentage = 100
    scene.render.fps = FPS
    scene.render.image_settings.file_format = "PNG"
    scene.frame_end = FRAMES
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    dragon = print_mesh(args.source)
    arm = rig(dragon)
    animate(arm)
    mark_character_asset(scene, arm, dragon)
    set_stage(scene, arm, args.background, args.stone)
    frame_camera(scene)
    scene.timeline_markers.new("Ember approaches", frame=19)
    scene.timeline_markers.new("Ember examines the empty socket", frame=124)
    scene.frame_set(102)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(args.out.resolve()), compress=True)


if __name__ == "__main__":
    main()
