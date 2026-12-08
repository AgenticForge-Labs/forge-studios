# Ember 3D walk test

Open this directory as a Godot 4.6 project and run the main scene. Ember walks
across the clearing, stops at the Rune Stone, and looks into its empty socket.
The 12-second test adapts the approach beat of Episode 1’s
`rune_stone_investigation` shot. It uses a new stylized 3D model and set. Asset
references used for design were `asset_ember_canonical`,
`asset_ember_side_walking_right`, and `asset_rune_stone_establishing`.

Space pauses, R restarts, Tab switches to the side camera, and Escape closes
the project. The film sample is silent and covers the approach beat.

## Reuse the character

Copy `rig/` into the root of a Godot project and instantiate `rig/ember.tscn`.
The rig constructs its meshes and joints in Godot. It has separate thigh, knee,
shin and paw controls on all four legs, plus wing, tail, eye and head motion.
Local +X is forward, +Y is up, and the floor is at local Y=0. The scene root is
the character's ground origin.

Move the root with your own controller or timeline, then call
`pose_at(travel, seconds, walk_weight, attention)`. Pass the distance the root
has traveled forward in meters as `travel`. Increase it by the same amount
you move the root along its local forward axis. Pass elapsed seconds for
breathing, blinking and tail movement. Blend `walk_weight` between 0 and 1
for idle-to-walk transitions. `attention` ranges from 0 to 1 and leans the
head toward the target used in this test. The gait is tuned for level ground
and forward travel. A game can use its own collision or navigation controller
to drive it. Turning foot placement, uneven ground and lip sync would each
need additional controls.

During a steady walk, the stance calculation keeps the contact paw at its
world location while the body moves. The other paws swing independently on a
four-beat cycle. The two-link leg solve places the knees between their hips
and their paw targets.

## Verify and capture

Run the gait check with Godot. It samples each paw over five cycles and
checks lifting, floor contact, drift during stance and idle placement.

```sh
godot --headless --path . --script res://screen_test/test_gait.gd
```

Capture the shot with Godot Movie Maker. On Linux, `xvfb-run -a` can provide a
display when needed.

```sh
godot --path . --disable-vsync --write-movie "$PWD/ember-walk.avi" \
  --fixed-fps 24 --quit-after 288
ffmpeg -i ember-walk.avi -an -c:v libx264 -crf 18 -pix_fmt yuv420p \
  -movflags +faststart ember-walk.mp4
```

Append `-- --side` to the Godot capture command for the side camera.
[Godot Movie Maker documentation](https://docs.godotengine.org/en/4.6/tutorials/animation/creating_movies.html)
