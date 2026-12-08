# Unreal Engine 5 offline player

This source project reads `animation.json` and its PNG `media/` files from the
project directory. It draws layers in their supplied order, interpolates the
local shot keyframes linearly, and holds the final frame. The project requires a
locally installed Unreal Engine 5 with C++ build tools. No provider or network
connection is used. Engine binaries are not included.

On Linux, with `UE` pointing to an installed engine and from the exported project
folder, build and play at the dimensions in `animation.json`:

```sh
width=$(jq -r .width animation.json)
height=$(jq -r .height animation.json)
"$UE/Engine/Build/BatchFiles/Linux/Build.sh" ForgeAnimationEditor Linux Development -Project="$PWD/ForgeAnimation.uproject" -WaitMutex
"$UE/Engine/Binaries/Linux/UnrealEditor" "$PWD/ForgeAnimation.uproject" -game -windowed -ResX="$width" -ResY="$height"
```

These commands use `jq` to set the viewport from the bundle. EngineAssociation
is a suggested 5.4
version and can be updated for another installed UE5 release. Build tools and
engine setup follow the installed engine's instructions.

For a single zero-based global frame, use a fixed frame and a screenshot path:

```sh
"$UE/Engine/Binaries/Linux/UnrealEditor" "$PWD/ForgeAnimation.uproject" -game -windowed -ResX="$width" -ResY="$height" -ForgeFrame=0 -ForgeCapture="$PWD/frame.png"
```

The screenshot is requested after the fixed frame is drawn; close the player
after it appears. This is an interactive viewport screenshot, not a headless
movie renderer. Its actual dimensions depend on the viewport and window manager;
verify output dimensions before using the capture. The player does not produce
a video file or modify the source package.

To capture the complete episode without interaction, provide a new empty output
directory. The player requests each screenshot only after drawing that frame,
waits for its screenshot-processed callback, and exits after the final frame:

```sh
"$UE/Engine/Binaries/Linux/UnrealEditor" "$PWD/ForgeAnimation.uproject" -game -windowed -ResX="$width" -ResY="$height" -ForgeRender="$PWD/rendered-frames" -unattended -nosplash
```

Frames are named `frame00000000.png`, `frame00000001.png`, and so on. The
actual viewport must equal the bundle width and height; capture fails if it
does not. The player preserves any existing frame files. An active graphical
display and working Unreal renderer are required. This source template awaits a
smoke test with an installed Unreal Engine. Keep `animation.json` and `media/`
alongside the `.uproject` when moving the project. Use the project-based
command above for the capture.

To encode the rendered frames and compare with a Godot capture of the same
timeline:

```sh
forge-studios animation-encode --project . --frames rendered-frames --out unreal-review.mp4
forge-studios animation-audit --project . --video unreal-review.mp4 \
  --reference-video /path/to/godot-review.mp4 --out unreal-review.json
```
