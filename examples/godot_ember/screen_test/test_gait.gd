extends SceneTree
## Run headless. Checks actual paw world transforms rather than root displacement alone.

const EmberScene = preload("res://rig/ember.tscn")
const EmberRig = preload("res://rig/ember.gd")

func _initialize() -> void:
	call_deferred("_check_gait")


func _check_gait() -> void:
	var dragon := EmberScene.instantiate() as EmberRig
	root.add_child(dragon)
	var previous: Array[Vector3] = []
	var lifted := [false, false, false, false]
	var planted := [false, false, false, false]
	var max_slip := 0.0
	var minimum_support := 4
	var samples := 720
	for sample in range(samples + 1):
		var travel := float(sample) / samples * EmberRig.STRIDE * 5.0
		dragon.position.x = travel
		dragon.pose_at(travel, sample / 120.0)
		var paws := dragon.paw_positions()
		var support := 0
		for index in range(paws.size()):
			var paw := paws[index]
			var is_grounded := absf(paw.y - EmberRig.PAW_Y) < 0.00001
			if is_grounded:
				planted[index] = true
				support += 1
				if not previous.is_empty() and absf(previous[index].y - EmberRig.PAW_Y) < 0.00001:
					max_slip = maxf(max_slip, paw.distance_to(previous[index]))
			if paw.y > EmberRig.PAW_Y + 0.10:
				lifted[index] = true
			if paw.y < EmberRig.PAW_Y - 0.00001:
				push_error("Paw moved below its floor target.")
				quit(1)
				return
		minimum_support = mini(minimum_support, support)
		previous = paws
	if minimum_support < 2 or max_slip > 0.00001 or lifted.has(false) or planted.has(false):
		push_error("Walk lost support, missed a swing, or slipped during a stance: %.7f m." % max_slip)
		quit(1)
		return
	dragon.pose_at(0.0, 0.0, 0.0)
	for paw in dragon.paw_positions():
		if not is_equal_approx(paw.y, EmberRig.PAW_Y):
			push_error("Idle left a paw above the floor.")
			quit(1)
			return
	print("Four paws lift and plant over five cycles. Minimum support: %d. Maximum stance slip: %.7f m." % [minimum_support, max_slip])
	quit()
