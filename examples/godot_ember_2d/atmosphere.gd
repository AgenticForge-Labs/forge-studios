extends "res://addons/forge_born_2d/drawing.gd"
## Animated overlays for the shot, independent of the reusable artwork.

const CANVAS := Vector2(960, 540)
var _clock := 0.0
var _shadow := Vector2.ZERO


func set_time(seconds: float, ground: Vector2) -> void:
	_clock = seconds
	_shadow = ground + Vector2(4.0, 0.0)
	queue_redraw()


func _draw() -> void:
	for index in range(5, 0, -1):
		_oval(_shadow, Vector2(69 + 6 * index, 6 + float(index)), Color(0.20, 0.11, 0.15, 0.085))
	for index in range(21):
		var x := fposmod(index * 103.23 + sin(index + _clock * 0.58) * 23.0, CANVAS.x)
		var y := 101.0 + fposmod(index * 59.0, 275.0) + cos(index * 0.61 + _clock * 0.65) * 11.0
		draw_circle(Vector2(x, y), 1.2 + fposmod(index, 3.0) * 0.52, Color("#f2d9a0a0"), true, -1, true)
