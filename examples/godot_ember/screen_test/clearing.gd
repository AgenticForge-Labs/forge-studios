extends Node3D
## A screen test adapted from the Episode 1 approach to the Rune Stone.

const Forms = preload("res://rig/forms.gd")
const EmberScene = preload("res://rig/ember.tscn")
const EmberRig = preload("res://rig/ember.gd")
const DURATION := 12.0
const WALK_START := 1.15
const WALK_END := 8.35
const WALK_DISTANCE := 6.45
const X_START := -4.0

var _rng := RandomNumberGenerator.new()
var _camera := Camera3D.new()
var _dragon: EmberRig
var _time := 0.0
var _timeline_frame := 0
var _fps := 24.0
var _paused := false
var _capture := false
var _side := false


func _ready() -> void:
	_rng.seed = 31824
	_capture = OS.has_feature("movie")
	var arguments := OS.get_cmdline_user_args()
	_side = "--side" in arguments
	var flags := OS.get_cmdline_args()
	var fps_index := flags.find("--fixed-fps")
	if fps_index != -1 and fps_index + 1 < flags.size():
		_fps = maxf(float(flags[fps_index + 1]), 1.0)
	_build_lighting()
	_build_ground()
	_build_woods()
	_build_rune_stone()
	_dragon = EmberScene.instantiate() as EmberRig
	add_child(_dragon)
	add_child(_camera)
	_camera.current = true
	_camera.fov = 38.0 if not _side else 34.0
	_pose(0.0)


func _process(delta: float) -> void:
	if _capture:
		_pose(float(_timeline_frame) / _fps)
		_timeline_frame += 1
	elif not _paused:
		_time = fposmod(_time + delta, DURATION)
		_pose(_time)


func _unhandled_key_input(event: InputEvent) -> void:
	if _capture or not event is InputEventKey or not event.pressed or event.echo:
		return
	match event.keycode:
		KEY_SPACE:
			_paused = not _paused
		KEY_R:
			_time = 0.0
			_pose(_time)
		KEY_TAB:
			_side = not _side
			_camera.fov = 34.0 if _side else 38.0
			_pose(_time)
		KEY_ESCAPE:
			get_tree().quit()


func _pose(seconds: float) -> void:
	var walk_seconds := clampf(seconds - WALK_START, 0.0, WALK_END - WALK_START)
	# A short symmetric acceleration ramp leads into a steady forward gait.
	var travel := _walking_distance(walk_seconds)
	var weight := smoothstep(0.0, 0.31, walk_seconds) * (1.0 - smoothstep(6.78, 7.2, walk_seconds))
	var attention := smoothstep(8.25, 9.15, seconds) * (1.0 - 0.30 * smoothstep(9.45, 11.1, seconds))
	_dragon.position = Vector3(X_START + travel, 0.0, 0.03)
	_dragon.pose_at(travel, seconds, weight, attention)
	var follow := X_START + travel * 0.83 + 0.46
	if _side:
		_camera.position = Vector3(follow + 0.15, 1.58, 5.62)
		_camera.look_at(Vector3(follow + 0.15, 0.90, 0.03))
	else:
		var reveal := smoothstep(5.8, 10.35, seconds)
		_camera.position = Vector3(follow + lerpf(2.0, 1.39, reveal), lerpf(2.03, 2.50, reveal), lerpf(5.1, 5.7, reveal))
		_camera.look_at(Vector3(follow + lerpf(0.53, 1.03, reveal), lerpf(0.92, 1.08, reveal), -0.18))


func _walking_distance(seconds: float) -> float:
	var ramp := 0.46
	var duration := WALK_END - WALK_START
	var peak_speed := WALK_DISTANCE / (duration - ramp)
	if seconds < ramp:
		return peak_speed * seconds * seconds / (2.0 * ramp)
	if seconds > duration - ramp:
		var remaining := duration - seconds
		return WALK_DISTANCE - peak_speed * remaining * remaining / (2.0 * ramp)
	return peak_speed * (seconds - ramp * 0.5)


func _build_lighting() -> void:
	var world := WorldEnvironment.new()
	var env := Environment.new()
	env.background_mode = Environment.BG_COLOR
	env.background_color = Color("#93a78a")
	env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	env.ambient_light_color = Color("#b1c0a0")
	env.ambient_light_energy = 0.32
	env.fog_enabled = true
	env.fog_light_color = Color("#98a88a")
	env.fog_density = 0.019
	env.tonemap_mode = Environment.TONE_MAPPER_FILMIC
	world.environment = env
	add_child(world)
	var sunlight := DirectionalLight3D.new()
	sunlight.rotation_degrees = Vector3(-47, -32, 0)
	sunlight.light_color = Color("#ffe2ad")
	sunlight.light_energy = 0.64
	sunlight.shadow_enabled = true
	sunlight.directional_shadow_max_distance = 18.0
	sunlight.directional_shadow_mode = DirectionalLight3D.SHADOW_PARALLEL_2_SPLITS
	add_child(sunlight)
	var fill := DirectionalLight3D.new()
	fill.rotation_degrees = Vector3(-31, 152, 0)
	fill.light_color = Color("#ebbe87")
	fill.light_energy = 0.29
	add_child(fill)


func _build_ground() -> void:
	var terrain := SurfaceTool.new()
	terrain.begin(Mesh.PRIMITIVE_TRIANGLES)
	var mat := Forms.material(Color.WHITE)
	mat.vertex_color_use_as_albedo = true
	for x in range(-15, 15):
		for z in range(-14, 7):
			var a := Vector3(x, -0.012, z)
			var b := a + Vector3.RIGHT
			var c := a + Vector3.BACK
			var d := b + Vector3.BACK
			for vertex: Vector3 in [a, b, c, c, b, d]:
				var path_edge := absf(vertex.z - 0.15) + 0.16 * sin(vertex.x * 0.83)
				var path_amount := 1.0 - smoothstep(0.64, 1.96, path_edge)
				var grass := Color("#333e22").lerp(Color("#505b2e"), 0.5 + 0.5 * sin(vertex.x * 1.8 + vertex.z))
				var sand := Color("#6f5031").lerp(Color("#92704c"), 0.5 + 0.5 * cos(vertex.x * 1.1 + vertex.z * 1.8))
				terrain.set_color(grass.lerp(sand, path_amount))
				terrain.set_normal(Vector3.UP)
				terrain.add_vertex(vertex)
	Forms.mesh_instance(self, terrain.commit(), mat)
	var dirt := Forms.material(Color("#ae9065"))
	var moss := Forms.material(Color("#687d41"))
	var pebble := Forms.material(Color("#8c8064"))
	for index in range(100):
		var x := _rng.randf_range(-12.0, 12.0)
		var z := _rng.randf_range(-4.7, 3.0)
		var radius := _rng.randf_range(0.024, 0.116)
		var mat_to_use := dirt if absf(z) < 1.1 else (moss if index % 3 == 0 else pebble)
		Forms.ellipsoid(self, Vector3(x, 0.002, z), Vector3(radius * 1.45, radius * 0.18, radius), mat_to_use, 8)


func _build_woods() -> void:
	var bark := Forms.material(Color("#544433"))
	var bark_light := Forms.material(Color("#756047"))
	var canopies: Array[StandardMaterial3D] = []
	for color in ["#48613e", "#566f43", "#768750", "#8a8e54"]:
		canopies.append(Forms.material(Color(color)))
	for index in range(47):
		var x := -15.0 + float(index % 16) * 2.0 + _rng.randf_range(-0.5, 0.5)
		var z := -2.85 - float(index / 16) * 2.9 + _rng.randf_range(-0.6, 0.6)
		var tall := _rng.randf_range(3.3, 6.0)
		var width := _rng.randf_range(0.14, 0.37)
		var foot := Vector3(x, -0.10, z)
		var trunk := foot + Vector3(_rng.randf_range(-0.38, 0.38), tall, 0.1)
		var material := bark if index % 3 else bark_light
		Forms.tube(self, foot, trunk, width, width * 0.49, material, 7)
		for direction: float in [-1.0, 1.0]:
			var bough := trunk + Vector3(direction * _rng.randf_range(0.65, 1.31), -0.7, 0.38)
			Forms.tube(self, foot.lerp(trunk, 0.58), bough, width * 0.61, width * 0.22, material, 7)
			Forms.ellipsoid(self, bough + Vector3(0, 0.20, 0), Vector3(1.20, 0.57, 0.92), canopies[index % 4], 10)
		Forms.ellipsoid(self, trunk, Vector3(1.32, 0.73, 1.06), canopies[(index + 1) % 4], 10)
	var undergrowth := SurfaceTool.new()
	undergrowth.begin(Mesh.PRIMITIVE_TRIANGLES)
	var leaf_mat := Forms.material(Color.WHITE)
	leaf_mat.vertex_color_use_as_albedo = true
	leaf_mat.cull_mode = BaseMaterial3D.CULL_DISABLED
	for patch in range(245):
		var center := Vector3(_rng.randf_range(-12.5, 12.5), -0.003, _rng.randf_range(-9.0, 2.95))
		if absf(center.z) < 0.99 or (center.x > 3.2 and center.x < 5.0 and absf(center.z) < 1.65):
			continue
		for blade in range(5):
			var angle := _rng.randf_range(0.0, TAU)
			var height := _rng.randf_range(0.12, 0.44)
			var side := Vector3(cos(angle), 0.0, sin(angle))
			var paint := Color("#77834b").lerp(Color("#b7a461"), _rng.randf_range(0.0, 0.9))
			undergrowth.set_color(paint)
			for point in [center - side * 0.023, center + side * 0.023, center + side * height * 0.47 + Vector3.UP * height]:
				undergrowth.add_vertex(point)
	undergrowth.generate_normals()
	Forms.mesh_instance(self, undergrowth.commit(), leaf_mat)


func _build_rune_stone() -> void:
	var granite := Forms.material(Color("#837d67"))
	var lighter := Forms.material(Color("#9c9074"))
	var dark := Forms.material(Color("#524b3b"))
	var moss := Forms.material(Color("#607747"))
	var center := Vector3(4.14, 1.18, -0.80)
	_rock(center, Vector3(0.79, 1.36, 0.46), lighter, 0.08)
	_rock(Vector3(2.75, 0.51, -1.76), Vector3(0.32, 0.61, 0.37), granite, -0.19)
	_rock(Vector3(5.5, 0.46, -1.52), Vector3(0.48, 0.55, 0.43), granite, 0.24)
	_rock(Vector3(4.80, 0.23, 0.24), Vector3(0.53, 0.28, 0.38), granite, -0.20)
	for i in range(12):
		var a := float(i) / 12.0 * TAU
		var spot := Vector3(center.x + 0.80 * cos(a), 0.021, center.z + 0.37 * sin(a))
		Forms.ellipsoid(self, spot, Vector3(0.33, 0.087, 0.27), moss, 9)
	var front := Vector3(4.15, 1.25, -0.332)
	Forms.ellipsoid(self, front, Vector3(0.123, 0.13, 0.025), dark)
	var outline := PackedVector2Array([
		Vector2(-0.02, -0.28), Vector2(-0.22, -0.17), Vector2(-0.29, 0.02),
		Vector2(-0.18, 0.24), Vector2(-0.13, 0.10), Vector2(-0.055, 0.28),
		Vector2(-0.088, 0.42), Vector2(0.055, 0.59), Vector2(0.044, 0.36),
		Vector2(0.192, 0.20), Vector2(0.214, 0.33), Vector2(0.276, 0.11),
		Vector2(0.243, -0.14), Vector2(0.117, -0.24), Vector2(-0.02, -0.28),
	])
	for i in range(outline.size() - 1):
		var a: Vector2 = outline[i]
		var b: Vector2 = outline[i + 1]
		Forms.tube(self, front + Vector3(a.x, a.y, 0), front + Vector3(b.x, b.y, 0), 0.018, 0.018, dark, 8)


func _rock(center: Vector3, axes: Vector3, mat: Material, tilt: float) -> void:
	var mesh := SphereMesh.new()
	mesh.radius = 1.0
	mesh.height = 2.0
	mesh.radial_segments = 8
	mesh.rings = 5
	var part := Forms.mesh_instance(self, mesh, mat)
	part.position = center
	part.scale = axes
	part.rotation.z = tilt
