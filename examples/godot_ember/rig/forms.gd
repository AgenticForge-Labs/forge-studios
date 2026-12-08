@tool
extends RefCounted
## Small mesh-building primitives shared by the dragon and the clearing.

static func material(color: Color, roughness := 0.9, metallic := 0.0) -> StandardMaterial3D:
	var result := StandardMaterial3D.new()
	result.albedo_color = color
	result.roughness = roughness
	result.metallic = metallic
	return result


static func mesh_instance(parent: Node3D, mesh: Mesh, mat: Material) -> MeshInstance3D:
	var part := MeshInstance3D.new()
	part.mesh = mesh
	part.material_override = mat
	parent.add_child(part)
	return part


static func ellipsoid(parent: Node3D, center: Vector3, radii: Vector3, mat: Material, segments := 20) -> MeshInstance3D:
	var mesh := SphereMesh.new()
	mesh.radius = 1.0
	mesh.height = 2.0
	mesh.radial_segments = segments
	mesh.rings = maxi(5, roundi(segments * 0.6))
	var part := mesh_instance(parent, mesh, mat)
	part.position = center
	part.scale = radii
	return part


static func tube(parent: Node3D, from: Vector3, to: Vector3, base: float, tip: float, mat: Material, sides := 12) -> MeshInstance3D:
	var mesh := CylinderMesh.new()
	mesh.bottom_radius = base
	mesh.top_radius = tip
	mesh.height = 1.0
	mesh.radial_segments = sides
	mesh.rings = 1
	var part := mesh_instance(parent, mesh, mat)
	aim_tube(part, from, to)
	return part


static func aim_tube(part: MeshInstance3D, from: Vector3, to: Vector3) -> void:
	var axis := to - from
	part.position = (from + to) * 0.5
	# CylinderMesh is one unit high along Y.
	var rotation := Quaternion(Vector3.UP, axis.normalized())
	part.basis = Basis(rotation)
	part.scale = Vector3(1.0, axis.length(), 1.0)
