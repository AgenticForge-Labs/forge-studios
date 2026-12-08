"""Stage the current Awakening production package in the print-derived 3D set.

Besides the ``.blend``, the build writes ``<out>.render.json``: the shot frame
ranges and provenance that ``forge-studios render-import`` uses to register the
render as per-shot clip candidates in the EpisodePackage.
"""

import argparse
import hashlib
import json
import math
import random
import sys
from itertools import chain, pairwise
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_clearing_3d import (
    FLAME,
    MeshBatch,
    area,
    collection,
    fern,
    material,
    rgb,
    rounded_volume,
    smoother,
    terrain_height,
    tree,
    tube,
)

# Set from --fps in main(); shot timing is authored in seconds.
FPS = 24
FORGE = -14.0
ALTAR_TOP = 1.12
STAIRS_TOP = 0.52
LIMBS = (("Hind", "L", 0), ("Front", "L", 0.25), ("Hind", "R", 0.5), ("Front", "R", 0.75))
SHOT_IDS = (
    "awakening", "jump_down", "return_to_stones", "forge_exploration", "path_question",
    "rune_stone_investigation", "missing_stone_realization", "rune_stone_activation",
    "forge_reactivation", "final_reaction",
)


def args():
    parser = argparse.ArgumentParser()
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--audio", type=Path)
    parser.add_argument("--lipsync", type=Path,
                        help="cue sheet from mix_episode.py, default <audio>.lipsync.json when present")
    parser.add_argument("--fps", type=int, default=24)
    parser.add_argument("--resolution", default="1920x1080")
    parser.add_argument("--samples", type=int, default=32)
    parser.add_argument("--preview", action="store_true",
                        help="fast draft: 960x540, 8 samples, no ray tracing or motion blur")
    return parser.parse_args(sys.argv[sys.argv.index("--") + 1:])


def sec(seconds):
    """Convert authored seconds to whole frames at the build frame rate."""
    return round(seconds * FPS)


def interpolate(keys, t):
    for (start, value), (end, following) in pairwise(keys):
        if t <= end:
            p = smoother(start, end, t)
            return value * (1 - p) + following * p
    return keys[-1][1]


def vector_keys(*keys):
    return tuple((t, Vector(value)) for t, value in keys)


def radial_block(batch, center, inner, outer, start, end, bottom, top, slot, rng):
    points = []
    sections = max(3, math.ceil((end - start) * 9))
    for i in range(sections + 1):
        angle = start + (end - start) * i / sections
        u, v = math.cos(angle), math.sin(angle)
        for radius, z in ((outer, bottom), (outer, top), (inner, top), (inner, bottom)):
            r = radius + rng.uniform(-0.026, 0.026)
            points.append((center[0] + r * u, center[1] + r * v, z + rng.uniform(-0.011, 0.011)))
    faces = [(3, 2, 1, 0)]
    for i in range(sections):
        for j in range(4):
            a, b = 4 * i + j, 4 * i + (j + 1) % 4
            faces.append((a, b, b + 4, a + 4))
    faces.append(tuple(range(sections * 4, sections * 4 + 4)))
    batch.add(points, faces, slot)


def bevel(obj, width):
    modifier = obj.modifiers.new("Worn edges", "BEVEL")
    modifier.width = width
    modifier.segments = 2
    normal = obj.modifiers.new("Stone face normals", "WEIGHTED_NORMAL")
    normal.keep_sharp = True


def glow_material(name):
    result = bpy.data.materials.new(name)
    result.use_nodes = True
    surface = result.node_tree.nodes.get("Principled BSDF")
    surface.inputs["Base Color"].default_value = (*rgb("302b24"), 1)
    surface.inputs["Emission Color"].default_value = (*rgb("ff9b43"), 1)
    surface.inputs["Roughness"].default_value = 0.95
    return result, surface.inputs["Emission Strength"]


def line(batch, points, width, slot=0):
    for a, b in pairwise(points):
        tangent = b - a
        if tangent.length > 0.0001:
            lateral = tangent.cross(Vector((0, 0, 1)))
            if lateral.length < 0.01:
                lateral = tangent.cross(Vector((1, 0, 0)))
            lateral = lateral.normalized() * width
            batch.add((a - lateral, a + lateral, b + lateral, b - lateral), [(0, 1, 2, 3)], slot)


def make_forge(scene):
    group = collection("Fire Forge · reusable open stone ring", scene)
    group.asset_mark()
    rng = random.Random(786)
    gray = [
        material("Weathered stone " + str(i), colors, 4.1, 0.027)
        for i, colors in enumerate((
            ("4e4943", "777064", "a39a88"), ("53524c", "847e6e", "a99c85"),
            ("494b43", "727664", "919680"), ("595047", "888173", "b2a38e"),
        ))
    ]
    stone, floor, altar = MeshBatch(), MeshBatch(), MeshBatch()
    center = (FORGE, 0)
    for j in range(3):
        radius = 3.85 - j * 0.31
        for i in range(24):
            a, b = math.tau * i / 24, math.tau * (i + 1) / 24
            radial_block(floor, center, 0.023, radius, a + 0.004, b - 0.004,
                         (-0.11, 0.13, 0.31)[j], (0.15, 0.33, STAIRS_TOP)[j], i % 4, rng)
    # Segmented plinth and broad top on which Ember wakes.
    for i in range(12):
        a, b = math.tau * i / 12, math.tau * (i + 1) / 12
        radial_block(altar, center, 0.07, 0.66, a + 0.018, b - 0.018, 0.50, 0.98, i % 4, rng)
        radial_block(altar, center, 0.016, 1.31, a + 0.004, b - 0.004, 0.91, ALTAR_TOP, (i + 1) % 4, rng)
    signal, altar_power = glow_material("Dormant cuts · altar")
    channels, floor_power = glow_material("Dormant cuts · pavement")
    bands = [glow_material(f"Dormant cuts · monolith {i + 1}") for i in range(9)]
    cuts = MeshBatch()
    for radius in (0.34, 0.82, 1.16):
        line(cuts, [Vector((FORGE + radius * math.cos(i * math.tau / 72),
                          radius * math.sin(i * math.tau / 72), ALTAR_TOP + 0.013))
                    for i in range(73)], 0.014)
    cuts.object("Altar channels", group, [signal], smooth=False)

    routes, glyphs = MeshBatch(), MeshBatch()
    for i, angle_deg in enumerate((31, 62, 99, 138, 177, 213, 248, 282, 321)):
        angle = math.radians(angle_deg)
        out = Vector((math.cos(angle), math.sin(angle), 0))
        right = Vector((-out.y, out.x, 0))
        base = Vector((FORGE, 0, STAIRS_TOP - 0.05)) + out * rng.uniform(2.85, 3.18)
        height = rng.uniform(3.6, 5.25)
        width = rng.uniform(0.42, 0.59)
        lean = -rng.uniform(0.25, 0.83)
        rings = []
        for z, radius in ((0, 1.0), (height * 0.13, 1.0), (height * 0.73, 0.63),
                          (height * 0.92, 0.45), (height, 0.17)):
            rings.append([base + out * (d * radius * 0.41 + lean * z / height)
                          + right * (s * radius * width) + Vector((0, 0, z + rng.uniform(-0.10, 0.10)))
                          for s, d in ((-1, -1), (1, -1), (1.08, 1), (-1.05, 1))])
        faces = [(3, 2, 1, 0), (16, 17, 18, 19)]
        for ring in range(4):
            for k in range(4):
                a, b = ring * 4 + k, ring * 4 + (k + 1) % 4
                faces.append((a, b, b + 4, a + 4))
        stone.add(list(chain.from_iterable(rings)), faces, i % 4)
        line(routes, [Vector((FORGE, 0, STAIRS_TOP + 0.015)) + out * 1.34,
                      Vector((FORGE, 0, STAIRS_TOP + 0.015)) + out * 2.86], 0.014)
        # Inset silhouettes sit against the inward-facing slab surfaces.
        for z_bias in (0.86, 1.56):
            points = []
            for x, z in FLAME:
                height_on_face = z_bias + (z - 0.825) * 0.58
                fraction = max(0, (height_on_face / height - 0.13) / 0.60)
                face = -0.429 + 0.155 * fraction + lean * height_on_face / height
                points.append(base + out * face + right * (x * 0.47) + Vector((0, 0, height_on_face)))
            # Use small tapered tubes because the glyphs lie on a vertical surface.
            tube(glyphs, points[:-1], [0.011] * (len(points) - 1), i, sides=5, phase=0.15)
            tube(glyphs, [points[-2], points[0]], [0.011, 0.011], i, sides=5, phase=0.15)
    routes.object("Radial pavement channels", group, [channels], smooth=False)
    glyphs.object("Monolith flame incisions", group, [mat for mat, _ in bands])
    for batch, name in ((stone, "Nine inward-leaning monoliths"), (floor, "Three tiers and broad southern stair"),
                        (altar, "Raised circular altar")):
        bevel(batch.object(name, group, gray, smooth=False), 0.034)
    return group, altar_power, floor_power, [strength for _, strength in bands]


def route_woodland(scene):
    group = collection("Southern trail · woodland edges", scene)
    group.asset_mark()
    rng = random.Random(114)
    bark, crowns, shrubs, plants = (MeshBatch() for _ in range(4))
    bark_mats = [bpy.data.materials[f"Cedar bark {i}"] for i in range(3)]
    leaf_mats = [bpy.data.materials[f"Understory {i}"] for i in range(3)]
    canopy_mats = [bpy.data.materials[f"Canopy {i}"] for i in range(4)]
    for x, y in [
        (-24.5, -1.6), (-24, 2.5), (-22.8, -4.3), (-23, 4.7), (-21, -5.5), (-21, 5.7), (-17.8, 6.9), (-14, 6.4), (-12, 6.4), (-10.3, 4.4),
        (-8.4, 2.4), (-5.2, 2.25), (-1.5, 2.2), (-4.9, -3.2),
        (-7.9, -2.9), (-10.6, -3.3), (-12.7, -6.2), (-17, -6.4),
        (-19.4, -4.4), (-17.2, 8.5), (-11.7, 9.1), (-9.5, -7.3), (-7.2, -8.8),
    ]:
        tree(bark, crowns, x, y, rng.uniform(6.5, 9.5), rng.uniform(0.30, 0.58), rng, rng.randrange(3))
    for i in range(125):
        x, y = rng.uniform(-20.6, -3.5), rng.choice((-1, 1)) * rng.uniform(1.4, 7.6)
        if math.hypot(x - FORGE, y) < 4.05:
            continue
        center = Vector((x, y, terrain_height(x, y)))
        size = rng.uniform(0.19, 0.55)
        if i % 3:
            for j in range(4):
                pos = center + Vector((rng.uniform(-0.4, 0.4), rng.uniform(-0.4, 0.4), size * 0.45))
                rounded_volume(shrubs, pos, (size, size * 0.85, size * 0.72), (i + j) % 3, i)
        else:
            fern(plants, center, size, rng, i * 1.7)
    bark.object("Route trees and roots", group, bark_mats)
    crowns.object("Route crowns", group, canopy_mats)
    shrubs.object("Route shrubs", group, leaf_mats)
    plants.object("Route ferns", group, leaf_mats)


SCALE = 0.70
# Locations are in the connected set. X increases southward toward the clearing.
BLOCKING = (
    ((0, (-14.36, 0, ALTAR_TOP)), (1, (-14.20, 0, ALTAR_TOP))),
    ((0, (-14.20, 0, ALTAR_TOP)), (.30, (-13.57, 0, ALTAR_TOP)), (.43, (-13.38, 0, ALTAR_TOP)),
     (.52, (-12.99, 0, 1.21)), (.64, (-12.48, 0, STAIRS_TOP)), (1, (-12.26, 0, STAIRS_TOP))),
    ((0, (-12.26, 0, STAIRS_TOP)), (.34, (-10.20, 0, 0.15)), (.49, (-10.20, 0, .15)),
     (.56, (-10.29, .06, .15)), (1, (-11.97, .21, STAIRS_TOP))),
    ((0, (-11.97, .21, STAIRS_TOP)), (.48, (-13.18, 1.71, STAIRS_TOP)),
     (1, (-13.18, 1.71, STAIRS_TOP))),
    ((0, (-12.74, .16, STAIRS_TOP)), (.42, (-12.74, .16, STAIRS_TOP)),
     (1, (-9.48, 0, 0))),
    ((0, (-2.34, -.21, 0)), (.14, (-2.34, -.21, 0)), (.62, (1.15, -.12, 0)),
     (1, (1.15, -.12, 0))),
    ((0, (1.15, -.12, 0)), (1, (1.18, -.12, 0))),
    ((0, (1.18, -.12, 0)), (.58, (1.31, -.12, 0)), (1, (1.18, -.12, 0))),
    ((0, (1.18, -.12, 0)), (1, (1.18, -.12, 0))),
    ((0, (-2.17, -.03, 0)), (.67, (-2.17, -.03, 0)), (.81, (-2.48, -.03, 0)),
     (1, (-2.48, -.03, 0))),
)
HEADINGS = (
    ((0, .03), (1, .03)), ((0, .03), (1, 0)),
    ((0, 0), (.40, 0), (.56, math.pi), (1, math.pi)),
    ((0, 1.94), (.45, 1.77), (.65, 1.70), (1, 1.70)), ((0, 0), (1, 0)),
    ((0, 0), (1, .04)), ((0, .04), (1, .04)), ((0, .04), (1, .04)),
    ((0, 0), (1, 0)), ((0, math.pi), (1, math.pi)),
)

# Camera location, aim and focal length at the first and last frames.
CAMERAS = (
    (((-7.4, -.72, 3.57), (-14.0, 0, 2.16), 35), ((-7.4, -.72, 3.57), (-14.0, 0, 2.16), 35)),
    (((-10.01, -1.32, 2.76), (-13.15, .0, 1.98), 26), ((-9.45, -1.25, 2.55), (-12.87, .02, 1.40), 27)),
    (((-15.4, 1.34, 2.7), (-10.99, 0, .60), 30), ((-15.1, 1.54, 2.5), (-11.15, 0, .65), 31)),
    (((-14.12, -.74, 2.80), (-12.40, .99, 1.25), 26), ((-14.82, .92, 2.25), (-13.20, 1.97, 1.29), 28)),
    (((-15.4, -.14, 2.7), (-9.75, 0, .7), 27), ((-12.03, -.16, 2.13), (-6.7, 0, .42), 28)),
    (((-.58, -6.55, 2.42), (.30, -.05, 1.03), 39), ((-.42, -6.40, 2.42), (.31, -.05, 1.03), 39)),
    (((1.70, -3.40, 1.86), (1.68, -.05, .86), 45), ((1.56, -2.99, 1.69), (1.69, -.04, .89), 46)),
    (((1.58, -3.39, 1.96), (1.73, -.09, .91), 43), ((1.42, -3.05, 1.70), (1.77, -.09, .90), 45)),
    (((-8.55, -.30, 3.18), (-14, 0, 1.71), 40), ((-6.10, -.40, 5.30), (-14, 0, 2.02), 29)),
    (((.68, .80, 1.71), (-11.0, -.28, .58), 30), ((.26, .72, 1.62), (-11.00, -.31, .55), 30)),
)

HEAD_POSE = (
    ((0, .86), (.26, .74), (.45, -.16), (.69, -.28), (1, -.14)),
    ((0, -.14), (.38, .10), (.52, -.23), (.65, .15), (1, .04)),
    ((0, .04), (.32, .10), (.41, -.22), (.58, -.14), (1, .03)),
    ((0, .06), (.47, -.06), (.70, -.30), (1, -.28)),
    ((0, -.07), (.20, -.25), (.42, -.23), (.62, .12), (1, .11)),
    ((0, .05), (.58, .14), (.77, .30), (1, .16)),
    ((0, .16), (.22, .28), (.49, .67), (.64, .47), (.83, -.23), (1, -.17)),
    ((0, -.17), (.31, .47), (.48, .29), (.63, .22), (.84, -.19), (1, -.18)),
    ((0, 0), (1, 0)),
    ((0, .02), (.36, -.24), (.7, -.28), (1, -.14)),
)


def stair_height(x, y):
    radius = math.hypot(x - FORGE, y)
    if radius < 3.23:
        return STAIRS_TOP
    if radius < 3.54:
        return .33
    if radius < 3.85:
        return .15
    return 0


# Mouth line on the front of the snout, in the print mesh's local space
# (-Y is forward, +Z is up). The print has no modeled mouth; canon Ember has a
# gently smiling line across the snout.
MOUTH_Z = 1.16
JAW_HINGE = Vector((0, -.62, 1.165))
JAW_ANGLE = .14


def jaw_weight(co):
    below = 1 - smoother(1.115, MOUTH_Z, co.z)
    forward = 1 - smoother(-.70, -.55, co.y)
    lateral = 1 - smoother(.18, .28, abs(co.x))
    return below * forward * lateral * smoother(.93, 1.0, co.z)


def jaw_open(co, amount=1.0):
    """Rotate chin geometry around a hinge behind the mouth."""
    weight = jaw_weight(co) * amount
    if weight <= 0:
        return co.copy()
    return JAW_HINGE + Matrix.Rotation(JAW_ANGLE * weight, 3, "X") @ (co - JAW_HINGE)


def make_shape_keys(dragon):
    dragon.shape_key_add(name="Basis")
    blink = dragon.shape_key_add(name="Blink")
    jaw = dragon.shape_key_add(name="Jaw open")
    for vertex in dragon.data.vertices:
        x, y, z = vertex.co
        # Compress the dark eye and adjoining sclera along its vertical axis.
        eye = smoother(.062, .13, abs(x)) * (1 - smoother(.29, .37, abs(x)))
        eye *= (1 - smoother(-.66, -.62, y)) * smoother(-.86, -.79, y)
        eye *= smoother(1.20, 1.27, z) * (1 - smoother(1.46, 1.56, z))
        blink.data[vertex.index].co.z -= (z - 1.37) * .93 * eye
        jaw.data[vertex.index].co = jaw_open(vertex.co)
    return blink, jaw


# Mouth outlines: full width, opening height, and corner lift.
MOUTH_SHAPES = {
    "Basis": (.22, 0, 1.0),
    "Open": (.18, .055, .5),
    "Wide": (.25, .016, 1.3),
    "Round": (.10, .045, 0),
}


def make_mouth(dragon, arm, group):
    """Build a dark mouth that conforms to the snout and follows the head.

    Each viseme is projected onto the print surface, and the lower lip of the
    open shape follows the same jaw rotation as the body's "Jaw open" key.
    """
    columns, rows = 25, 4

    def surface(x, z):
        hit, location, normal, _ = dragon.ray_cast(Vector((x, -3, z)), Vector((0, 1, 0)))
        if not hit:
            raise RuntimeError(f"mouth projection missed the snout at x={x:.3f}, z={z:.3f}")
        return location + normal * .007

    def outline(width, height, smile, jaw):
        points = []
        for row in range(rows):
            v = row / (rows - 1)
            for column in range(columns):
                u = 2 * column / (columns - 1) - 1
                curve = math.sqrt(max(0, 1 - u * u))
                upper = MOUTH_Z + .02 * smile * u * u + .3 * height * curve
                lower = upper - (.008 + height) * curve
                point = surface(u * width / 2, upper + (lower - upper) * v)
                points.append(jaw_open(point) if jaw else point)
        return points

    faces = [(r * columns + c, r * columns + c + 1, (r + 1) * columns + c + 1, (r + 1) * columns + c)
             for r in range(rows - 1) for c in range(columns - 1)]
    mesh = bpy.data.meshes.new("Ember mouth")
    mesh.from_pydata(outline(*MOUTH_SHAPES["Basis"], False), [], faces)
    interior = bpy.data.materials.new("Ember · mouth interior")
    interior.use_nodes = True
    shader = interior.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = (*rgb("3d0c0e"), 1)
    shader.inputs["Roughness"].default_value = .55
    interior.diffuse_color = (*rgb("3d0c0e"), 1)
    mesh.materials.append(interior)
    for polygon in mesh.polygons:
        polygon.use_smooth = True
    mouth = bpy.data.objects.new("Ember · mouth", mesh)
    group.objects.link(mouth)
    # Share the print surface's local frame and head deformation.
    mouth.parent = arm
    mouth.matrix_parent_inverse = dragon.matrix_parent_inverse.copy()
    mouth.matrix_basis = dragon.matrix_basis.copy()
    # Copy skin weights from the nearest print vertex so the mouth deforms
    # exactly like the snout it sits on (it blends Head and Body).
    from mathutils.kdtree import KDTree

    tree = KDTree(len(dragon.data.vertices))
    for vertex in dragon.data.vertices:
        tree.insert(vertex.co, vertex.index)
    tree.balance()
    names = {group.index: group.name for group in dragon.vertex_groups}
    groups = {}
    for vertex in mesh.vertices:
        _, nearest, _ = tree.find(vertex.co)
        for element in dragon.data.vertices[nearest].groups:
            name = names[element.group]
            if name not in groups:
                groups[name] = mouth.vertex_groups.new(name=name)
            groups[name].add([vertex.index], element.weight, "REPLACE")
    deform = mouth.modifiers.new("Ember skeletal deformation", "ARMATURE")
    deform.object = arm
    # Match the print surface's dual-quaternion skinning, or the mouth sinks
    # into the snout whenever the head pitches.
    deform.use_deform_preserve_volume = dragon.modifiers["Ember skeletal deformation"].use_deform_preserve_volume
    keys = {"Basis": mouth.shape_key_add(name="Basis")}
    for name, (width, height, smile) in MOUTH_SHAPES.items():
        if name == "Basis":
            continue
        keys[name] = mouth.shape_key_add(name=name, from_mix=False)
        for vertex, point in zip(keys[name].data, outline(width, height, smile, name == "Open"), strict=True):
            vertex.co = point
    return mouth, keys


class Lipsync:
    """Mouth channels measured from the mixed dialogue by mix_episode.py."""

    CHANNELS = ("open", "wide", "round", "accent")

    def __init__(self, path=None, audio=None):
        self.lines = {}
        self.sha256 = None
        if path is None:
            return
        raw = path.read_bytes()
        data = json.loads(raw)
        if data.get("kind") != "forge_studios_lipsync":
            raise ValueError(f"{path} is not a Forge Studios lip-sync cue sheet")
        if audio is not None and hashlib.sha256(audio.read_bytes()).hexdigest() != data["soundtrack_sha256"]:
            raise ValueError("lip-sync cues were measured from a different soundtrack")
        unknown = {line["shot_id"] for line in data["lines"]} - set(SHOT_IDS)
        if unknown:
            raise ValueError(f"lip-sync cues name unknown shots: {sorted(unknown)}")
        self.rate = data["rate_hz"]
        self.sha256 = hashlib.sha256(raw).hexdigest()
        for line in data["lines"]:
            self.lines.setdefault(line["shot_id"], []).append(line)

    def sample(self, shot_id, seconds):
        for line in self.lines.get(shot_id, ()):
            position = (seconds - line["start_seconds"]) * self.rate
            count = len(line["open"])
            if 0 <= position < count - 1:
                i = int(position)
                p = position - i
                values = {name: line[name][i] * (1 - p) + line[name][i + 1] * p for name in self.CHANNELS}
                # Onsets are brief; widen them so a frame sample cannot miss one.
                reach = max(1, round(self.rate / FPS))
                values["accent"] = max(line["accent"][max(0, i - reach): i + reach + 1])
                return values
        return dict.fromkeys(self.CHANNELS, 0.0)


def pose(arm, keys, lips, index, t, duration, frame, socket_center):
    blink, jaw, mouth = keys
    speech = lips.sample(SHOT_IDS[index], t * duration)
    position = interpolate(vector_keys(*BLOCKING[index]), t)
    heading = interpolate(HEADINGS[index], t)
    on_stairs = index in (2, 4)
    if index == 4 and t < .42:
        position.z = STAIRS_TOP
    arm.location = position
    arm.rotation_euler.z = heading + math.pi / 2
    arm.keyframe_insert("location", frame=frame)
    arm.keyframe_insert("rotation_euler", frame=frame)
    start = Vector(BLOCKING[index][0][1])
    travelled = (position.xy - start.xy).length
    if index == 2 and t > .51:
        travelled = 2.06 + abs(position.x + 10.20)
    phase = travelled / .40
    windows = {1: (0, .32), 2: (0, 1), 3: (0, .51), 4: (.42, 1), 5: (.14, .64), 9: (.67, .81)}
    gait_start, gait_end = windows.get(index, (2, 3))
    gait = smoother(gait_start, gait_start + .07, t) * (1 - smoother(gait_end - .08, gait_end, t))
    if index == 2:
        gait *= 1 - .85 * smoother(.31, .37, t) * (1 - smoother(.54, .63, t))
    curl = (1 - .52 * smoother(.15, .50, t)) if index == 0 else (.48 * (1 - smoother(0, .27, t)) if index == 1 else 0)
    jump = smoother(.42, .51, t) * (1 - smoother(.54, .66, t)) if index == 1 else 0
    compress = smoother(.61, .65, t) * (1 - smoother(.65, .75, t)) if index == 1 else 0
    study = smoother(.59, .78, t) if index == 5 else 0
    side_look = (
        interpolate(((0, .14), (.42, -.28), (.64, .29), (1, -.23)), t) if index == 0
        else (.28 * smoother(.81, .92, t) if index == 9 else 0)
    )
    paw = smoother(.70, .78, t) * (1 - smoother(.86, .96, t)) if index == 5 else 0
    clutch = smoother(.12, .34, t) * (1 - smoother(.45, .65, t)) if index == 7 else 0
    press = smoother(.43, .65, t) * (1 - smoother(.73, .88, t)) if index == 7 else 0
    for name, angles in {
        # Small dips on stressed syllables keep dialogue readable even when the
        # camera sees Ember from behind.
        "Head": (interpolate(HEAD_POSE[index], t) + .032 * gait * math.cos(math.tau * phase)
                 + .07 * speech["accent"] + .03 * speech["open"],
                 .13 * study, side_look),
        "Tail": (.12 + .20 * gait, .065 * math.sin(t * 7), .17 * gait * math.sin(math.tau * phase) + .38 * curl),
        "Wing.L": (.055 * math.sin(t * 10) + .20 * jump, .03 + .22 * curl, .06 * gait),
        "Wing.R": (.055 * math.sin(t * 10) + .20 * jump, -.03 - .22 * curl, -.06 * gait),
    }.items():
        bone = arm.pose.bones[name]
        bone.rotation_mode = "XYZ"
        bone.rotation_euler = angles
        bone.keyframe_insert("rotation_euler", frame=frame)
    body = arm.pose.bones["Body"]
    basis = body.bone.matrix_local.to_3x3()
    bob = .10 - .29 * curl - .13 * compress + .025 * gait * math.cos(math.tau * phase * 2)
    bob += .006 * math.sin(t * 22) - .05 * press
    body.location = basis.inverted() @ Vector((0, -.047 * press, bob))
    body.rotation_mode = "QUATERNION"
    lean = Matrix.Rotation(.255 + .26 * curl - .23 * jump + .12 * press, 3, "X")
    body.rotation_quaternion = (basis.inverted() @ lean @ basis).to_quaternion()
    body.keyframe_insert("location", frame=frame)
    body.keyframe_insert("rotation_quaternion", frame=frame)

    for limb, side, offset in LIMBS:
        control = arm.pose.bones[f"{limb}.IK.{side}"]
        cycle = (phase + offset) % 1
        swing = max(0, (cycle - .63) / .37)
        forward = (.40 / SCALE) * (.315 - cycle + smoother(0, 1, swing))
        lift = .17 * max(0, math.sin(math.pi * swing)) ** 1.35
        front = limb == "Front"
        reach = (paw * .21 + clutch * .44 + press * .53) if front and side == "R" else 0
        lift_paw = (paw * .32 + clutch * .62 + press * .55) if front and side == "R" else 0
        direction = (math.sin(heading), -math.cos(heading))
        tuck = -.04 * curl if front else .06 * curl
        y = -forward * gait - (.10 if front else -.065) + tuck - reach
        z = lift * gait + jump * (.34 if front else .28) + lift_paw
        if on_stairs:
            offset_x = -(control.bone.head_local.y + y) * SCALE * math.cos(heading)
            offset_y = -(control.bone.head_local.y + y) * SCALE * math.sin(heading)
            offset_x += control.bone.head_local.x * SCALE * direction[0]
            offset_y += control.bone.head_local.x * SCALE * direction[1]
            ground = stair_height(position.x + offset_x, position.y + offset_y)
            z += (ground - position.z) / SCALE
        target = Vector((0, y, z))
        if front and side == "R" and index == 7:
            to_socket = Matrix.Rotation(-heading - math.pi / 2, 3, "Z")
            contact = socket_center + Vector((-.085, -.15, -.018))
            focus = to_socket @ ((contact - position) / SCALE) - control.bone.head_local
            target = target.lerp(focus, .85 * press)
        control.location = control.bone.matrix_local.to_3x3().inverted() @ target
        control.keyframe_insert("location", frame=frame)
    blink.value = 0
    if index == 0:
        blink.value = 1 - smoother(.21, .32, t)
        for middle in (.37, .44, .51):
            blink.value = max(blink.value, 1 - smoother(.012, .037, abs(t - middle)))
    elif index not in (8, 9):
        blink.value = .86 * (1 - smoother(.016, .043, abs(t - .69)))
    blink.keyframe_insert("value", frame=frame)
    opened = speech["open"]
    for key, value in (
        (jaw, .85 * opened),
        (mouth["Open"], opened),
        (mouth["Wide"], speech["wide"] * (1 - .5 * opened)),
        (mouth["Round"], speech["round"] * min(1, 2 * opened)),
    ):
        key.value = value
        key.keyframe_insert("value", frame=frame)


def animate_levels(socket, spans, property_name="default_value"):
    for frame, value in spans:
        setattr(socket, property_name, value)
        socket.keyframe_insert(property_name, frame=frame)


def set_rune(scene, character, arm):
    stone = bpy.data.objects["Rune Stone · incised solid"]
    stone.location.x = 2.39
    stone.rotation_euler.z = math.radians(-55)
    group = stone.users_collection[0]
    boulders = MeshBatch()
    for index, (x, y, rx, ry, rz) in enumerate((
        (1.91, -.10, .24, .40, .12), (2.42, .73, .28, .29, .32),
        (2.77, -.56, .29, .22, .38), (2.18, 1.0, .19, .23, .25),
    )):
        rounded_volume(boulders, Vector((x, y, rz * .43)), (rx, ry, rz), 0, index, 7, 12)
    boulders.object("Low stone and companion markers", group, [stone.data.materials[0]])

    base = stone.data.materials[1].node_tree.nodes.get("Principled BSDF")
    base.inputs["Emission Color"].default_value = (*rgb("ff9b43"), 1)
    strength = base.inputs["Emission Strength"]
    practical = bpy.data.lights.new("Light from seated jewel", type="POINT")
    practical.color = (1, .30, .07)
    practical.shadow_soft_size = .25
    point = bpy.data.objects.new(practical.name, practical)
    group.objects.link(point)
    point.location = (1.98, 0, .84)

    silver = bpy.data.materials["Silver"]
    ruby = bpy.data.materials.new("Ember · detachable red jewel")
    ruby.diffuse_color = (*rgb("ac1716"), 1)
    ruby.use_nodes = True
    surface = ruby.node_tree.nodes.get("Principled BSDF")
    surface.inputs["Base Color"].default_value = ruby.diffuse_color
    surface.inputs["Roughness"].default_value = .23
    surface.inputs["Emission Color"].default_value = (*rgb("ef260c"), 1)

    def sphere(name, materials, grouping, radius):
        bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=12, radius=radius)
        obj = bpy.context.object
        obj.name = name
        for existing in tuple(obj.users_collection):
            existing.objects.unlink(obj)
        grouping.objects.link(obj)
        obj.data.materials.append(materials)
        for p in obj.data.polygons:
            p.use_smooth = True
        return obj

    setting = sphere("Pendant setting · rigged silver", silver, character, 1)
    setting.parent = arm
    setting.parent_type = "BONE"
    setting.parent_bone = "Body"
    basis = arm.data.bones["Body"].matrix_local.copy()
    basis.translation = arm.data.bones["Body"].tail_local
    pendant = basis.inverted() @ Vector((0, -.635, .806))
    setting.location = pendant
    setting.scale = (.102, .053, .099)
    jewel = sphere("Red jewel · pendant to Rune Stone", ruby, group, 1)
    jewel.scale = (.045, .066, .060)
    return strength, practical, jewel, surface.inputs["Emission Strength"], basis


def palette(scene, group):
    area(group, "Fire Forge sky fill", (-11, -4.5, 6.5), (FORGE, 0, 1.4), 760, (.92, .91, 1), 8)
    area(group, "Fire Forge late dawn rim", (-16, 5, 7), (FORGE, 0, 1.3), 1060, (1, .66, .42), 7)
    area(group, "Trail bounce", (-6, -3.5, 5.8), (-5, 0, .8), 420, (.70, .83, 1), 7)
    area(group, "Clearing · warm leaf bounce", (1, 3, 5), (1.2, 0, .65), 390, (1, .80, .50), 4)
    scene.world.node_tree.nodes.get("Background").inputs["Color"].default_value = (*rgb("a6bac3"), 1)
    scene.world.node_tree.nodes.get("Background").inputs["Strength"].default_value = .57


def fcurves(datablock):
    """F-curves of a datablock's assigned layered action (Blender 4.4+)."""
    from bpy_extras.anim_utils import action_get_channelbag_for_slot

    animation = getattr(datablock, "animation_data", None)
    if not animation or not animation.action:
        return ()
    bag = action_get_channelbag_for_slot(animation.action, animation.action_slot)
    return bag.fcurves if bag else ()


def hold_across_cuts(cut_frames):
    """Make every shot's last key constant so nothing interpolates over a cut.

    Without this, sub-frame motion-blur samples would blend the camera and
    character between two unrelated shots.
    """
    for datablock in chain(bpy.data.objects, bpy.data.cameras, bpy.data.shape_keys,
                           bpy.data.materials, bpy.data.lights):
        for curve in fcurves(datablock):
            for key in curve.keyframe_points:
                if round(key.co.x) in cut_frames:
                    key.interpolation = "CONSTANT"


def configure_render(scene, options, camera_data, arm):
    width, height = (int(v) for v in options.resolution.lower().split("x"))
    if options.preview:
        width, height = 960, 540
    if width % 2 or height % 2:
        raise ValueError("render resolution must have even dimensions")
    scene.render.fps = FPS
    scene.render.fps_base = 1
    scene.render.resolution_x, scene.render.resolution_y = width, height
    scene.render.resolution_percentage = 100
    scene.render.image_settings.media_type = "IMAGE"
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.use_file_extension = True
    eevee = scene.eevee
    eevee.taa_render_samples = 8 if options.preview else options.samples
    eevee.use_raytracing = not options.preview
    eevee.use_fast_gi = not options.preview
    eevee.use_shadows = True
    # Sample the shutter forward from each frame; with constant keys at the
    # last frame of every shot, blur never reaches across a cut.
    scene.render.use_motion_blur = not options.preview
    scene.render.motion_blur_position = "START"
    scene.render.motion_blur_shutter = .5
    camera_data.dof.use_dof = not options.preview
    camera_data.dof.focus_object = arm
    camera_data.dof.focus_subtarget = "Head"
    camera_data.dof.aperture_fstop = 4.0
    camera_data.dof.aperture_blades = 7
    return width, height


def main():
    global FPS
    options = args()
    FPS = options.fps
    if not 1 <= FPS <= 120:
        raise ValueError("--fps must be between 1 and 120")
    lipsync_path = options.lipsync
    if lipsync_path is None and options.audio and options.audio.with_suffix(".lipsync.json").is_file():
        lipsync_path = options.audio.with_suffix(".lipsync.json")
    if options.audio and lipsync_path is None:
        raise ValueError("dialogue audio needs its lip-sync cue sheet; pass --lipsync")
    lips = Lipsync(lipsync_path, options.audio)
    manifest_path = options.out.with_suffix(".render.json")
    raw = options.package.read_bytes()
    package = json.loads(raw)
    shots = package["shots"]
    if package["package_version"] != "episode_package" or tuple(s["shot_id"] for s in shots) != SHOT_IDS:
        raise ValueError("Expected the current ten-shot Awakening production package")
    for path in (options.out, manifest_path):
        if path.exists():
            raise FileExistsError(path)
    scene = bpy.context.scene
    scene.name = "Awakening · 3D episode"
    scene["source_package_sha256"] = hashlib.sha256(raw).hexdigest()
    scene["source_episode_id"] = package["episode_id"]
    scene["cut_status"] = "local review candidate"
    scene.timeline_markers.clear()

    art = collection("Episode cinematography and effects", scene)
    old_camera = scene.camera
    bpy.data.objects.remove(old_camera, do_unlink=True)
    camera_data = bpy.data.cameras.new("Episode lens")
    camera = bpy.data.objects.new("Episode camera", camera_data)
    art.objects.link(camera)
    scene.camera = camera
    palette(scene, art)
    character = bpy.data.collections["Ember · Print-derived character"]
    arm, = [obj for obj in character.objects if obj.type == "ARMATURE"]
    dragon, = [obj for obj in character.objects if obj.type == "MESH"]
    arm.animation_data_clear()
    arm.scale = (SCALE,) * 3
    for bone in arm.pose.bones:
        bone.matrix_basis = Matrix.Identity(4)
    blink, jaw = make_shape_keys(dragon)
    _, mouth = make_mouth(dragon, arm, character)
    bpy.data.objects["Uneven clearing · flat walking lane"].scale.x = 1.22
    route_woodland(scene)
    forge_group, altar, routes, glyphs = make_forge(scene)
    forge_group["reference_asset_ids"] = "asset_fire_forge_establishing, asset_fire_forge_altar_view, asset_fire_forge_south_view"
    strength, practical, jewel, ruby, body_rest = set_rune(scene, character, arm)
    stone = bpy.data.objects["Rune Stone · incised solid"]
    socket_center = stone.location + stone.rotation_euler.to_matrix() @ Vector((0, -.190, .825))
    stone.users_collection[0]["reference_asset_ids"] = "asset_rune_stone_establishing, asset_rune_stone_north_outward"
    width, height = configure_render(scene, options, camera_data, arm)

    starts = []
    frame = 1
    for index, shot in enumerate(shots):
        duration = shot["duration_seconds"]
        count = round(duration * FPS)
        if duration <= 0 or not math.isclose(count / FPS, duration):
            raise ValueError(f"Duration for {shot['shot_id']} does not align to {FPS} fps")
        starts.append(frame)
        scene.timeline_markers.new(shot["shot_id"], frame=frame)
        for offset in range(count):
            t = offset / (count - 1)
            pose(arm, (blink, jaw, mouth), lips, index, t, duration, frame + offset, socket_center)
        for offset, (position, target, focal) in zip((0, count - 1), CAMERAS[index], strict=True):
            camera.location = position
            camera.rotation_euler = (Vector(target) - Vector(position)).to_track_quat("-Z", "Y").to_euler()
            camera_data.lens = focal
            camera.keyframe_insert("location", frame=frame + offset)
            camera.keyframe_insert("rotation_euler", frame=frame + offset)
            camera_data.keyframe_insert("lens", frame=frame + offset)
        frame += count

    scene.frame_start, scene.frame_end = 1, frame - 1
    arm.animation_data.action.name = "Awakening · ten-shot Ember performance"
    rune_start = starts[7]
    ignite = rune_start + round(7.5 * .66 * FPS)
    for key, peak in ((strength, 1.7), (ruby, .70)):
        animate_levels(key, ((1, 0), (ignite, 0), (ignite + sec(1.5), peak), (scene.frame_end, peak)))
    animate_levels(practical, ((1, 0), (ignite, 0), (ignite + sec(1.5), 47), (scene.frame_end, 47)), "energy")
    forge_start = starts[8]
    for delay, key, peak in [(0, altar, 3.5), (1.25, routes, 3), *(
            (2.0625 + i * .25, key, 3.2) for i, key in enumerate(glyphs))]:
        animate_levels(key, ((1, 0), (forge_start + sec(delay + .5625), 0),
                             (forge_start + sec(delay + 2.625), peak), (starts[9] + sec(1.4375), peak * 1.30),
                             (scene.frame_end, peak * .86)))
    # The same gem moves from the pendant to the paw and into the modeled socket.
    pickup = rune_start + round(.33 * 7.5 * FPS)
    seating = ignite
    for f in range(1, scene.frame_end + 1):
        if f > seating + 1 and f != scene.frame_end:
            continue
        scene.frame_set(f)
        if f < seating:
            body = arm.pose.bones["Body"]
            posed_tail = body.matrix.copy()
            posed_tail.translation = body.tail
            pendant = arm.matrix_world @ posed_tail @ body_rest.inverted() @ Vector((0, -.688, .806))
            paw = arm.matrix_world @ arm.pose.bones["Front.Paw.R"].tail
            carried = pendant.lerp(paw, smoother(pickup - sec(.125), pickup + sec(.4375), f))
            jewel.location = carried.lerp(socket_center, smoother(seating - sec(.75), seating, f))
        else:
            jewel.location = socket_center
            jewel.scale = (.058, .081, .077)
            jewel.keyframe_insert("scale", frame=f)
        jewel.keyframe_insert("location", frame=f)
    jewel.scale = (.045, .066, .060)
    jewel.keyframe_insert("scale", frame=seating - 1)
    if options.audio:
        strip = scene.sequence_editor_create().strips.new_sound(
            "Dialogue and site ambience", str(options.audio.resolve()), channel=1, frame_start=1,
        )
        strip.sound.pack()
        scene.render.use_sequencer = False
    hold_across_cuts({start - 1 for start in starts[1:]})
    scene.frame_set(starts[0])
    options.out.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(options.out.resolve()), compress=True)
    # Frame ranges are zero-based offsets into the rendered sequence, which
    # starts at scene.frame_start.
    ends = [*starts[1:], scene.frame_end + 1]
    manifest = {
        "kind": "forge_studios_render",
        "engine": "blender",
        "engine_version": bpy.app.version_string,
        "render_engine": scene.render.engine,
        "production_id": package["production_id"],
        "episode_id": package["episode_id"],
        "source_package_sha256": scene["source_package_sha256"],
        "project_file": options.out.name,
        "project_sha256": hashlib.sha256(options.out.read_bytes()).hexdigest(),
        "width": width, "height": height, "fps": FPS,
        "frame_start": scene.frame_start, "total_frames": scene.frame_end - scene.frame_start + 1,
        "samples": scene.eevee.taa_render_samples, "preview": options.preview,
        "soundtrack": {"file": options.audio.name, "sha256": hashlib.sha256(options.audio.read_bytes()).hexdigest()}
        if options.audio else None,
        "lipsync_sha256": lips.sha256,
        "retention": "draft_local",
        "shots": [{"shot_id": shot["shot_id"], "first_frame": start - scene.frame_start, "frames": end - start,
                   "reference_asset_ids": shot.get("reference_asset_ids", [])}
                  for shot, start, end in zip(shots, starts, ends, strict=True)],
    }
    manifest_path.write_text(json.dumps(manifest, indent=1) + "\n")


if __name__ == "__main__":
    main()
