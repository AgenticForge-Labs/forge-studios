"""Replace the painted clearing with an editable 3D woodland in Blender 5.3."""

import argparse
import math
import random
import sys
from itertools import pairwise
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector, noise

STONE_X = 2.27
STONE_Y = 0.0
PATH_WIDTH = 0.92


def arguments():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    return parser.parse_args(sys.argv[sys.argv.index("--") + 1:])


def rgb(hex_color):
    channels = [int(hex_color[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return tuple(c / 12.92 if c < 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)


def material(name, colors, scale=5.0, bump=0.02, roughness=0.86, grain=None):
    result = bpy.data.materials.new(name)
    result.diffuse_color = (*rgb(colors[len(colors) // 2]), 1)
    result.use_nodes = True
    nodes, links = result.node_tree.nodes, result.node_tree.links
    shader = nodes.get("Principled BSDF")
    shader.inputs["Roughness"].default_value = roughness
    coordinates = nodes.new("ShaderNodeTexCoord")
    texture_space = coordinates.outputs["Object"]
    if grain:
        stretch = nodes.new("ShaderNodeVectorMath")
        stretch.operation = "MULTIPLY"
        stretch.inputs[1].default_value = grain
        links.new(texture_space, stretch.inputs[0])
        texture_space = stretch.outputs["Vector"]
    broad = nodes.new("ShaderNodeTexNoise")
    broad.inputs["Scale"].default_value = scale
    broad.inputs["Detail"].default_value = 3
    ramp = nodes.new("ShaderNodeValToRGB")
    links.new(texture_space, broad.inputs["Vector"])
    links.new(broad.outputs["Fac"], ramp.inputs[0])
    for index, color in enumerate(colors):
        position = 0.23 + 0.57 * index / (len(colors) - 1)
        stops = ramp.color_ramp.elements
        element = stops[0] if index == 0 else stops[-1] if index == len(colors) - 1 else stops.new(position)
        element.position = position
        element.color = (*rgb(color), 1)
    links.new(ramp.outputs["Color"], shader.inputs["Base Color"])
    if bump:
        fine = nodes.new("ShaderNodeTexNoise")
        fine.inputs["Scale"].default_value = scale * 9
        fine.inputs["Detail"].default_value = 2
        links.new(texture_space, fine.inputs["Vector"])
        detail = nodes.new("ShaderNodeBump")
        detail.inputs["Strength"].default_value = 0.28
        detail.inputs["Distance"].default_value = bump
        links.new(fine.outputs["Fac"], detail.inputs["Height"])
        links.new(detail.outputs["Normal"], shader.inputs["Normal"])
    return result


class MeshBatch:
    """Collect similar scenery in meshes while retaining material variation."""

    def __init__(self):
        self.vertices = []
        self.faces = []
        self.slots = []

    def add(self, vertices, faces, slot):
        offset = len(self.vertices)
        self.vertices.extend(vertices)
        self.faces.extend(tuple(offset + point for point in face) for face in faces)
        self.slots.extend([slot] * len(faces))

    def object(self, name, collection, materials, smooth=True):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(self.vertices, [], self.faces)
        mesh.update()
        obj = bpy.data.objects.new(name, mesh)
        collection.objects.link(obj)
        for value in materials:
            mesh.materials.append(value)
        mesh.polygons.foreach_set("material_index", self.slots)
        if smooth:
            mesh.polygons.foreach_set("use_smooth", [True] * len(self.faces))
        return obj


def collection(name, scene):
    result = bpy.data.collections.new(name)
    scene.collection.children.link(result)
    return result


def terrain_height(x, y):
    # Ember's four feet remain on the same flat world-space trail.
    off_path = max(0.0, min(1.0, (abs(y) - 0.62) / 1.7))
    roll = noise.fractal(Vector((x * 0.16, y * 0.21, 8.52)), 0.65, 2.0, 3)
    return off_path * (0.17 + smooth_hill(y) + 0.54 * roll)


def smooth_hill(y):
    return 0.65 * (0.5 + 0.5 * math.sin(0.38 * y)) * max(0.0, min(1.0, (y - 2.8) / 8.0))


def ground(set_collection, earth):
    width, height, spacing = 131, 113, 0.32
    batch = MeshBatch()
    points = []
    for j in range(height):
        y = -10 + j * spacing
        for i in range(width):
            x = -21 + i * spacing
            points.append((x, y, terrain_height(x, y) - 0.009))
    batch.vertices.extend(points)
    for j in range(height - 1):
        for i in range(width - 1):
            first = j * width + i
            batch.faces.append((first, first + 1, first + 1 + width, first + width))
            batch.slots.append(0)
    terrain = batch.object("Uneven clearing · flat walking lane", set_collection, [earth])
    path = terrain.data.attributes.new("moss_at_edge", "FLOAT", "POINT")
    values = []
    for x, y, _ in points:
        edge = PATH_WIDTH + 0.21 * math.sin(1.30 * x) + 0.105 * math.sin(2.94 * x + 1.43 * y)
        mix = max(0.0, min(1.0, (abs(y + 0.08) - edge + 0.21) / 0.69))
        values.append(mix * mix * (3 - 2 * mix))
    path.data.foreach_set("value", values)
    return terrain


def tint_forest_floor(earth, moss_colors):
    nodes, links = earth.node_tree.nodes, earth.node_tree.links
    soil = nodes.get("Color Ramp")
    noise_socket = soil.inputs[0].links[0].from_socket
    moss = nodes.new("ShaderNodeValToRGB")
    links.new(noise_socket, moss.inputs[0])
    for color, position in zip(moss_colors, [0.19, 0.50, 0.79], strict=True):
        stops = moss.color_ramp.elements
        item = stops[0] if position < 0.2 else stops[-1] if position > 0.7 else stops.new(position)
        item.position = position
        item.color = (*rgb(color), 1)
    mask = nodes.new("ShaderNodeAttribute")
    mask.attribute_name = "moss_at_edge"
    mix = nodes.new("ShaderNodeMixRGB")
    links.new(mask.outputs["Fac"], mix.inputs[0])
    links.new(soil.outputs["Color"], mix.inputs[1])
    links.new(moss.outputs["Color"], mix.inputs[2])
    links.new(mix.outputs[0], nodes.get("Principled BSDF").inputs["Base Color"])


def tube(batch, points, radii, slot, sides=8, phase=0.0):
    verts = []
    for index, (point, radius) in enumerate(zip(points, radii, strict=True)):
        axis = points[min(index + 1, len(points) - 1)] - points[max(0, index - 1)]
        u = axis.cross(Vector((0, 1, 0))).normalized()
        v = axis.normalized().cross(u).normalized()
        for side in range(sides):
            angle = math.tau * side / sides
            ridge = 1 + 0.13 * math.sin(3 * angle + phase) + 0.06 * math.cos(5 * angle - phase)
            verts.append(point + radius * ridge * (u * math.cos(angle) + v * math.sin(angle)))
    faces = [tuple(reversed(range(sides)))]
    for ring in range(len(points) - 1):
        for side in range(sides):
            a = ring * sides + side
            b = ring * sides + (side + 1) % sides
            faces.append((a, b, b + sides, a + sides))
    faces.append(tuple(range(len(verts) - sides, len(verts))))
    batch.add(verts, faces, slot)


def rounded_volume(batch, center, radii, slot, seed=0.0, rows=6, sides=11):
    """Irregular closed foliage or fieldstone volume, with no camera-facing surfaces."""
    top = center + Vector((0, 0, radii[2]))
    bottom = center - Vector((0, 0, radii[2]))
    verts = [bottom]
    for ring in range(1, rows):
        latitude = -math.pi / 2 + math.pi * ring / rows
        for index in range(sides):
            angle = math.tau * index / sides + 0.09 * math.sin(ring + seed)
            radial = 1 + 0.15 * math.sin(angle * 3 + seed + ring * 0.64) + 0.07 * math.cos(angle * 5 - seed)
            verts.append(center + Vector((
                radii[0] * math.cos(latitude) * math.cos(angle) * radial,
                radii[1] * math.cos(latitude) * math.sin(angle) * radial,
                radii[2] * math.sin(latitude) * radial,
            )))
    verts.append(top)
    faces = []
    for index in range(sides):
        following = (index + 1) % sides
        faces.append((0, 1 + following, 1 + index))
        for ring in range(rows - 2):
            a, b = 1 + ring * sides + index, 1 + ring * sides + following
            faces.append((a, b, b + sides, a + sides))
        start = 1 + (rows - 2) * sides
        faces.append((start + index, start + following, len(verts) - 1))
    batch.add(verts, faces, slot)


def tree(bark, crowns, x, y, height, width, rng, slot):
    root = Vector((x, y, terrain_height(x, y) - 0.10))
    sway = Vector((rng.uniform(-0.55, 0.55), rng.uniform(-0.40, 0.40), 0))
    top = root + sway + Vector((0, 0, height))
    bend = root + sway * 0.68 + Vector((0, 0, height * 0.57))
    tube(bark, [root, root.lerp(bend, 0.2), bend, top],
         [width * 1.4, width, width * 0.72, width * 0.19], slot, 11, x)
    for index in range(4):
        angle = index * 1.74 + rng.uniform(-0.4, 0.4)
        direction = Vector((math.cos(angle), math.sin(angle), 0.0))
        base = root.lerp(bend, 0.18)
        tip = root + direction * width * rng.uniform(1.65, 2.9)
        tip.z = terrain_height(tip.x, tip.y) - 0.025
        tube(bark, [base, base.lerp(tip, 0.65), tip], [width * 0.41, width * 0.27, width * 0.05],
             slot, 6, angle)
    for index in range(5):
        angle = index * 2.36 + rng.uniform(-0.3, 0.3)
        direction = Vector((math.cos(angle), math.sin(angle), 0))
        start = bend.lerp(top, 0.18 + index * 0.12)
        branch = start + direction * (height * rng.uniform(0.16, 0.28)) + Vector((0, 0, height * 0.17))
        tube(bark, [start, start.lerp(branch, 0.61) + Vector((0, 0, -0.15)), branch],
             [width * 0.43, width * 0.21, width * 0.048], slot, 7, angle)
        for clump in range(3):
            center = branch + direction * (clump * 0.44) + Vector((0, 0, rng.uniform(-0.35, 0.26)))
            radius = rng.uniform(0.68, 1.10) * height / 6.8
            rounded_volume(crowns, center, (radius * 1.25, radius, radius * 0.43),
                           (slot + clump + index) % 4, angle + clump)
    rounded_volume(crowns, top, (height * 0.24, height * 0.21, height * 0.075), slot, x)


def forest(set_collection, bark_materials, crowns_materials, rng):
    bark, crowns = MeshBatch(), MeshBatch()
    locations = [
        (-4.5, -1.02, 8.2, 0.62), (4.50, 0.76, 8.8, 0.53),
        (-2.93, 2.41, 8.2, 0.37), (-0.17, 3.14, 8.4, 0.47), (2.08, 3.2, 9.8, 0.50),
        (4.78, 3.95, 8.0, 0.41), (-5.81, 3.04, 10.0, 0.48),
    ]
    for band in range(6):
        for column in range(15):
            x = -15 + 2.38 * column + rng.uniform(-0.68, 0.68)
            y = 5.45 + band * 2.62 + rng.uniform(-0.78, 0.78)
            locations.append((x, y, rng.uniform(6.6, 11.8), rng.uniform(0.18, 0.54)))
    for index, (x, y, h, w) in enumerate(locations):
        tree(bark, crowns, x, y, h, w, rng, index % 3)
    for idx, (trunk_x, trunk_y, branch_x, branch_y, height, width) in enumerate([
        (-2.93, 2.41, -0.92, 2.83, 3.18, 0.125),
        (2.08, 3.20, 0.34, 3.82, 3.63, 0.129),
        (4.78, 3.95, 2.45, 4.25, 3.35, 0.135),
        (-5.81, 3.04, -3.75, 3.33, 3.51, 0.111),
    ]):
        base = Vector((trunk_x, trunk_y, height - 0.76))
        end = Vector((branch_x, branch_y, height))
        tube(bark, [base, base.lerp(end, 0.54) + Vector((0, 0, -0.12)), end],
             [width, width * 0.54, width * 0.07], idx % 3, 8, idx)
        for leaf in range(5):
            center = base.lerp(end, 0.55 + 0.125 * leaf)
            center += Vector((rng.uniform(-0.23, 0.39), rng.uniform(-0.18, 0.35), rng.uniform(0, 0.25)))
            rounded_volume(crowns, center, (0.47, 0.35, 0.16), (idx + leaf) % 4, leaf * 1.2)

    bark.object("Cedars · trunks, roots and limbs", set_collection, bark_materials)
    crowns.object("Cedars · sculpted crowns", set_collection, crowns_materials)


def fern(batch, base, size, rng, phase):
    for frond in range(6):
        angle = phase + frond * 1.07 + rng.uniform(-0.20, 0.20)
        direction = Vector((math.cos(angle), math.sin(angle), 0))
        lateral = Vector((-direction.y, direction.x, 0))
        length = size * rng.uniform(0.73, 1.19)
        points = []
        for i in range(8):
            u = i / 7
            point = base + direction * (length * u)
            point.z += length * (0.68 * math.sin(u * 1.64) + 0.055)
            points.append(point)
        tube(batch, points, [length * (0.013 - i * 0.0014) for i in range(8)], 1, 5)
        for i in range(1, 8):
            point = points[i]
            u = i / 8
            leaflet = length * (0.232 * math.sin(u * math.pi) + 0.03) * (1.08 - 0.55 * u)
            for side in (-1, 1):
                tip = point + lateral * leaflet * side + direction * leaflet * 0.42 + Vector((0, 0, leaflet * 0.11))
                mid = point.lerp(tip, 0.58)
                ridge = mid + Vector((0, 0, leaflet * 0.17))
                blade = (point, mid - direction * leaflet * 0.23, tip, mid + direction * leaflet * 0.25, ridge)
                batch.add(blade, [(0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4)], (frond + i) % 3)


def undergrowth(set_collection, leaf_materials, stones, rng):
    plants, gravel, shrubs = MeshBatch(), MeshBatch(), MeshBatch()
    for i in range(470):
        x = rng.uniform(-13, 14)
        y = rng.uniform(-4.6, 13.0)
        if abs(y) < 1.07 or (abs(x - STONE_X) < 0.9 and abs(y) < 1.30):
            continue
        root = Vector((x, y, terrain_height(x, y) - 0.035))
        if i % 4 == 0 or (abs(y) < 2.7 and i % 3 == 0):
            fern(plants, root, rng.uniform(0.19, 0.61), rng, rng.random() * math.tau)
        else:
            for j in range(5):
                angle, h = rng.uniform(0, math.tau), rng.uniform(0.095, 0.34)
                d = Vector((math.cos(angle), math.sin(angle), 0))
                normal = Vector((-d.y, d.x, 0))
                elbow = root + d * (h * 0.16) + Vector((0, 0, h * 0.59))
                tip = root + d * h * 0.64 + Vector((0, 0, h))
                vertices = (root - normal * 0.014, root + normal * 0.014, elbow + normal * 0.012, tip,
                            elbow - normal * 0.012, elbow + Vector((0.0, 0.0, 0.010)))
                plants.add(vertices, [(0, 1, 5), (1, 2, 5), (2, 3, 5), (3, 4, 5), (4, 0, 5)], (i + j) % 3)
    for i in range(225):
        x, y = rng.uniform(-10, 11), rng.uniform(-4.8, 9.0)
        path = abs(y) < 0.92
        radius = rng.uniform(0.018, 0.064) if path else rng.uniform(0.06, 0.42)
        if path and -3.8 < x < 2.0 and rng.random() < 0.72:
            continue
        if -4.1 < x < 1.9 and -2.7 < y < -0.84:
            radius *= 0.39
        center = Vector((x, y, terrain_height(x, y) - 0.01))
        rounded_volume(gravel, center, (radius * 1.27, radius, radius * 0.62), i % 3, i, 4, 8)
    for x, y, radius in ((-2.40, 1.44, 0.55), (-1.54, 1.68, 0.24), (3.21, 0.46, 0.35),
                         (2.72, 1.03, 0.47), (-3.72, -1.75, 0.28), (4.07, 1.37, 0.56)):
        rounded_volume(gravel, Vector((x, y, terrain_height(x, y))), (radius, radius * 0.76, radius * 0.72),
                       1, x * 5, 6)
    for i in range(114):
        x, y = rng.uniform(-12.7, 13.3), rng.uniform(2.4, 14.2)
        if i < 17:
            x = -7.2 + i * 0.74 + rng.uniform(-0.24, 0.24)
            y = rng.uniform(1.34, 2.03)
        radius = rng.uniform(0.23, 0.81)
        for cluster in range(5):
            offset = Vector((rng.uniform(-0.78, 0.78), rng.uniform(-0.63, 0.63), rng.uniform(0.24, 0.57))) * radius
            center = Vector((x, y, terrain_height(x, y))) + offset
            rounded_volume(shrubs, center, (radius * 0.62, radius * 0.47, radius * 0.48),
                           (i + cluster) % 3, i * 0.67 + cluster, 5, 8)
    for x, y, size in ((-2.7, 1.38, 0.72), (-0.93, 1.65, 0.63), (1.09, 1.42, 0.70),
                       (2.75, 1.1, 0.74), (-3.18, -1.1, 0.64), (4.27, -1.1, 0.8)):
        fern(plants, Vector((x, y, terrain_height(x, y) - 0.017)), size, rng, 0.75 * x)
    shrubs.object("Rounded understory shrubs", set_collection, leaf_materials)

    plants.object("Woodland ferns and grasses", set_collection, leaf_materials)
    gravel.object("Fieldstones and path gravel", set_collection, stones)


def smoother(lo, hi, value):
    t = max(0.0, min(1.0, (value - lo) / (hi - lo)))
    return t * t * (3 - 2 * t)


def rune_grooves(x, z):
    if not (-0.30 < x < 0.30 and 0.62 < z < 1.46):
        return 0.0
    point = Vector((x, z))
    distance = 1.0
    for first, last in FLAME_ARCS:
        span = last - first
        weight = max(0.0, min(1.0, (point - first).dot(span) / span.length_squared))
        distance = min(distance, (point - (first + span * weight)).length)
    line_depth = 0.033 * (1.0 - smoother(0.009, 0.025, distance))
    socket_distance = (point - Vector((0, 0.825))).length
    socket_depth = 0.099 * (1.0 - smoother(0.091, 0.142, socket_distance))
    return max(line_depth, socket_depth)


FLAME = [
    (-0.035, 0.659), (-0.194, 0.743), (-0.244, 0.940), (-0.152, 1.103), (-0.121, 1.010),
    (-0.043, 1.141), (-0.059, 1.282), (0.023, 1.414), (0.040, 1.213), (0.126, 1.085),
    (0.172, 1.173), (0.234, 1.004), (0.224, 0.822), (0.108, 0.685),
]
FLAME_ARCS = [
    (Vector(FLAME[index]), Vector(FLAME[(index + 1) % len(FLAME)]))
    for index in range(len(FLAME))
]


def stone_width(z):
    # A wider foot, a taper toward the upper shoulder, and an asymmetric crown.
    profile = [(0, -0.45, 0.46), (0.72, -0.49, 0.52), (1.27, -0.44, 0.46),
               (1.54, -0.33, 0.38), (1.73, -0.17, 0.25), (1.79, -0.075, 0.135)]
    for (lower, left, right), (upper, next_left, next_right) in pairwise(profile):
        if z <= upper:
            mix = smoother(lower, upper, z)
            return left + (next_left - left) * mix, right + (next_right - right) * mix
    return profile[-1][1:]


def rune_stone(prop_collection, granite, cut_stone):
    # The front surface's vertices form the cut itself. A closed back and
    # connecting sides give the prop its full depth for arbitrary camera views.
    rows, columns = 144, 85
    vertices, depth = [], []
    for row in range(rows):
        z = 1.79 * row / (rows - 1)
        left, right = stone_width(z)
        for column in range(columns):
            u = column / (columns - 1)
            x = left + (right - left) * u
            shoulder = 0.08 * smoother(0.73, 1.0, abs(u * 2 - 1))
            top_roll = 0.07 * smoother(1.51, 1.8, z)
            rough = noise.fractal(Vector((x * 9.1, 1.2, z * 8.7)), 0.72, 2.0, 3) * 0.027
            carving = rune_grooves(x, z)
            vertices.append((x, -0.263 + shoulder + top_roll + rough + carving, z))
            depth.append(carving)
    count = len(vertices)
    vertices.extend((x * 1.06 + 0.03, 0.275 + 0.08 * math.sin(3 * z + x * 4), z * 0.965)
                    for x, _, z in vertices[:count])
    faces, slots = [], []
    for row in range(rows - 1):
        for column in range(columns - 1):
            a = row * columns + column
            quad = (a, a + columns, a + columns + 1, a + 1)
            faces.append(quad)
            slots.append(int(sum(depth[index] for index in quad) / 4 > 0.018))
            faces.append(tuple(index + count for index in reversed(quad)))
            slots.append(0)
    perimeter = (
        list(range(columns))
        + [row * columns + columns - 1 for row in range(1, rows)]
        + list(range(count - 2, count - columns - 1, -1))
        + [row * columns for row in range(rows - 2, 0, -1)]
    )
    for a, b in zip(perimeter, perimeter[1:] + perimeter[:1], strict=True):
        faces.append((a, b, b + count, a + count))
        slots.append(0)
    batch = MeshBatch()
    batch.vertices, batch.faces, batch.slots = vertices, faces, slots
    stone = batch.object("Rune Stone · incised solid", prop_collection, [granite, cut_stone])
    solid = bmesh.new()
    solid.from_mesh(stone.data)
    bmesh.ops.recalc_face_normals(solid, faces=solid.faces)
    if not all(edge.is_manifold for edge in solid.edges):
        solid.free()
        raise RuntimeError("Rune Stone must be a closed mesh")
    solid.to_mesh(stone.data)
    solid.free()
    stone.location = (STONE_X, STONE_Y, -0.005)
    stone.rotation_euler.z = math.radians(2.5)
    stone["state"] = "dormant; empty recessed socket"


def area(collection, name, location, target, power, color, size):
    data = bpy.data.lights.new(name, type="AREA")
    light = bpy.data.objects.new(name, data)
    collection.objects.link(light)
    light.location = location
    light.rotation_euler = (Vector(target) - light.location).to_track_quat("-Z", "Y").to_euler()
    data.energy, data.color, data.shape, data.size = power, color, "DISK", size


def tracking_camera(stage_collection, scene):
    lens = bpy.data.cameras.new("Forest cinema lens")
    camera = bpy.data.objects.new("Forest cinema camera", lens)
    stage_collection.objects.link(camera)
    scene.camera = camera
    for frame, origin, target, focal in (
        (1, (1.03, -8.0, 2.38), (-0.12, 0.12, 0.92), 35),
        (121, (1.62, -7.78, 2.41), (0.36, 0.12, 0.91), 36),
        (122, (3.04, -5.83, 2.62), (1.12, -0.02, 0.99), 40),
        (192, (3.21, -5.52, 2.64), (1.19, 0.0, 0.99), 41),
    ):
        camera.location = origin
        camera.rotation_euler = (Vector(target) - camera.location).to_track_quat("-Z", "Y").to_euler()
        lens.lens = focal
        camera.keyframe_insert("location", frame=frame)
        camera.keyframe_insert("rotation_euler", frame=frame)
        lens.keyframe_insert("lens", frame=frame)
    scene.timeline_markers.new("Close inspection", frame=122)


def lights(scene, lights_collection):
    world = bpy.data.worlds.new("Woodland daylight")
    world.use_nodes = True
    background = world.node_tree.nodes.get("Background")
    background.inputs["Color"].default_value = (*rgb("93a9ad"), 1)
    background.inputs["Strength"].default_value = 0.50
    scene.world = world
    sun_data = bpy.data.lights.new("Late sunlight", type="SUN")
    sun = bpy.data.objects.new("Late sunlight", sun_data)
    lights_collection.objects.link(sun)
    sun.rotation_euler = Vector((0.52, -0.42, -0.71)).to_track_quat("-Z", "Y").to_euler()
    sun_data.energy = 2.2
    sun_data.angle = 0.085
    sun_data.color = (1.0, 0.83, 0.59)
    area(lights_collection, "Soft front fill", (-1.8, -3.8, 4.3), (0.1, 0, 0.80), 230, (0.73, 0.85, 1), 5.2)
    area(lights_collection, "Canopy bounce", (2.7, 0.8, 5.2), (0.2, 0, 0.9), 420, (1, 0.83, 0.61), 4.3)
    area(lights_collection, "Backlit woodland", (0.8, 6.6, 5.8), (0.0, 7.5, 0.7), 1100, (0.63, 0.81, 0.80), 7.0)
    area(lights_collection, "Warm approach light", (-2.3, -1.8, 4.1), (-0.8, 0, 0.85), 200, (1, 0.74, 0.45), 3.9)
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0, 14, 5.0))
    atmosphere = bpy.context.object
    atmosphere.name = "Distant woodland mist"
    atmosphere.scale = (24, 11.1, 7.0)
    atmosphere.display_type = "WIRE"
    vapor = bpy.data.materials.new("Cool woodland air")
    vapor.use_nodes = True
    nodes = vapor.node_tree.nodes
    scatter = nodes.new("ShaderNodeVolumeScatter")
    scatter.inputs["Density"].default_value = 0.058
    scatter.inputs["Color"].default_value = (0.58, 0.72, 0.66, 1)
    scatter.inputs["Anisotropy"].default_value = 0.14
    output = nodes.get("Material Output")
    for link in list(output.inputs["Surface"].links):
        vapor.node_tree.links.remove(link)
    vapor.node_tree.links.new(scatter.outputs["Volume"], output.inputs["Volume"])
    atmosphere.data.materials.append(vapor)
    for group in list(atmosphere.users_collection):
        group.objects.unlink(atmosphere)
    lights_collection.objects.link(atmosphere)


def main():
    args = arguments()
    if args.out.exists():
        raise FileExistsError(args.out)
    scene = bpy.context.scene
    character = bpy.data.collections["Ember · Print-derived character"]
    for obj in tuple(scene.objects):
        if obj.name not in character.objects:
            bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.orphans_purge(do_recursive=True)
    rng = random.Random(76243)
    set_collection = collection("Woodland · terrain and vegetation", scene)
    prop_collection = collection("Rune Stone · reusable prop", scene)
    stage_collection = collection("Cinematography", scene)

    earth = material("Ochre trail", ["624738", "977452", "b69363"], 4.1, 0.060)
    tint_forest_floor(earth, ["293c30", "4c6240", "7d824c"])
    bark_materials = [material("Cedar bark " + str(i), colors, 4.1, 0.085, grain=(1, 1, 0.14)) for i, colors in enumerate([
        ["2d2f26", "514234", "776045"], ["2d2a22", "594534", "86674a"], ["3d3c2d", "635640", "917655"],
    ])]
    crowns_materials = [material("Canopy " + str(i), colors, 9.1, 0.020) for i, colors in enumerate([
        ["263a26", "48613b", "718046"], ["2d4533", "4c6544", "6e8250"],
        ["414728", "657044", "89975c"], ["354832", "586f40", "9a9957"],
    ])]
    leaf_materials = [material("Understory " + str(i), colors, 7.0, 0.0, 0.67) for i, colors in enumerate([
        ["374d29", "667842", "a0a458"], ["47532e", "7b8850", "b6a967"], ["39492d", "5c753a", "929955"],
    ])]
    fieldstones = [material("Fieldstone " + str(i), colors, 7.0, 0.05) for i, colors in enumerate([
        ["535346", "7a7761", "a7a18a"], ["3a4835", "657354", "93936d"],
        ["594735", "7b6953", "a39071"],
    ])]
    granite = material("Rune Stone · granite", ["555747", "8b8370", "ae9e83", "bfb592"], 5.5, 0.035)
    cut_stone = material("Rune Stone · dark recess", ["3d3c32", "5e5749", "817761"], 6, 0.014)

    ground(set_collection, earth)
    forest(set_collection, bark_materials, crowns_materials, rng)
    undergrowth(set_collection, leaf_materials, fieldstones, rng)
    rune_stone(prop_collection, granite, cut_stone)
    for group in (set_collection, prop_collection):
        group.asset_mark()
    tracking_camera(stage_collection, scene)
    lights(scene, stage_collection)
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
    scene.eevee.taa_render_samples = 10
    scene.frame_set(158)
    for screen in bpy.data.screens:
        for space in (area.spaces.active for area in screen.areas if area.type == "VIEW_3D"):
            space.region_3d.view_perspective = "CAMERA"
    args.out.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(args.out.resolve()), compress=True)


if __name__ == "__main__":
    main()
