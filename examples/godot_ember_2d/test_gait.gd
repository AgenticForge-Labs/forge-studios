extends SceneTree
## Check all four animated contacts in a scaled instance on the screen.

const Rig = preload("res://addons/forge_born_2d/ember.gd")
const Scene = preload("res://addons/forge_born_2d/ember.tscn")
const SCALE := 1.38
const FLOOR := 425.0
const EPSILON := 0.0002

func _initialize() -> void:
	call_deferred("_check")


func _check() -> void:
	var dragon := Scene.instantiate() as Rig
	dragon.scale = Vector2.ONE * SCALE
	root.add_child(dragon)
	var previous := PackedVector2Array()
	var lifted := [false, false, false, false]
	var planted := [false, false, false, false]
	var minimum_support := 4
	var max_slip := 0.0
	for frame in range(601):
		var travel := Rig.STRIDE * 5.0 * float(frame) / 600.0
		dragon.position = Vector2(217.0 + travel * SCALE, FLOOR)
		dragon.pose_at(travel, float(frame) / 120.0)
		var paws := dragon.paw_positions()
		var support := 0
		for index in range(paws.size()):
			var ground := FLOOR + (Rig.FAR_GROUND * SCALE if index < 2 else 0.0)
			var paw := paws[index]
			if paw.y < ground - 10.0:
				lifted[index] = true
			if absf(paw.y - ground) < EPSILON:
				planted[index] = true
				support += 1
				if not previous.is_empty() and absf(previous[index].y - ground) < EPSILON:
					max_slip = maxf(max_slip, absf(paw.x - previous[index].x))
			if paw.y > ground + EPSILON:
				push_error("A paw crossed its floor line.")
				quit(1)
				return
		minimum_support = mini(minimum_support, support)
		previous = paws
	if lifted.has(false) or planted.has(false) or minimum_support < 2 or max_slip > EPSILON:
		push_error("The gait missed a swing, lost support, or slid %.6f px." % max_slip)
		quit(1)
		return
	print("All four paws lift and plant. Minimum support: %d. Max stance drift: %.6f px." % [minimum_support, max_slip])
	quit()
