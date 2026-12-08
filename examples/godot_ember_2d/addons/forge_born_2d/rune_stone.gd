@tool
extends "drawing.gd"
## Local origin is the center of the standing stone at ground level.

const ART_PATH := "res://addons/forge_born_2d/art/painted_rune.png"

@export var use_painted_art := false:
	set(value):
		use_painted_art = value
		if is_node_ready():
			_load_painted_art()
		queue_redraw()

@export var glyph_tint := Color("#6a6c5e"):
	set(value):
		glyph_tint = value
		queue_redraw()


var _art: Texture2D
var _art_bounds := Rect2()


func _ready() -> void:
	_load_painted_art()
	queue_redraw()


func _load_painted_art() -> void:
	if _art != null or not use_painted_art:
		return
	var image := _read_art(ART_PATH)
	if image != null and not image.is_empty():
		_art_bounds = Rect2(image.get_used_rect())
		if _art_bounds.has_area():
			_art = ImageTexture.create_from_image(image)


func _draw() -> void:
	for blur in range(4, 0, -1):
		_oval(Vector2(-5, 2), Vector2(61 + blur * 4, 5 + blur * 1.6), Color(0.19, 0.14, 0.10, 0.11))
	if use_painted_art and _art != null:
		var size := _art_bounds.size * (216.0 / _art_bounds.size.y)
		draw_texture_rect_region(_art, Rect2(Vector2(-size.x * 0.5, -size.y), size), _art_bounds)
		return
	_polygon([Vector2(-62, -15), Vector2(-45, -106), Vector2(-41, -165), Vector2(-6, -213),
		Vector2(37, -220), Vector2(62, -179), Vector2(53, -99), Vector2(36, -13),
		Vector2(-8, 4)], Color("#435753"))
	var face := PackedVector2Array([Vector2(-52, -18), Vector2(-39, -105), Vector2(-34, -161), Vector2(-2, -207),
		Vector2(36, -211), Vector2(51, -174), Vector2(39, -91), Vector2(28, -22), Vector2(-12, -8)])
	draw_polygon(face, PackedColorArray([
		Color("#797e62"), Color("#9a9b7a"), Color("#b7a788"), Color("#c6b694"),
		Color("#bab193"), Color("#969985"), Color("#878e74"), Color("#757b60"), Color("#7c825e"),
	]))
	_polygon([Vector2(-35, -104), Vector2(-31, -158), Vector2(-1, -202), Vector2(30, -206),
		Vector2(14, -179), Vector2(-12, -162), Vector2(-24, -104), Vector2(-34, -40),
		Vector2(-47, -20)], Color("#c6b09180"))
	_polygon([Vector2(40, -91), Vector2(51, -174), Vector2(36, -211), Vector2(35, -155),
		Vector2(19, -56), Vector2(9, -14), Vector2(28, -22)], Color("#69746678"))
	var rng := RandomNumberGenerator.new()
	rng.seed = 278
	for fleck in range(320):
		var spot := Vector2(rng.randf_range(-53, 52), rng.randf_range(-210, -10))
		if Geometry2D.is_point_in_polygon(spot, face):
			var color := Color("#e2cba843") if fleck % 2 == 0 else Color("#4e584b42")
			draw_line(spot, spot + Vector2(rng.randf_range(0.2, 3.7), rng.randf_range(-1.7, 1.2)),
				color, rng.randf_range(0.7, 2.3), true)
	for detail: Array in [
		[Vector2(-28, -148), Vector2(-37, -128), Vector2(-34, -105)],
		[Vector2(16, -184), Vector2(8, -176), Vector2(10, -166)],
		[Vector2(23, -82), Vector2(16, -74), Vector2(18, -63)],
		[Vector2(-26, -46), Vector2(-21, -35), Vector2(-25, -28)],
	]:
		draw_polyline(PackedVector2Array(detail), Color("#797e70"), 1.2, true)
	var glyph := PackedVector2Array([Vector2(-1, -71), Vector2(-24, -83), Vector2(-25, -104),
		Vector2(-9, -125), Vector2(-12, -110), Vector2(0, -116), Vector2(-5, -137),
		Vector2(12, -157), Vector2(9, -129), Vector2(26, -107), Vector2(23, -85),
		Vector2(9, -74), Vector2(-1, -71)])
	for index in range(glyph.size()):
		glyph[index] += Vector2(1, 1)
	draw_polyline(glyph, Color("#d4c39a85"), 6.0, true)
	for index in range(glyph.size()):
		glyph[index] -= Vector2(1, 1)
	draw_polyline(glyph, glyph_tint, 4.2, true)
	_oval(Vector2(1, -95), Vector2(12.0, 14.0), Color("#575c51"))
	_oval(Vector2(1, -96), Vector2(9.0, 10.5), Color("#444941"))
	_oval(Vector2(0, -60), Vector2(3.5, 5.4), glyph_tint)
	_polygon([Vector2(58, -3), Vector2(75, -43), Vector2(100, -52), Vector2(120, -31), Vector2(126, -8),
		Vector2(106, 6)], Color("#838b74"))
	_polygon([Vector2(-114, 3), Vector2(-98, -16), Vector2(-61, -18), Vector2(-44, -1),
		Vector2(-61, 11), Vector2(-102, 11)], Color("#898974"))
	for index in range(7):
		var x := -54.0 + index * 15.0
		var y := -7.0 + sin(index * 0.62) * 4.0
		_oval(Vector2(x, y), Vector2(19.0, 5.7), Color("#697e47"))


