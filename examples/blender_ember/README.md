# Print-derived Ember in Blender

This eight-second screen test adapts Ember’s approach to the Rune Stone in
Episode 1. The two shots cover a short walk and a closer inspection. The sample
is silent. The full 3D cut uses Blender geometry for the clearing, vegetation,
and carved Rune Stone, with the same print-derived character and animation as
the painted-stage cut.

## Full 3D clearing

Append **Ember · Print-derived character**, **Woodland · terrain and
vegetation**, or **Rune Stone · reusable prop** from the full 3D project to
reuse them in another Blender file. The stone has a closed mesh with a carved
flame and recessed socket. Lights, mist, and the animated camera are grouped
under **Cinematography**.

To build the set, open the saved print-derived Blender project in background
mode and run the clearing builder:

```sh
blender -b /absolute/input/ember-rune-stone.blend --python-exit-code 1 \
  --python examples/blender_ember/build_clearing_3d.py -- \
  --out /absolute/output/ember-rune-stone-3d.blend
```

The same frame-render and FFmpeg commands below apply to the full 3D project.

## Awakening episode cut

`build_episode.py` stages the ten ordered shots from the current production
`EpisodePackage` using the saved full 3D clearing as its source. The project
adds the Fire Forge and southern trail, and keeps the character, woodland,
trail, and stone structures in reusable collections. Shot names appear on
the Blender timeline. The default output is a 75-second cut at 24 fps and
1920x1080 with EEVEE ray tracing, motion blur, and depth of field that tracks
Ember's head. It includes local guide dialogue, woodland ambience, footsteps,
and activation sound. Use `--preview` for a fast 960x540 draft, or
`--fps`, `--resolution` and `--samples` to choose explicit settings. Shot
durations must be whole frames at the chosen rate.

### Lip sync

`mix_episode.py` writes `soundtrack.lipsync.json` beside the WAV. The cue
sheet is measured from the exact speech samples in the mix, at 100 Hz:
`open` follows the loudness envelope with local syllable contrast,
spectral brightness separates `wide` (spread vowels, sibilants) from
`round` shapes, and `accent` marks stressed onsets. Cues lead the audio by
60 ms, which reads as in sync on screen. The mixer fails if a line would run
past its shot or overlap the previous line.

The build adds an on-model mouth line across the snout (canon Ember has one;
the print surface does not). It is projected onto the print surface, copies
the snout's skin weights, and has `Open`, `Wide` and `Round` shape keys. A
matching `Jaw open` key drops the chin, and stressed syllables dip the head so
dialogue still reads when the camera sees Ember from behind. With `--audio`,
the build requires the matching cue sheet and checks its soundtrack checksum.
Without dialogue audio the mouth stays at rest.

### Render and register shot candidates

From Forge Studios, set `output` to a new writable directory. One frame takes
about 5 seconds at the default settings on the development host (about
2.5 hours for the episode) and under a second with `--preview`.

```sh
episode=../forge-assets/forge-born/episodes/s01e01_awakening
package="$episode/production-01/episode-package.json"
source="$episode/animation-pilot/candidates/ember-blender-full-3d/ember-rune-stone-3d.blend"
mkdir -p "$output/frames"
python3 examples/blender_ember/mix_episode.py --package "$package" --out "$output/soundtrack.wav"
blender -b "$source" --python-exit-code 1 --python examples/blender_ember/build_episode.py -- \
  --package "$package" --audio "$output/soundtrack.wav" --out "$output/awakening.blend"
blender -b "$output/awakening.blend" -o "$output/frames/frame_" -a
ffmpeg -framerate 24 -i "$output/frames/frame_%04d.png" -i "$output/soundtrack.wav" \
  -c:v libx264 -crf 16 -pix_fmt yuv420p -c:a aac -b:a 192k -shortest \
  -movflags +faststart "$output/awakening-blender.mp4"
forge-studios render-import --package "$package" \
  --render-manifest "$output/awakening.render.json" --video "$output/awakening-blender.mp4" \
  --asset-root ../forge-assets
```

The build writes `awakening.render.json` with each shot's frame range and the
project, soundtrack and lip-sync checksums. `render-import` checks the video
against it, splits it at the shot boundaries, and registers one
`generated_clip` candidate per shot with an attempt record, in the episode's
normal candidates directory. From there the usual pipeline applies:
`forge-studios plan` lists the clips for review, `approve --kind clip`
selects takes (shot by shot, so Blender takes can sit beside provider takes),
and `render`/`finish` assemble the approved clips in package order and add
the end card and music. The episode fade belongs to finishing, so the encode
above no longer adds one. The guide voice requires an FFmpeg build with the
Flite filter.

## Character source

The figure comes from `blue-dragon-mesy-8-15-2026-v3.3mf` in the local
`agentic-forge-data` workspace. It is a single seated Bambu Studio model
with four painted filament regions. The build imports that mesh, moves its
origin from the printer coordinates to ground level, and reduces the
triangle count for animation. The copper-red finish keeps the print's
body, armor, ivory, and eye regions. Triangles with mixed paint get the body
material. Each Blender material records its original filament hex value.
The character records the print filename and SHA-256.

The print-informed walk uses a forward body lean and four separate
two-bone IK chains. The arms, head, wings, and tail are editable in the
armature. The print has a compact seated silhouette, so the animation
uses a short stride and returns to a sit during the close shot.

Open the `.blend` file and play the timeline. To reuse the character, append
the **Ember · Print-derived character** collection from the `.blend`.
It includes the mesh, materials, rig and keyframed approach action.
The painted-stage project packs both painted images.

## Rebuild the painted-stage project and render

Run with Blender 5.3 and FFmpeg. From Forge Studios:

```sh
art=../forge-assets/forge-born/episodes/s01e01_awakening/animation-pilot/candidates/ember-2d-cel
blender -b --factory-startup --python-exit-code 1 --python examples/blender_ember/build_scene.py -- \
  --print /home/larry/agentic-forge-data/blue-dragon-mesy-8-15-2026-v3.3mf \
  --background "$art/painted_clearing.png" --stone "$art/painted_rune.png" \
  --out /absolute/output/ember-rune-stone.blend
mkdir /absolute/output/frames
blender -b /absolute/output/ember-rune-stone.blend -o /absolute/output/frames/frame_ -a
ffmpeg -framerate 24 -i /absolute/output/frames/frame_%04d.png -an \
  -c:v libx264 -crf 18 -pix_fmt yuv420p -movflags +faststart /absolute/output/ember-rune-stone.mp4
```
