@tool
extends "drawing.gd"
## Reusable background plate, framed for the 960 × 540 clearing stage.

const ART_PATH := "res://addons/forge_born_2d/art/painted_clearing.png"
const CANVAS := Vector2(960, 540)

@export_range(0.0, 1.0) var vertical_crop := 0.5:
	set(value):
		vertical_crop = value
		queue_redraw()

var _plate: Texture2D


func _ready() -> void:
	var image := _read_art(ART_PATH)
	if image != null and not image.is_empty():
		_plate = ImageTexture.create_from_image(image)
	queue_redraw()


func _draw() -> void:
	if _plate == null:
		return
	var source := _plate.get_size()
	var visible := Vector2(source.x, source.x * CANVAS.y / CANVAS.x)
	if visible.y > source.y:
		visible = Vector2(source.y * CANVAS.x / CANVAS.y, source.y)
	var origin := (source - visible) * Vector2(0.5, vertical_crop)
	draw_texture_rect_region(_plate, Rect2(Vector2.ZERO, CANVAS), Rect2(origin, visible))
