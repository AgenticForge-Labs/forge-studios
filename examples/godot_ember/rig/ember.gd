@tool
extends Node3D
## Procedural quadruped. Local +X is forward, Y is up, and the floor is local Y=0.
## Advance travel by the root's forward displacement (in meters) to plant stance feet.

const Forms = preload("res://rig/forms.gd")

const STRIDE := 0.96
const STANCE := 0.62
const PAW_Y := 0.068

class Leg:
	var hip: Vector3
	var foot_home: Vector3
	var phase: float
	var upper_length: float
	var lower_length: float
	var bend: float
	var thigh: MeshInstance3D
	var knee: MeshInstance3D
	var shin: MeshInstance3D
	var paw: Node3D

var _skin := Forms.material(Color("#bf2927"), 0.64)
var _snout := Forms.material(Color("#d3372e"), 0.68)
var _shaded_skin := Forms.material(Color("#9b2224"), 0.76)
var _spike := Forms.material(Color("#ab2529"), 0.68)
var _ivory := Forms.material(Color("#edd9b3"), 0.8)
var _silver := Forms.material(Color("#adb9c5"), 0.29, 0.43)
var _iris := Forms.material(Color("#241714"), 0.32)
var _white := Forms.material(Color("#fff3db"), 0.35)
var _ruby := Forms.material(Color("#dd1726"), 0.22)
var _wing_material := Forms.material(Color("#eab187"), 0.75)
var _body := Node3D.new()
var _head := Node3D.new()
var _legs: Array[Leg] = []
var _wings: Array[Node3D] = []
var _tail_spine: Array[MeshInstance3D] = []
var _tail_joints: Array[MeshInstance3D] = []
var _eye_parts: Array[Node3D] = []
var _head_rest := Vector3(0.62, 1.14, 0.0)


func _ready() -> void:
	_body.name = "Body"
	add_child(_body)
	_build_body()
	_build_head()
	_build_wings()
	_build_tail()
	_build_legs()
	pose_at(0.0, 0.0, 0.0)


func pose_at(travel: float, time_seconds: float, walk_weight := 1.0, attention := 0.0) -> void:
	var phase := travel / STRIDE
	var bob := 0.026 * walk_weight * cos(TAU * phase * 2.0)
	bob += (1.0 - walk_weight) * 0.009 * sin(time_seconds * 3.1)
	_body.position.y = bob
	_body.rotation.x = 0.046 * walk_weight * sin(TAU * phase)
	_head.position = _head_rest + Vector3(0.078, -0.032, 0.0) * attention
	_head.rotation.z = 0.035 * attention - 0.044 * walk_weight * cos(TAU * phase * 2.0 + 0.6)
	_head.rotation.y = 0.33 * attention
	var blink_phase := fposmod(time_seconds + 1.6, 3.7)
	var openness := 1.0 - 0.96 * maxf(0.0, 1.0 - absf(blink_phase - 3.47) / 0.10)
	for part in _eye_parts:
		part.scale.y = openness
	for index in range(_wings.size()):
		var side := -1.0 if index == 0 else 1.0
		_wings[index].rotation.x = side * (0.05 * sin(time_seconds * 2.8) + 0.06 * walk_weight * sin(TAU * phase))
	for leg in _legs:
		_pose_leg(leg, fposmod(phase + leg.phase, 1.0), walk_weight)
	_pose_tail(phase, time_seconds, walk_weight)


func paw_positions() -> Array[Vector3]:
	var positions: Array[Vector3] = []
	for leg in _legs:
		positions.append(leg.paw.global_position)
	return positions


func _build_body() -> void:
	Forms.ellipsoid(_body, Vector3(-0.10, 0.76, 0), Vector3(0.68, 0.38, 0.37), _skin)
	Forms.ellipsoid(_body, Vector3(-0.45, 0.75, 0), Vector3(0.37, 0.36, 0.34), _skin)
	Forms.ellipsoid(_body, Vector3(0.36, 0.87, 0), Vector3(0.34, 0.43, 0.32), _skin)
	Forms.ellipsoid(_body, Vector3(0.46, 0.97, 0), Vector3(0.24, 0.34, 0.26), _skin)
	for index in range(4):
		var y := 0.63 + index * 0.106
		var x := 0.555 + index * 0.024
		Forms.ellipsoid(_body, Vector3(x, y, 0.0), Vector3(0.13, 0.072, 0.24), _ivory)
	var collar := TorusMesh.new()
	collar.inner_radius = 0.219
	collar.outer_radius = 0.259
	var band := Forms.mesh_instance(_body, collar, _silver)
	band.position = Vector3(0.493, 1.074, 0)
	band.rotation.z = -0.20
	Forms.ellipsoid(_body, Vector3(0.744, 0.988, 0), Vector3(0.060, 0.113, 0.091), _silver)
	Forms.ellipsoid(_body, Vector3(0.784, 0.985, 0), Vector3(0.037, 0.079, 0.058), _ruby)


func _build_head() -> void:
	_head.name = "Head"
	_body.add_child(_head)
	_head.position = _head_rest
	Forms.ellipsoid(_head, Vector3(0.13, 0.195, 0), Vector3(0.389, 0.343, 0.330), _skin)
	Forms.ellipsoid(_head, Vector3(0.37, 0.08, 0), Vector3(0.278, 0.155, 0.239), _snout)
	Forms.ellipsoid(_head, Vector3(0.34, 0.018, 0), Vector3(0.236, 0.090, 0.187), _skin)
	for side: float in [-1.0, 1.0]:
		var horn_base := Vector3(-0.013, 0.440, side * 0.202)
		var horn_tip := Vector3(-0.205, 0.841, side * 0.280)
		Forms.tube(_head, horn_base, horn_tip, 0.099, 0.007, _silver, 18)
		Forms.ellipsoid(_head, horn_base, Vector3(0.106, 0.081, 0.106), _silver)
		for scale_index in range(2):
			var x := -0.135 - 0.044 * scale_index
			var y := 0.248 - 0.119 * scale_index
			Forms.tube(_head, Vector3(x, y, side * 0.171),
				Vector3(x - 0.219, y + 0.13, side * 0.289), 0.109, 0.008, _spike)
		Forms.ellipsoid(_head, Vector3(0.550, 0.154, side * 0.124), Vector3(0.037, 0.020, 0.032), _shaded_skin)
		_build_eye(side)
	for index in range(2):
		Forms.ellipsoid(_head, Vector3(0.375 - 0.087 * index, 0.424 + 0.061 * index, 0),
			Vector3(0.047, 0.054, 0.057), _ivory)


func _build_eye(side: float) -> void:
	var eye := Node3D.new()
	_head.add_child(eye)
	eye.position = Vector3(0.286, 0.253, side * 0.253)
	eye.rotation.y = side * 0.52
	_eye_parts.append(eye)
	Forms.ellipsoid(eye, Vector3.ZERO, Vector3(0.142, 0.151, 0.069), _shaded_skin)
	Forms.ellipsoid(eye, Vector3(0.006, 0, side * 0.023), Vector3(0.116, 0.131, 0.064), _white)
	Forms.ellipsoid(eye, Vector3(0.037, -0.008, side * 0.073), Vector3(0.080, 0.101, 0.033), _iris)
	Forms.ellipsoid(eye, Vector3(0.026, 0.041, side * 0.105), Vector3(0.033, 0.038, 0.013), _white)
	Forms.ellipsoid(eye, Vector3(0.069, -0.046, side * 0.095), Vector3(0.012, 0.014, 0.010), _white)


func _build_wings() -> void:
	_wing_material.cull_mode = BaseMaterial3D.CULL_DISABLED
	for side: float in [-1.0, 1.0]:
		var wing := Node3D.new()
		_body.add_child(wing)
		wing.position = Vector3(-0.04, 0.99, side * 0.232)
		_wings.append(wing)
		var apex := Vector3(-0.30, 0.49, side * 0.36)
		var outer := Vector3(-0.74, 0.16, side * 0.53)
		var indent := Vector3(-0.50, 0.21, side * 0.375)
		var bottom := Vector3(-0.51, -0.045, side * 0.39)
		var inner := Vector3(-0.26, 0.056, side * 0.255)
		var panel := SurfaceTool.new()
		panel.begin(Mesh.PRIMITIVE_TRIANGLES)
		for point: Vector3 in [Vector3.ZERO, apex, inner, inner, apex, indent, indent, apex, outer, inner, indent, bottom]:
			panel.add_vertex(point)
		panel.generate_normals()
		Forms.mesh_instance(wing, panel.commit(), _wing_material)
		Forms.tube(wing, Vector3.ZERO, apex, 0.059, 0.035, _skin)
		Forms.tube(wing, apex, outer, 0.038, 0.010, _skin)
		Forms.tube(wing, apex, bottom, 0.032, 0.010, _skin)
		Forms.ellipsoid(wing, apex, Vector3(0.047, 0.048, 0.045), _skin)


func _build_tail() -> void:
	for index in range(8):
		var radius := _tail_radius(index)
		_tail_joints.append(Forms.ellipsoid(_body, Vector3.ZERO, Vector3.ONE * radius, _skin))
		_tail_spine.append(Forms.tube(_body, Vector3.ZERO, Vector3.LEFT, radius, _tail_radius(index + 1), _skin))


func _tail_radius(index: int) -> float:
	return lerpf(0.198, 0.016, float(index) / 8.0)


func _pose_tail(phase: float, seconds: float, weight: float) -> void:
	var previous := Vector3(-0.58, 0.77, 0)
	for index in range(_tail_spine.size()):
		var fraction := float(index + 1) / _tail_spine.size()
		var side_motion := sin(seconds * 2.3 - fraction * 1.8) * (0.1 + weight * 0.06)
		side_motion += weight * 0.065 * sin(TAU * phase - fraction * 1.8)
		var point := Vector3(-0.58 - 1.04 * fraction, 0.77 - 0.32 * sin(PI * fraction) + 0.08 * fraction,
			side_motion * fraction)
		_tail_joints[index].position = previous
		Forms.aim_tube(_tail_spine[index], previous, point)
		previous = point


func _build_legs() -> void:
	for side: float in [1.0, -1.0]:
		for front: bool in [false, true]:
			var leg := Leg.new()
			leg.hip = Vector3(0.39 if front else -0.51, 0.706 if front else 0.652, side * 0.245)
			leg.foot_home = Vector3(0.44 if front else -0.53, PAW_Y, side * 0.245)
			leg.phase = (0.25 if front else 0.0) + (0.5 if side < 0.0 else 0.0)
			leg.upper_length = 0.365
			leg.lower_length = 0.373
			leg.bend = -1.0 if front else 1.0
			var mat := _skin if side > 0.0 else _shaded_skin
			leg.thigh = Forms.ellipsoid(self, Vector3.ZERO, Vector3.ONE, mat)
			leg.knee = Forms.ellipsoid(self, Vector3.ZERO, Vector3(0.100, 0.114, 0.109), mat)
			leg.shin = Forms.ellipsoid(self, Vector3.ZERO, Vector3.ONE, mat)
			leg.paw = Node3D.new()
			leg.paw.name = ("Front" if front else "Hind") + ("NearPaw" if side > 0.0 else "FarPaw")
			add_child(leg.paw)
			Forms.ellipsoid(leg.paw, Vector3(0.055, 0.009, 0), Vector3(0.155, 0.074, 0.111), mat)
			for toe_index in range(3):
				var toe_z := (toe_index - 1) * 0.068
				var toe_x := 0.161 + (0.014 if toe_index == 1 else 0.0)
				Forms.ellipsoid(leg.paw, Vector3(toe_x, -0.010, toe_z), Vector3(0.063, 0.048, 0.036), mat)
				Forms.ellipsoid(leg.paw, Vector3(toe_x + 0.042, -0.019, toe_z), Vector3(0.032, 0.030, 0.023), _silver)
			_legs.append(leg)


func _pose_leg(leg: Leg, phase: float, weight: float) -> void:
	var swing_progress := maxf(0.0, (phase - STANCE) / (1.0 - STANCE))
	var forward := STRIDE * (STANCE * 0.5 - phase + smoothstep(0.0, 1.0, swing_progress))
	var lift := 0.198 * pow(maxf(sin(PI * swing_progress), 0.0), 1.4)
	var paw := leg.foot_home + Vector3(forward, lift, 0.0) * weight
	var hip := _body.transform * leg.hip
	# Solve a two-link knee in the forward-up plane. End effector stays on the
	# authored floor during stance rather than inheriting the body's bob.
	var displacement := Vector2(paw.x - hip.x, paw.y - hip.y)
	var direction := displacement.normalized()
	var length := clampf(displacement.length(), 0.015, leg.upper_length + leg.lower_length - 0.001)
	var projection := (leg.upper_length ** 2 - leg.lower_length ** 2 + length ** 2) / (2.0 * length)
	var flex := sqrt(maxf(leg.upper_length ** 2 - projection ** 2, 0.0))
	var offset := direction * projection + Vector2(-direction.y, direction.x) * flex * leg.bend
	var knee := hip + Vector3(offset.x, offset.y, (paw.z - hip.z) * 0.48)
	leg.knee.position = knee
	_pose_segment(leg.thigh, hip, knee, 0.140, 0.125)
	_pose_segment(leg.shin, knee, paw, 0.106, 0.098)
	leg.paw.position = paw
	leg.paw.rotation.z = -0.23 * weight * sin(PI * swing_progress)


func _pose_segment(mesh: MeshInstance3D, from: Vector3, to: Vector3, radius_x: float, radius_z: float) -> void:
	var delta := to - from
	mesh.position = (to + from) * 0.5
	mesh.basis = Basis(Quaternion(Vector3.UP, delta.normalized()))
	mesh.scale = Vector3(radius_x, 0.12 + delta.length() * 0.52, radius_z)
