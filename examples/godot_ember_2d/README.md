# Ember in 2D

Open this directory in Godot 4.6 and run the main scene. The 12-second
test adapts Ember's approach to the Rune Stone from Episode 1's
`rune_stone_investigation` shot. References were
`asset_ember_canonical`, `asset_ember_side_walking_right`, and
`asset_rune_stone_establishing`. The shot covers the walk, stop, and
inspection of the dormant carving. The sample is silent. Ember uses cel
shading and separate character poses, with a wide approach followed by a
closer reaction. Godot renders the film grain and lighting treatment.

Space pauses, R restarts, Tab toggles the joint display, and Escape closes
the scene. The closer shot begins after Ember stops.

Ember, the woodland, and the rune stone are separate scenes. The
[asset guide](addons/forge_born_2d/README.md) explains how to copy them into
another project, customize instances in the Inspector, and play the gait.

## Painted assets

The downloadable project includes two painted PNGs. In a source-only
checkout, the vector artwork displays until the painted files are staged
into `addons/forge_born_2d/art/`. The Forge Assets copies are under
`forge-born/episodes/s01e01_awakening/animation-pilot/candidates/ember-2d-cel/`.
Copy `painted_clearing.png` and `painted_rune.png` from there to the art
directory. Both were created with the built-in ImageGen tool. The exact
prompts are in the same art directory.

## Capture and verify

```sh
godot --headless --path . --script res://test_gait.gd
godot --path . --disable-vsync --write-movie "$PWD/ember-2d.avi" \
  --fixed-fps 24 --quit-after 288
ffmpeg -i ember-2d.avi -an -c:v libx264 -crf 18 -pix_fmt yuv420p \
  -movflags +faststart ember-2d.mp4
```

[Godot Movie Maker documentation](https://docs.godotengine.org/en/4.6/tutorials/animation/creating_movies.html)
