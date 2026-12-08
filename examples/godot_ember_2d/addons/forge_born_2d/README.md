# Forge Born 2D assets

Copy the `addons/forge_born_2d` directory into any Godot 4.6 project. Drag
the scenes below into a 2D scene. The folder contains the artwork and scripts
and requires no enabled plugin. The supplied painted PNGs live in the art directory.

| Scene | Placement and controls |
| --- | --- |
| `ember.tscn` | Origin at foot level. Set Coat and Wing Membrane in the Inspector to make a palette variant. Show Joints displays the four leg chains. |
| `woodland.tscn` | 960 × 540 vector set with the path at about Y=425. Change Vegetation Seed for a repeatable layout or clear Show Path for a woodland backdrop. |
| `painted_woodland.tscn` | 960 × 540 painted set with the same ground line. Vertical Crop adjusts placement for a plate whose aspect ratio differs from the stage. |
| `rune_stone.tscn` | Origin at the center of the base. Use Painted Art selects the bundled painted prop. Glyph Tint changes the carving in the vector version. |

Ember initializes at idle. To move him on level ground, move the instance
along local +X and call `pose_at(distance, seconds, walk_weight, attention)`.
The distance is forward travel in the character's own units. Divide world
displacement by the effective scale if the rig is scaled. The last two values
range from 0 to 1. Walk weight blends idle with the gait, while attention
leans the head down to inspect a nearby object.

```gdscript
var distance := 0.0
var clock := 0.0

func _process(delta: float) -> void:
    var step := 55.0 * delta
    distance += step
    clock += delta
    $Ember2D.position.x += step
    $Ember2D.pose_at(distance, clock, 1.0, 0.0)
```

This example assumes an unscaled character. A controller can choose the
speed and stop or advance the distance. The demonstration uses a fixed
four-beat profile gait. Turning foot placement and changing ground heights
would require additional controls.
