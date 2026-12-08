# Offline engine animation

Forge Studios can project a current EpisodePackage into portable Godot and
Unreal Engine projects. The projects use the same PNG layers, keyframes, frame
count, and hard cuts. Once the layers and motion sheet are authored, later
exports and renders run deterministically from files. Routine rerenders require
no creative agent, provider credentials, or metered video calls.

The EpisodePackage still owns shot order, approvals, and narrative intent.
`animation.json` is a draft execution projection. It records each shot's approved
boundary IDs, exact prompts, ordered references, timing, used layer assets, and
checksums. The runtime plays the explicit keyframes. A shot with no motion entry
holds the approved opening still. For a `start_and_end` shot, the approved end is
also shown on its last frame. Author the motion leading into that frame in the
sheet. For an inherited start, both adjoining frames use the same approved image
and the same fit. A render stays in draft review until accepted separately.

## Build a project

Use FFmpeg and FFprobe with the existing package validator and canonical manifest.

```sh
forge-studios animation-export \
  --package episode-package.json \
  --asset-manifest ../forge-born/assets/forge-born.yaml \
  --asset-root ../forge-assets \
  --motion motion.json --art-manifest animation-art.json \
  --resolution 960x540 --fps 24 \
  --out animation-projects
```

Omit the two motion arguments for a proof from approved stills. Both engines are
exported by default. Select one with `--engine godot` or `--engine unreal`.
The output path must be new. Each generated directory is portable with its
`animation.json` and `media/` directory. If `--approved-clip-audio` is supplied,
each shot uses the approved clip's actual duration and reuses that clip's
existing audio. Add `--preserve-authored-timing` with that flag to retain
each package shot duration and fit the approved clip audio to the slot using
pitch-preserving time stretch. The exporter bundles a combined
`soundtrack.wav` and records the chosen timing source and audio tempo. The
default is silent playback at the package's authored durations.

The motion sheet names the episode, its shot IDs, and the approved starting
asset ID for each edited shot. Omitting a layer's `asset_id` selects that
shot's approved start. Use stable asset IDs for reusable props, effects, and
transparent character parts. Supply new draft art in an asset manifest with
`kind: asset_manifest`, an `assets` list, and a distinct `asset_id` and
`storage_key` per layer. Storage keys are relative to the supplied asset root.
Use `source_asset_ids` to record derivation from existing art.

```json
{
  "episode_id": "s01e01_awakening",
  "shots": {
    "jump_down": {
      "start_asset_id": "start_jump_down",
      "layers": [
        {
          "keyframes": [
            { "at": 0 },
            { "at": 0.8, "x": 0.49, "y": 0.5, "scale": 1.08 }
          ]
        }
      ]
    }
  }
}
```

Layers are drawn bottom to top. `at` runs from 0 to 1 across the shot. The first
and last key values hold outside their intervals. Interpolation is linear between
keys. `x` and `y` are normalized image centers with 0.5 at the viewport center.
`scale` multiplies aspect-preserving cover fit and `opacity` runs from 0 to 1.
Use an opaque background with sufficient overscan to avoid exposing the black
canvas when translating or scaling it. Full-canvas transparent PNGs make it
straightforward to align separately animated parts with the opening art.

## Godot preview and capture

Use Godot 4.6 with a graphical display. On a Linux machine without a display,
the same command can run under `xvfb-run -a` with software OpenGL.

```sh
godot --path animation-projects/godot
```

Space pauses, R restarts, and Escape closes the preview. With bundled audio,
preview playback follows the soundtrack. Capture uses a fixed frame clock and
the encoder applies the checked soundtrack to the result.

```sh
project=animation-projects/godot
fps=$(jq -r .fps "$project/animation.json")
frames=$(jq -r .total_frames "$project/animation.json")
mkdir godot-frames
godot --path "$project" --disable-vsync --write-movie "$PWD/godot-frames/frame.png" \
  --fixed-fps "$fps" --quit-after "$frames"
forge-studios animation-encode --project "$project" --frames godot-frames --out godot-review.mp4
```

For a faster draft, use `--write-movie "$PWD/godot-draft.avi"` and then
`animation-encode --project "$project" --movie godot-draft.avi --out godot-review.mp4`.
AVI uses lossy MJPEG. Use PNG for lossless frame output or captures expected to
exceed Godot's AVI size limit. [Godot Movie Maker documentation](https://docs.godotengine.org/en/4.6/tutorials/animation/creating_movies.html)

## Unreal preview and capture

Follow the README in the exported Unreal project to build with a local UE5
installation and run at the exact bundle resolution. The project can play the
visual timeline, capture one specified frame, or request an entire numbered PNG
sequence. Use the same `animation-encode --frames` command afterward for the
comparison MP4. The Unreal project was source-reviewed without a native build or
capture on the development host.

## Compare native captures

Run the audit against the matching project and the encoded MP4. Use the
capture from the other engine as the optional reference when both exist.

```sh
forge-studios animation-audit --project animation-projects/unreal \
  --video unreal-review.mp4 --reference-video godot-review.mp4 \
  --out unreal-review.json
```

The report checks capture dimensions, frame count and frame rate. It lists the
rendered shot ranges, compares each available approved boundary with the
corresponding captured frame, and records frame differences at the start,
middle and end of each shot against an optional comparison capture. Small
differences can come from engine filtering and video compression. Review motion
and story beats against the full cut as well as the sampled report.

## Register captures as shot candidates

An encoded capture can enter the normal review pipeline. `render-import`
reads the bundle's shot lengths, verifies the video's size, rate and frame
count, splits it at the shot boundaries, and registers each part as a
`generated_clip` candidate. Approve takes with `approve --kind clip`; Filmmaker
then assembles them like any other clip.

```sh
forge-studios render-import --package episode-package.json \
  --render-manifest animation-projects/godot/animation.json \
  --video godot-review.mp4 --asset-root ../forge-assets
```

The Blender episode cut uses the same command with its `.render.json`
manifest. See [the Blender example](../examples/blender_ember/README.md).

## Reuse in apps and VR

The shared work is the layer art, stable asset IDs, and timed actions. A 2D app
can reuse the playback scene or embed the rendered clip. The pilot's artwork
also lends itself to a virtual screen or layered set dressing in a 3D app.
Walk-around VR and 3D character animation require geometry, depth, materials,
rigs, and an XR scene. The two current project templates use flat image
composition and have no XR configuration. [Godot XR setup](https://docs.godotengine.org/en/stable/tutorials/xr/setting_up_xr.html)

## Articulated Ember screen test

[The Ember Godot project](../examples/godot_ember/README.md) contains a
separate hand-built 3D character rig and a clearing scene based on Episode 1.
Its distance-driven four-beat gait articulates each quadruped leg and plants
its paws on level ground. Run the scene to inspect the native walk or
instantiate the character in another Godot project.
