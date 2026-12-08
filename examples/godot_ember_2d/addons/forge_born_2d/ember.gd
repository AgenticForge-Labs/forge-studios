@tool
extends Node2D
## Jointed profile rig. The ground is local y=0 and +x is forward.

const STRIDE := 58.0
const STANCE := 0.63
const INK := Color("#412527")
const BONE := Color("#f7d7a2")
const SILVER := Color("#b6c7c5")
const FAR_GROUND := -7.0

# Each row binds one leg's hip, idle paw, gait offset, and bend direction.
const LEGS := [
	[Vector2(-44, -47), Vector2(-46, FAR_GROUND), 0.5, 1.0],
	[Vector2(26, -52), Vector2(30, FAR_GROUND), 0.75, -1.0],
	[Vector2(-38, -43), Vector2(-40, 0), 0.0, 1.0],
	[Vector2(30, -48), Vector2(36, 0), 0.25, -1.0],
]

@export var coat := Color("#c84a35"):
	set(value):
		coat = value
		queue_redraw()
@export var wing_membrane := Color("#e0ab70"):
	set(value):
		wing_membrane = value
		queue_redraw()
@export var show_joints := false:
	set(value):
		show_joints = value
		queue_redraw()

var _travel := 0.0
var _time := 0.0
var _activity := 0.0
var _look := 0.0
var _bob := 0.0
var _anticipation := 0.0
var _alert := 0.0
var _swing := PackedFloat32Array()
var _hips := PackedVector2Array()
var _knees := PackedVector2Array()
var _feet := PackedVector2Array()


func _ready() -> void:
	pose_at(0.0, 0.0, 0.0)


func pose_at(travel: float, seconds: float, walk_weight := 1.0, attention := 0.0,
		anticipation := 0.0, alert := 0.0) -> void:
	_travel = travel
	_time = seconds
	_activity = clampf(walk_weight, 0.0, 1.0)
	_look = clampf(attention, 0.0, 1.0)
	_anticipation = clampf(anticipation, 0.0, 1.0)
	_alert = clampf(alert, 0.0, 1.0)
	var phase := _travel / STRIDE
	_bob = 2.3 * cos(TAU * phase * 2.0) * _activity + sin(_time * 2.8) * (1.0 - _activity)
	_bob += 4.0 * _anticipation - 2.0 * _alert
	_hips.resize(LEGS.size())
	_swing.resize(LEGS.size())
	_knees.resize(LEGS.size())
	_feet.resize(LEGS.size())
	for index in range(LEGS.size()):
		var leg: Array = LEGS[index]
		var cycle := fposmod(phase + float(leg[2]), 1.0)
		var swing := maxf(0.0, (cycle - STANCE) / (1.0 - STANCE))
		# During stance the offset cancels the root's forward translation.
		var x := STRIDE * (STANCE * 0.5 - cycle + smoothstep(0.0, 1.0, swing))
		var y := -15.0 * pow(maxf(sin(PI * swing), 0.0), 1.3)
		var pivot: Vector2 = leg[0]
		var shoulder_shift := 1.65 * sin(TAU * phase) * _activity
		var stagger := (1.0 if pivot.x > 0.0 else -1.0) * shoulder_shift
		var hip := pivot + Vector2(-2.0 * _anticipation, _bob + stagger)
		var foot: Vector2 = leg[1] + Vector2(x, y) * _activity
		_hips[index] = hip
		_feet[index] = foot
		_swing[index] = swing * _activity
		_knees[index] = _bend_knee(hip, foot - Vector2(0, 6), float(leg[3]))
	queue_redraw()


func _bend_knee(hip: Vector2, ankle: Vector2, side: float) -> Vector2:
	const JOINT_LENGTH := 27.0
	var difference := ankle - hip
	var half := minf(difference.length() * 0.5, JOINT_LENGTH - 0.1)
	var flex := sqrt(JOINT_LENGTH * JOINT_LENGTH - half * half)
	var direction := difference.normalized()
	return hip + direction * half + Vector2(direction.y, -direction.x) * flex * side


func paw_positions() -> PackedVector2Array:
	var result := PackedVector2Array()
	for paw in _feet:
		result.append(to_global(paw))
	return result


func _draw() -> void:
	if _feet.is_empty():
		return
	_tail()
	_wing(Vector2(-21, -67 + _bob), true)
	_leg(0, true)
	_leg(1, true)
	_body()
	_leg(2, false)
	_leg(3, false)
	_wing(Vector2(-22, -61 + _bob), false)
	_head()
	if show_joints:
		for index in range(_feet.size()):
			draw_polyline(PackedVector2Array([_hips[index], _knees[index], _feet[index]]), Color("#f4dc7d"), 1.7, true)
			for joint: Vector2 in [_hips[index], _knees[index], _feet[index]]:
				draw_circle(joint, 3.2, Color("#fff1af"), true, -1, true)


func _shape(points: Array, color: Color, width := 2.4) -> void:
	var vertices := PackedVector2Array(points)
	draw_colored_polygon(vertices, color)
	if width > 0.0:
		vertices.append(vertices[0])
		draw_polyline(vertices, INK, width, true)


func _oval(center: Vector2, radii: Vector2, color: Color, rim := 0.0, tilt := 0.0,
		shade := 0.0) -> void:
	var vertices := PackedVector2Array()
	var colors := PackedColorArray()
	for index in range(32):
		var angle := float(index) * TAU / 32.0
		vertices.append(center + (Vector2(cos(angle), sin(angle)) * radii).rotated(tilt))
		var light := sin(angle)
		colors.append(color.darkened(light * shade) if light > 0.0 else color.lightened(-light * shade))
	draw_polygon(vertices, colors)
	if rim > 0.0:
		vertices.append(vertices[0])
		draw_polyline(vertices, INK, rim, true)


func _soft_shape(points: Array[Vector2], color: Color, width: float, shade := 0.0) -> void:
	# Interpolate the silhouette control points while retaining the drawn contours.
	var path: Array[Vector2] = []
	for index in range(points.size()):
		var previous := points[posmod(index - 1, points.size())]
		var here := points[index]
		var next := points[(index + 1) % points.size()]
		var after := points[(index + 2) % points.size()]
		for sample in range(5):
			path.append(here.cubic_interpolate(next, previous, after, float(sample) / 5.0))
	_shaded_shape(path, color, width, shade)


func _shaded_shape(points: Array[Vector2], color: Color, width: float, shade: float) -> void:
	var high := points[0].y
	var low := high
	for point in points:
		high = minf(high, point.y)
		low = maxf(low, point.y)
	var colors := PackedColorArray()
	for point in points:
		var light := 1.0 - 2.0 * inverse_lerp(high, low, point.y)
		colors.append(color.lightened(light * shade * 0.72) if light >= 0.0 else color.darkened(-light * shade))
	var vertices := PackedVector2Array(points)
	draw_polygon(vertices, colors)
	if width > 0.0:
		vertices.append(vertices[0])
		draw_polyline(vertices, INK, width, true)


func _stroke(points: Array[Vector2], color: Color, width: float) -> void:
	draw_polyline(PackedVector2Array(points), color, width, true)


func _tail() -> void:
	var upper: Array[Vector2] = []
	var lower: Array[Vector2] = []
	for i in range(13):
		var u := float(i) / 12.0
		var point := Vector2(-40 - 77.0 * u, -40 + 13.0 * sin(u * PI) - 15.0 * u * u + _bob)
		point.y += u * sin(_time * 5.0 - 3.0 * u) * (3.5 + 4.5 * _activity)
		var width := lerpf(13.0, 1.0, u)
		upper.append(point - Vector2(0.0, width))
		lower.push_front(point + Vector2(0.0, width))
	upper.append_array(lower)
	_shaded_shape(upper, coat, 1.8, 0.39)
	for u: float in [0.22, 0.36, 0.49, 0.61]:
		var x := -40.0 - 77.0 * u
		var y := -40.0 + 13.0 * sin(u * PI) - 15.0 * u * u + _bob
		y += u * sin(_time * 5.0 - 3.0 * u) * (3.5 + 4.5 * _activity) - lerpf(13.0, 1.0, u)
		_shape([Vector2(x - 6, y), Vector2(x - 6, y - 6), Vector2(x + 2, y + 1)], BONE.darkened(0.13), 1.05)


func _wing(anchor: Vector2, far: bool) -> void:
	var flutter := sin(_time * 4.5 - (0.8 if far else 0.0)) * (0.032 + 0.077 * _activity)
	var flap := flutter + 0.18 * _alert - 0.12 * _anticipation
	draw_set_transform(anchor, flap, Vector2(0.80, 0.86) if far else Vector2.ONE)
	var membrane := wing_membrane.darkened(0.33) if far else wing_membrane
	var leading_edge := coat.darkened(0.30) if far else coat.darkened(0.09)
	_soft_shape([Vector2(10, 7), Vector2(4, -15), Vector2(-5, -39), Vector2(-11, -40),
		Vector2(-36, -29), Vector2(-56, -14), Vector2(-64, 1), Vector2(-50, -5),
		Vector2(-40, -6), Vector2(-33, 12), Vector2(-24, 3), Vector2(-14, 6),
		Vector2(-5, 23)], membrane, 1.75, 0.32)
	_soft_shape([Vector2(-8, -37), Vector2(-22, -31), Vector2(-40, -20),
		Vector2(-50, -12), Vector2(-34, -14), Vector2(-18, -18)], Color(1.0, 0.82, 0.61, 0.38), 0.0)
	_stroke([Vector2(10, 7), Vector2(5, -15), Vector2(-5, -39), Vector2(-11, -40),
		Vector2(-36, -29), Vector2(-56, -14), Vector2(-64, 1)], leading_edge, 3.5)
	_stroke([Vector2(7, 7), Vector2(2, -13), Vector2(-7, -36)], leading_edge.lightened(0.28), 1.05)
	_stroke([Vector2(-8, -36), Vector2(-14, -22), Vector2(-24, -8), Vector2(-33, 12)],
		leading_edge, 1.8)
	_stroke([Vector2(-5, -34), Vector2(-4, -18), Vector2(-3, 2), Vector2(-5, 23)],
		leading_edge, 2.0)
	draw_set_transform(Vector2.ZERO)


func _leg(index: int, far: bool) -> void:
	var hip := _hips[index]
	var knee := _knees[index]
	var ankle := _feet[index] - Vector2(0, 6)
	var fill := coat.darkened(0.40) if far else coat
	var hip_width := 10.8 if index % 2 == 0 else 9.1
	var knee_width := 7.3
	var edge_start := hip.lerp(knee, 0.27)
	_tapered_span(edge_start, knee, lerpf(hip_width, knee_width, 0.27) + 1.0, knee_width + 1.0, INK, 0.0)
	_tapered_span(knee, ankle, knee_width + 1.0, 6.2, INK, 0.0)
	_oval(knee, Vector2.ONE * (knee_width + 1.0), INK)
	# A single fill joins thigh and shin so the visible bend has no circular seam.
	_tapered_span(hip, knee, hip_width, knee_width, fill, 0.0)
	_tapered_span(knee, ankle, knee_width, 5.15, fill, 0.0)
	_oval(hip, Vector2(hip_width, 7.5), fill, 0.0, -0.24)
	_oval(knee, Vector2.ONE * knee_width, fill)
	var light := fill.lightened(0.20)
	_stroke([hip.lerp(knee, 0.19) + Vector2(-3.0, 0.0), hip.lerp(knee, 0.56) + Vector2(-3.1, 0.0),
		hip.lerp(knee, 0.76) + Vector2(-2.7, 0.0)], light, 1.55)
	var toe_roll := -0.24 * sin(TAU * _swing[index])
	draw_set_transform(ankle, toe_roll)
	_soft_shape([Vector2(-7, 2), Vector2(-5, -5), Vector2(2, -6), Vector2(12, -4), Vector2(16, 1),
		Vector2(11, 5), Vector2(3, 6), Vector2(-5, 5)], fill, 1.5, 0.27)
	for i in range(2):
		var center := Vector2(10.0 + i * 4.0, 3.1 - i * 2.1)
		_oval(center, Vector2(3.1, 1.7), SILVER.darkened(0.18) if far else BONE, 0.7, -0.08, 0.13)
	draw_set_transform(Vector2.ZERO)


func _tapered_span(from: Vector2, to: Vector2, start: float, end: float, color: Color, shade: float) -> void:
	var normal := (to - from).normalized().orthogonal()
	_shaded_shape([from + normal * start, to + normal * end, to - normal * end, from - normal * start],
		color, 0.0, shade)


func _body() -> void:
	draw_set_transform(Vector2(0, _bob))
	_soft_shape([Vector2(-55, -46), Vector2(-46, -66), Vector2(-26, -74), Vector2(1, -72),
		Vector2(18, -77), Vector2(26, -96), Vector2(43, -92), Vector2(53, -76),
		Vector2(51, -54), Vector2(41, -38), Vector2(27, -29), Vector2(4, -24),
		Vector2(-22, -25), Vector2(-48, -31)], coat, 2.0, 0.34)
	_stroke([Vector2(-50, -59), Vector2(-43, -66), Vector2(-28, -70), Vector2(-13, -70)],
		Color(1.0, 0.66, 0.40, 0.57), 1.45)
	for spot: Vector2 in [Vector2(-40, -58), Vector2(-32, -61), Vector2(-24, -58), Vector2(-35, -53), Vector2(-27, -50)]:
		_oval(spot, Vector2(2.6, 1.25), coat.darkened(0.21), 0.0, -0.28)
	_soft_shape([Vector2(25, -82), Vector2(46, -82), Vector2(49, -64), Vector2(43, -48),
		Vector2(33, -40), Vector2(25, -46), Vector2(26, -60)], BONE, 1.25, 0.31)
	for seam in range(3):
		var offset := float(seam) * 7.1
		_stroke([Vector2(27.0 - 0.3 * seam, -68 + offset), Vector2(36, -65 + offset),
			Vector2(46.0 - 1.3 * seam, -67 + offset)], Color("#b38865"), 0.9)
	_stroke([Vector2(24, -77), Vector2(34, -75), Vector2(46, -76), Vector2(49, -79)], INK, 5.7)
	_stroke([Vector2(24, -77), Vector2(34, -75), Vector2(46, -76), Vector2(49, -79)], SILVER, 3.9)
	draw_line(Vector2(45, -75), Vector2(45, -62), SILVER.darkened(0.20), 1.9, true)
	_oval(Vector2(45, -56), Vector2(5.3, 7.7), SILVER, 1.15, -0.10, 0.22)
	_oval(Vector2(45, -56), Vector2(3.25, 5.4), Color("#9b2537"), 0.0, -0.10, 0.35)
	_oval(Vector2(43.9, -58), Vector2(1.0, 1.7), Color("#ffd2a3"))
	draw_set_transform(Vector2.ZERO)


func _horn(at: Vector2, far: bool) -> void:
	var size := 0.83 if far else 1.0
	var shell := SILVER.darkened(0.28) if far else SILVER
	_soft_shape([at + Vector2(-7, 2) * size, at + Vector2(-13, -11) * size,
		at + Vector2(-17, -26) * size, at + Vector2(-14, -33) * size,
		at + Vector2(-6, -19) * size, at + Vector2(2, -9) * size, at + Vector2(9, 0) * size],
		shell, 1.45, 0.25)
	for ring in range(3):
		var y := -5.5 - float(ring) * 5.6
		var x := -4.0 - float(ring) * 3.1
		_stroke([at + Vector2(x - 6, y) * size, at + Vector2(x - 2, y - 0.5) * size,
			at + Vector2(x + (5 - ring), y - 3.1) * size], shell.darkened(0.28), 0.90)
	_stroke([at + Vector2(-14, -27) * size, at + Vector2(-11, -19) * size,
		at + Vector2(-6, -12) * size], shell.lightened(0.57), 1.03)


func _head() -> void:
	var blink_phase := fposmod(_time + 0.8, 3.15)
	var blink := 1.0 - 0.95 * maxf(0.0, 1.0 - absf(blink_phase - 2.8) / 0.11)
	var stride_nod := -0.071 * cos(TAU * _travel / STRIDE) * _activity
	var sniff := _look * (0.26 + 0.055 * sin(_time * 6.5))
	var nod := stride_nod + sniff + 0.16 * _anticipation - 0.19 * _alert
	draw_set_transform(Vector2(37 + 8 * _look - 4 * _alert, -82 + _bob + 5.5 * _look - 2 * _alert), nod)
	_horn(Vector2(10, -24), true)
	_horn(Vector2(-9, -23), false)
	_soft_shape([Vector2(-17, -10), Vector2(-31, -22), Vector2(-30, -9),
		Vector2(-38, -5), Vector2(-29, 2), Vector2(-35, 11), Vector2(-17, 15)],
		coat.darkened(0.18), 1.6, 0.21)
	_soft_shape([Vector2(-24, -9), Vector2(-15, -25), Vector2(1, -29), Vector2(18, -26),
		Vector2(28, -19), Vector2(34, -9), Vector2(43, -4), Vector2(53, 3), Vector2(54, 12),
		Vector2(46, 19), Vector2(30, 24), Vector2(12, 24), Vector2(-6, 21), Vector2(-20, 11)],
		coat, 2.05, 0.33)
	_soft_shape([Vector2(-12, 14), Vector2(8, 15), Vector2(23, 14), Vector2(36, 10),
		Vector2(52, 10), Vector2(46, 17), Vector2(29, 22), Vector2(12, 22), Vector2(-3, 19)],
		coat.lerp(BONE, 0.52), 0.0, 0.15)
	_stroke([Vector2(-19, -15), Vector2(-13, -22), Vector2(-4, -25), Vector2(6, -26), Vector2(15, -24)],
		Color(1.0, 0.67, 0.45, 0.72), 1.25)
	_oval(Vector2(-4, 7), Vector2(12.0, 6.4), Color(0.42, 0.12, 0.16, 0.19), 0.0, -0.28)
	_stroke([Vector2(20, 13), Vector2(25, 15), Vector2(34, 14), Vector2(45, 11), Vector2(51, 8)],
		INK, 1.22)
	_oval(Vector2(46, 1.8), Vector2(2.8, 1.9), INK, 0.0, -0.3)
	_oval(Vector2(44.4, 0.2), Vector2(1.9, 0.7), Color(1.0, 0.68, 0.48, 0.84), 0.0, -0.3)
	for spot: Vector2 in [Vector2(29, 4), Vector2(34, 6), Vector2(37, 3.2), Vector2(-4, 6), Vector2(0, 8)]:
		_oval(spot, Vector2(0.98, 0.86), coat.darkened(0.31))
	_eye(blink)
	draw_set_transform(Vector2.ZERO)


func _eye(blink: float) -> void:
	var center := Vector2(14, -10)
	var stretch := Vector2(1.0, blink * (1.0 + 0.10 * _alert))
	var shape: Array[Vector2] = []
	for point: Vector2 in [Vector2(-9, -1), Vector2(-7, -7), Vector2(-2, -11),
		Vector2(4, -11), Vector2(8, -7), Vector2(9, 0), Vector2(5, 8),
		Vector2(-1, 9), Vector2(-6, 5)]:
		shape.append(center + point * stretch)
	_soft_shape(shape, Color("#f8e6c5"), 1.22, 0.10)
	var iris := center + Vector2(2.05 + 1.3 * _look + 0.9 * _alert, -0.9 * blink)
	_oval(iris, Vector2(5.05, 7.45 * blink), Color("#9b5b2a"), 0.7, 0.09, 0.35)
	_oval(iris + Vector2(0.3, -0.45 * blink), Vector2(3.18, 6.12 * blink), Color("#251d24"))
	_oval(iris + Vector2(-1.9, -3.05 * blink), Vector2(1.73, 1.8 * blink), Color("#fff5d0"))
	_oval(iris + Vector2(1.3, 3.0 * blink), Vector2(0.69, 0.75 * blink), Color("#eaa76c"))
	var raised := 3.7 * _alert
	_stroke([Vector2(4, -19 - raised), Vector2(9, -23 - raised),
		Vector2(15, -24 - raised), Vector2(20, -22 - raised)], coat.darkened(0.44), 1.7)
