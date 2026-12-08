@tool
extends "drawing.gd"
## Reusable 960 × 540 establishing set with a level ground line at y=425.

const CANVAS := Vector2(960, 540)

@export var vegetation_seed := 234:
	set(value):
		vegetation_seed = value
		queue_redraw()
@export var show_path := true:
	set(value):
		show_path = value
		queue_redraw()


func _draw() -> void:
	_background()
	if show_path:
		_path()
	_foreground()


func _background() -> void:
	draw_polygon(PackedVector2Array([Vector2.ZERO, Vector2(CANVAS.x, 0), CANVAS, Vector2(0, CANVAS.y)]),
		PackedColorArray([Color("#34575a"), Color("#5e7d68"), Color("#e1b889"), Color("#846f62")]))
	for radius in range(250, 65, -16):
		draw_circle(Vector2(657, 180), float(radius), Color(0.98, 0.74, 0.47, 0.035), true, -1, true)
	draw_circle(Vector2(657, 178), 57.0, Color("#edc891"), true, -1.0, true)
	_ridge(0, 268, 19, Color("#7c947d"))
	_ridge(15, 294, 18, Color("#6a8b77"))
	_ridge(45, 325, 21, Color("#4f746a"))
	# Low-contrast wash behind the trunks gives the clearing warm depth.
	for shaft: Array in [
		[Vector2(643, 154), Vector2(668, 164), Vector2(428, 419), Vector2(331, 420)],
		[Vector2(658, 151), Vector2(678, 166), Vector2(555, 428), Vector2(484, 419)],
		[Vector2(619, 118), Vector2(642, 129), Vector2(296, 388), Vector2(225, 388)],
	]:
		_polygon(shaft, Color(1.0, 0.83, 0.54, 0.085))

	var rng := RandomNumberGenerator.new()
	rng.seed = vegetation_seed
	for row in range(3):
		for index in range(11):
			var x := 85.0 * index + rng.randf_range(-35.0, 33.0)
			var y := 306.0 + 26.0 * row + rng.randf_range(-20.0, 15.0)
			var width := rng.randf_range(9.0, 20.0) * (0.75 + row * 0.35)
			var color: Color = [Color("#667f6c"), Color("#48665e"), Color("#365550")][row]
			_tree(Vector2(x, y), width, 190.0 + 43.0 * row, rng.randf_range(-0.7, 0.68), color)
	_polygon([Vector2(0, 339), Vector2(147, 321), Vector2(272, 341), Vector2(403, 364),
		Vector2(526, 344), Vector2(672, 321), Vector2(811, 338), Vector2(960, 319),
		Vector2(960, 540), Vector2(0, 540)], Color("#3a6051"))
	for index in range(72):
		var x := rng.randf_range(0.0, CANVAS.x)
		var y := rng.randf_range(337.0, 385.0)
		var width := rng.randf_range(8.0, 40.0)
		_oval(Vector2(x, y), Vector2(width, width * 0.38),
			Color("#446c54").lerp(Color("#72915e"), rng.randf_range(0.0, 0.7)))
	_tree(Vector2(95, 376), 32.0, 398.0, -0.12, Color("#274643"))
	_tree(Vector2(915, 376), 26.0, 373.0, 0.21, Color("#294843"))
	for i in range(16):
		var x := 63.0 * i
		var y := 4.0 + 35.0 * sin(i * 0.55)
		_oval(Vector2(x, y), Vector2(108, 49), Color("#274544"))


func _ridge(shift: float, height: float, variance: float, color: Color) -> void:
	var points: Array[Vector2] = [Vector2(0, CANVAS.y)]
	for x in range(0, 961, 12):
		var y := height + variance * sin((x + shift * 15) * 0.011) + 8.0 * cos(x * 0.023 + shift)
		points.append(Vector2(x, y))
	points.append(CANVAS)
	_polygon(points, color)


func _tree(base: Vector2, width: float, height: float, bend: float, color: Color) -> void:
	draw_set_transform(base)
	_polygon([Vector2(-width, 0), Vector2(-width * 0.48, -height * 0.20),
		Vector2(bend * width - width * 0.33, -height), Vector2(bend * width + width * 0.32, -height),
		Vector2(width * 0.41, -height * 0.24), Vector2(width, 0)], color)
	if width > 25.0:
		_polygon([Vector2(-width * 0.40, -10), Vector2(-width * 0.12, -height * 0.28),
			Vector2(bend * width, -height * 0.85), Vector2(bend * width + width * 0.11, -height * 0.71),
			Vector2(width * 0.08, -height * 0.24), Vector2(-width * 0.06, -12)], color.lightened(0.14))

	for side: float in [-1.0, 1.0]:
		var start := Vector2(bend * width * 0.5, -height * (0.62 if side < 0.0 else 0.70))
		_polygon([start + Vector2(0, 12), start + Vector2(side * width * 2.0, -height * 0.16),
			start + Vector2(side * width * 2.8, -height * 0.28), start + Vector2(side * width * 1.1, -height * 0.14),
			start - Vector2(0, 7)], color)
	_oval(Vector2(bend * width, -height + 4.0), Vector2(width * 2.4, width * 0.68), color)
	draw_set_transform(Vector2.ZERO)


func _path() -> void:
	_polygon([Vector2(0, 403), Vector2(174, 384), Vector2(386, 383), Vector2(623, 392),
		Vector2(798, 368), Vector2(960, 375), Vector2(960, 540), Vector2(0, 540)], Color("#8a5948"))
	_polygon([Vector2(0, 424), Vector2(177, 405), Vector2(371, 395), Vector2(586, 410),
		Vector2(829, 388), Vector2(960, 391), Vector2(960, 438), Vector2(741, 449), Vector2(509, 465),
		Vector2(247, 467), Vector2(0, 491)], Color("#a87353"))
	var rng := RandomNumberGenerator.new()
	rng.seed = vegetation_seed + 488
	for i in range(105):
		var point := Vector2(rng.randf_range(6.0, 953.0), rng.randf_range(406.0, 516.0))
		var size := rng.randf_range(1.3, 7.0)
		_oval(point, Vector2(size, size * 0.27), Color("#663f3d").lerp(Color("#cb9a69"), rng.randf_range(0.18, 0.76)))


func _foreground() -> void:
	_polygon([Vector2(0, 482), Vector2(74, 472), Vector2(177, 490), Vector2(275, 503),
		Vector2(433, 510), Vector2(620, 498), Vector2(780, 472), Vector2(908, 465),
		Vector2(960, 468), CANVAS, Vector2(0, 540)], Color("#354c42"))
	var rng := RandomNumberGenerator.new()
	rng.seed = vegetation_seed + 19
	for index in range(110):
		var x := rng.randf_range(0.0, CANVAS.x)
		var y := rng.randf_range(502.0, 544.0)
		var height := rng.randf_range(7.0, 33.0)
		var offset := rng.randf_range(-20.0, 20.0)
		_polygon([Vector2(x - 2.0, y), Vector2(x + 2.0, y), Vector2(x + offset, y - height)],
			Color("#41614a").lerp(Color("#758753"), rng.randf_range(0.0, 0.75)))

	for patch in range(17):
		var base := Vector2(rng.randf_range(0.0, CANVAS.x), rng.randf_range(505.0, 546.0))
		var length := rng.randf_range(12.0, 36.0)
		for leaf in range(4):
			var side := -1.0 if leaf % 2 == 0 else 1.0
			var rise := float(leaf) * 4.0
			var tip := base + Vector2(side * length, -length - rise)
			_polygon([base - Vector2(0, rise), tip + Vector2(-side * 5.0, 1.0), tip,
				tip + Vector2(side * 2.0, 5.0)], Color("#54785a").darkened(rise * 0.013))
