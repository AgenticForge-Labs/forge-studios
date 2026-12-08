extends Node2D
## A side-on screen test of Episode 1's approach to the dormant Rune Stone.

const Ember = preload("res://addons/forge_born_2d/ember.gd")
const DURATION := 12.0
const START := 1.18
const WALK_SECONDS := 6.40
const TRAVEL_PIXELS := 382.0
const CHARACTER_SCALE := 1.38
const FLOOR := 425.0

@onready var _dragon: Ember = $Ember2D
@onready var _camera: Camera2D = $Camera2D
@onready var _atmosphere: Node2D = $Atmosphere
var _clock := 0.0
var _paused := false
var _capture := false


func _ready() -> void:
	_capture = OS.has_feature("movie")
	_pose(0.0)


func _process(delta: float) -> void:
	if _capture:
		_pose(_clock)
		_clock = minf(_clock + delta, DURATION)
	elif not _paused:
		_clock = fposmod(_clock + delta, DURATION)
		_pose(_clock)


func _pose(seconds: float) -> void:
	var phase := clampf((seconds - START) / WALK_SECONDS, 0.0, 1.0)
	var ramp := 0.075
	var distance_ratio := (phase - 0.5 * ramp) / (1.0 - ramp)
	if phase < ramp:
		distance_ratio = phase * phase / (2.0 * ramp * (1.0 - ramp))
	elif phase > 1.0 - ramp:
		distance_ratio = 1.0 - (1.0 - phase) ** 2 / (2.0 * ramp * (1.0 - ramp))
	var travelled := TRAVEL_PIXELS * distance_ratio
	var moving := smoothstep(0.0, ramp, phase) * (1.0 - smoothstep(1.0 - ramp, 1.0, phase))
	_dragon.position = Vector2(217.0 + travelled, FLOOR)
	var anticipation := _beat(seconds, 0.57, 0.99, 1.37)
	var inspect := _beat(seconds, 8.05, 9.17, 9.55) * 0.72
	inspect += _beat(seconds, 9.51, 10.04, 10.63)
	var alert := _beat(seconds, 10.27, 10.73, 11.92)
	_dragon.pose_at(travelled / CHARACTER_SCALE, seconds, moving, inspect, anticipation, alert)
	if seconds < 8.05:
		var follow := smoothstep(1.0, 7.5, seconds)
		_camera.zoom = Vector2.ONE * lerpf(1.0, 1.13, follow)
		_camera.position = Vector2(480, 270).lerp(Vector2(522, 284), follow)
	else:
		var settle := smoothstep(8.05, 11.78, seconds)
		_camera.zoom = Vector2.ONE * lerpf(1.56, 1.66, settle)
		_camera.position = Vector2(640, 318).lerp(Vector2(648, 320), settle)
	_atmosphere.set_time(seconds, _dragon.position)


func _beat(seconds: float, start: float, peak: float, end: float) -> float:
	return smoothstep(start, peak, seconds) * (1.0 - smoothstep(peak, end, seconds))


func _unhandled_key_input(event: InputEvent) -> void:
	if _capture or not event is InputEventKey or not event.pressed or event.echo:
		return
	match event.keycode:
		KEY_SPACE:
			_paused = not _paused
		KEY_TAB:
			_dragon.show_joints = not _dragon.show_joints
		KEY_R:
			_clock = 0.0
			_pose(0.0)
		KEY_ESCAPE:
			get_tree().quit()
