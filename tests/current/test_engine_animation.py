from __future__ import annotations

import base64
import shutil
import subprocess
import wave

import pytest

from forge_studios.contracts import AssetRecord, EpisodePackage, Shot
from forge_studios.engine_animation import (
    encode_animation_capture,
    export_animation_projects,
)
from forge_studios.io import load_json, save_json

_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="animation export requires FFmpeg")
def test_export_inherits_exact_approved_end_with_shared_assets(tmp_path):
    art = tmp_path / "art"
    art.mkdir()
    (art / "opening.png").write_bytes(_PNG)
    (art / "destination.png").write_bytes(_PNG)
    manifest = save_json(tmp_path / "assets.json", {
        "kind": "asset_manifest",
        "assets": [{"asset_id": key, "storage_key": f"{key}.png"} for key in ("opening", "destination")],
    })
    package = EpisodePackage(
        production_id="production", episode_id="episode", show_id="show", title="Title", arc="Arc",
        target_duration_seconds=2,
        assets=[
            AssetRecord(asset_id="opening", kind="start_frame", uri="asset://opening", status="approved"),
            AssetRecord(asset_id="destination", kind="end_frame", uri="asset://destination", status="approved"),
        ],
        shots=[
            Shot(shot_id="first", duration_seconds=1, site_id="site", start_frame_prompt="opening",
                 end_frame_prompt="destination", video_prompt="Move.", approved_start_frame_asset_id="opening",
                 approved_end_frame_asset_id="destination", reference_asset_ids=["opening", "destination"]),
            Shot(shot_id="second", duration_seconds=1, site_id="site", start_frame_prompt="inherited",
                 video_prompt="  Continue.\n", inherits_start_from_shot_id="first"),
        ],
    )
    source = save_json(tmp_path / "episode.json", package)
    original = source.read_bytes()
    motion = save_json(tmp_path / "motion.json", {
        "episode_id": "episode",
        "shots": {"second": {"start_asset_id": "destination", "layers": [
            {"keyframes": [{"at": 0, "x": 0.6}, {"at": 1, "x": 0.7}]},
        ]}},
    })

    projects = export_animation_projects(
        source, out=tmp_path / "projects", asset_root=art, asset_manifest=manifest,
        motion_path=motion, width=640, height=360, fps=12,
    )

    bundle = load_json(projects / "godot" / "animation.json")
    assert bundle == load_json(projects / "unreal" / "animation.json")
    assert source.read_bytes() == original
    assert bundle["total_frames"] == 24
    first, second = bundle["shots"]
    assert first["reference_asset_ids"] == ["opening", "destination"]
    assert second["video_prompt"] == "  Continue.\n"
    assert first["layers"][-1]["asset_id"] == second["layers"][-1]["asset_id"] == "destination"
    assert first["layers"][-1]["keyframes"][-1] == {
        "frame": 11, "x": 0.5, "y": 0.5, "scale": 1.0, "opacity": 1.0,
    }
    assert second["layers"][-1]["keyframes"][0] == {
        "frame": 0, "x": 0.5, "y": 0.5, "scale": 1.0, "opacity": 1.0,
    }
    assert len(list((projects / "godot" / "media").iterdir())) == 1
    assert "viewport_width=640" in (projects / "godot" / "project.godot").read_text()


def test_encode_fails_before_output_for_incomplete_capture(tmp_path):
    save_json(tmp_path / "animation.json", {
        "kind": "forge_studios_animation", "total_frames": 2, "fps": 24, "width": 2, "height": 2,
    })
    frames = tmp_path / "frames"
    frames.mkdir()
    (frames / "frame00000000.png").write_bytes(_PNG)
    output = tmp_path / "draft.mp4"
    with pytest.raises(ValueError, match="expected 2 consecutively numbered"):
        encode_animation_capture(tmp_path, frames, output)
    assert not output.exists()


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="animation requires FFmpeg")
def test_reused_clip_audio_can_follow_authored_shot_duration(tmp_path):
    start = tmp_path / "start.png"
    start.write_bytes(_PNG)
    clip = tmp_path / "approved.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=16x16:rate=12:duration=1",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:v", "mpeg4", "-c:a", "aac", str(clip)],
        check=True,
    )
    manifest = save_json(tmp_path / "assets.json", {"kind": "asset_manifest", "assets": []})
    package = save_json(tmp_path / "episode.json", EpisodePackage(
        production_id="production", episode_id="episode", show_id="show", title="Title", arc="Arc",
        target_duration_seconds=2,
        assets=[
            AssetRecord(asset_id="start", kind="start_frame", uri=str(start), status="approved"),
            AssetRecord(asset_id="clip", kind="clip", uri=str(clip), status="approved"),
        ],
        shots=[Shot(shot_id="first", duration_seconds=2, site_id="site", start_frame_prompt="opening",
                    video_prompt="Hold.", approved_start_frame_asset_id="start", approved_clip_asset_id="clip")],
    ))
    for preserve, frames, tempo, timing_source in (
        (False, 12, 1.0, "approved_clip"),
        (True, 24, 0.5, "episode_package"),
    ):
        output = export_animation_projects(
            package, out=tmp_path / timing_source, asset_root=tmp_path, asset_manifest=manifest,
            engines=("godot",), fps=12, approved_clip_audio=True, preserve_authored_timing=preserve,
        ) / "godot"
        exported = load_json(output / "animation.json")
        assert exported["timing_source"] == timing_source
        assert exported["total_frames"] == frames
        assert exported["shots"][0]["audio_tempo"] == tempo
        assert exported["shots"][0]["authored_duration_seconds"] == 2
        with wave.open(str(output / "soundtrack.wav")) as audio:
            assert audio.getnframes() / audio.getframerate() == frames / 12
