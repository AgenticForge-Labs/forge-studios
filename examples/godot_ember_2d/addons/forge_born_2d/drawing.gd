@tool
extends Node2D
## Drawing primitives shared by the woodland and prop scenes.

func _polygon(points: Array, fill: Color) -> void:
	draw_colored_polygon(PackedVector2Array(points), fill)


func _oval(center: Vector2, radii: Vector2, color: Color) -> void:
	var vertices := PackedVector2Array()
	for point in range(24):
		var angle := TAU * float(point) / 24.0
		vertices.append(center + Vector2(cos(angle), sin(angle)) * radii)
	draw_colored_polygon(vertices, color)



static func _read_art(path: String) -> Image:
	if ResourceLoader.exists(path, "Texture2D"):
		var imported := ResourceLoader.load(path, "Texture2D") as Texture2D
		if imported != null:
			return imported.get_image()
	if FileAccess.file_exists(path):
		return Image.load_from_file(path)
	return null
