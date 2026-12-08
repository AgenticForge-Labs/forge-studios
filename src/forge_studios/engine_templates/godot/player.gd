extends Node2D

var _canvas_size: Vector2
var _fps: int
var _total_frames := 0
var _shots: Array = []
var _textures: Dictionary = {}
var _shot_index := 0
var _shot_start := 0
var _shot_frame := 0
var _current_frame := -1
var _movie_frame := 0
var _preview_time := 0.0
var _movie := false
var _paused := false
var _audio: AudioStreamPlayer


func _ready() -> void:
	var json := JSON.new()
	if json.parse(FileAccess.get_file_as_string("res://animation.json")) != OK:
		_fail("Cannot read animation.json: %s" % json.get_error_message())
		return
	if not json.data is Dictionary:
		_fail("Expected an animation object in animation.json.")
		return
	var animation: Dictionary = json.data
	_fps = int(animation.get("fps", 0))
	_canvas_size = Vector2(animation.get("width", 0), animation.get("height", 0))
	_shots = animation.get("shots", [])
	if _fps < 1 or _canvas_size.x < 1 or _canvas_size.y < 1 or _shots.is_empty():
		_fail("animation.json must specify a positive width, height, fps and at least one shot.")
		return
	_movie = OS.has_feature("movie")
	if _movie and get_window().content_scale_size != Vector2i(_canvas_size):
		_fail("Set the project viewport width and height to match animation.json for Movie Maker.")
		return
	get_window().content_scale_size = Vector2i(_canvas_size)
	var frames := 0
	for shot in _shots:
		if int(shot.frames) < 1 or shot.layers.is_empty():
			_fail("Shot %s must have frames and layers." % shot.shot_id)
			return
		frames += int(shot.frames)
		for layer in shot.layers:
			if layer.keyframes.is_empty():
				_fail("Shot %s has a layer with no keyframes." % shot.shot_id)
				return
			if _textures.has(layer.file):
				continue
			var image := Image.load_from_file("res://" + layer.file)
			if image == null or image.is_empty():
				_fail("Cannot read layer image %s." % layer.file)
				return
			_textures[layer.file] = ImageTexture.create_from_image(image)

	_total_frames = frames
	if not _movie and animation.get("soundtrack") is Dictionary:
		var stream := AudioStreamWAV.load_from_file("res://" + animation.soundtrack.file)
		if stream == null:
			_fail("Cannot read soundtrack WAV.")
			return
		stream.loop_mode = AudioStreamWAV.LOOP_FORWARD
		_audio = AudioStreamPlayer.new()
		_audio.stream = stream
		add_child(_audio)
		_audio.play()
	set_process_unhandled_key_input(not _movie)
	print("Forge Studios Animation: %d shots, %d frames at %d fps, %dx%d" % [
		_shots.size(), _total_frames, _fps, int(_canvas_size.x), int(_canvas_size.y)
	])


func _fail(message: String) -> void:
	push_error(message)
	set_process(false)
	set_process_unhandled_key_input(false)
	get_tree().quit(1)


func _process(delta: float) -> void:
	if _movie:
		_show_frame(mini(_movie_frame, _total_frames - 1))
		_movie_frame += 1
	elif not _paused:
		if _audio:
			_preview_time = fposmod(_audio.get_playback_position(), float(_total_frames) / _fps)
		_show_frame(mini(int(_preview_time * _fps), _total_frames - 1))
		_preview_time = fposmod(_preview_time + delta, float(_total_frames) / _fps)


func _unhandled_key_input(event: InputEvent) -> void:
	if not event is InputEventKey or not event.pressed or event.echo:
		return
	match event.keycode:
		KEY_SPACE:
			_paused = not _paused
			if _audio:
				_audio.stream_paused = _paused
		KEY_R:
			_preview_time = 0.0
			if _audio:
				_audio.seek(0.0)
			_show_frame(0)
		KEY_ESCAPE:
			get_tree().quit()


func _show_frame(frame: int) -> void:
	if frame == _current_frame:
		return
	_current_frame = frame
	if frame < _shot_start:
		_shot_index = 0
		_shot_start = 0
	while frame >= _shot_start + int(_shots[_shot_index].frames):
		_shot_start += int(_shots[_shot_index].frames)
		_shot_index += 1
	_shot_frame = frame - _shot_start
	queue_redraw()


func _draw() -> void:
	if _total_frames == 0:
		return
	for layer in _shots[_shot_index].layers:
		var texture: Texture2D = _textures[layer.file]
		var values := _sample(layer.keyframes, _shot_frame)
		var image_size := texture.get_size()
		var cover := maxf(_canvas_size.x / image_size.x, _canvas_size.y / image_size.y)
		var size := image_size * (cover * values.z)
		var center := Vector2(values.x, values.y) * _canvas_size
		var rect := Rect2(center - size / 2.0, size)
		draw_texture_rect(texture, rect, false, Color(1.0, 1.0, 1.0, values.w))


func _sample(keyframes: Array, frame: int) -> Vector4:
	var left: Dictionary = keyframes[0]
	if frame <= int(left.frame):
		return _transform(left)
	for index in range(1, keyframes.size()):
		var right: Dictionary = keyframes[index]
		if frame <= int(right.frame):
			var fraction := float(frame - int(left.frame)) / float(right.frame - left.frame)
			return _transform(left).lerp(_transform(right), fraction)
		left = right
	return _transform(left)


func _transform(keyframe: Dictionary) -> Vector4:
	return Vector4(keyframe.x, keyframe.y, keyframe.scale, keyframe.opacity)
