from __future__ import annotations

import shutil
import subprocess

import pytest

from forge_studios.contracts import AssetRecord, EpisodePackage, Shot
from forge_studios.director import plan_work
from forge_studios.filmmaker import resolve_final_media
from forge_studios.io import save_json
from forge_studios.package_ops import approve_asset
from forge_studios.render_import import import_render

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="render import requires FFmpeg"
)


def _package() -> EpisodePackage:
    return EpisodePackage(
        production_id="production", episode_id="episode", show_id="show", title="Title", arc="Arc",
        target_duration_seconds=2,
        assets=[AssetRecord(asset_id="ref_a", kind="reference_image", uri="asset://ref_a", status="canon"),
                *(AssetRecord(asset_id=f"start_{i}", kind="start_frame", uri=f"asset://start_{i}", status="approved")
                  for i in (1, 2))],
        shots=[
            Shot(shot_id="first", duration_seconds=1, site_id="site", start_frame_prompt="a",
                 video_prompt="  Exact prompt.\n", reference_asset_ids=["ref_a"],
                 approved_start_frame_asset_id="start_1"),
            Shot(shot_id="second", duration_seconds=1, site_id="site", start_frame_prompt="b",
                 video_prompt="Second.", approved_start_frame_asset_id="start_2"),
        ],
    )


def _render(tmp_path, *, frames=24, fps=12, audio=True):
    video = tmp_path / "episode.mp4"
    inputs = ["-f", "lavfi", "-i", f"testsrc2=size=64x36:rate={fps}:duration={frames / fps}"]
    if audio:
        inputs += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={frames / fps}"]
    subprocess.run(["ffmpeg", "-v", "error", *inputs, "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    *(["-c:a", "aac"] if audio else []), "-shortest", str(video)], check=True)
    manifest = save_json(tmp_path / "episode.render.json", {
        "kind": "forge_studios_render", "engine": "blender", "engine_version": "5.3.0",
        "render_engine": "BLENDER_EEVEE", "episode_id": "episode", "width": 64, "height": 36,
        "fps": fps, "frame_start": 1, "total_frames": 24, "lipsync_sha256": "abc",
        "shots": [{"shot_id": "first", "first_frame": 0, "frames": 12},
                  {"shot_id": "second", "first_frame": 12, "frames": 12}],
    })
    return video, manifest


def test_render_becomes_reviewable_clip_candidates_for_existing_pipeline(tmp_path):
    package = _package()
    video, manifest = _render(tmp_path)
    root = tmp_path / "assets"
    out = root / "show" / "candidates"

    assets = import_render(package, render_manifest=manifest, video=video, output_dir=out, asset_root=root)

    assert [a.shot_id for a in assets] == ["first", "second"]
    first = package.find_shot("first")
    assert first.candidate_clip_asset_ids == [assets[0].asset_id]
    assert first.video_prompt == "  Exact prompt.\n"
    clip = assets[0]
    assert clip.status == "candidate" and clip.kind == "generated_clip" and clip.provider == "blender"
    assert clip.storage_key and clip.storage_key.startswith("show/candidates/")
    assert clip.metadata["render"]["frame_range"] == [0, 11]
    assert clip.metadata["render"]["duration_matches_package"] is True
    assert clip.metadata["render"]["lipsync_sha256"] == "abc"
    assert clip.metadata["retention"] == "draft_local" and clip.metadata["backup_required"] is False
    attempts = package.trace["generation_attempts"]
    assert [a["outcome"] for a in attempts[-2:]] == ["succeeded", "succeeded"]
    assert attempts[-2]["prompt"] == "  Exact prompt.\n" and attempts[-2]["cost_usd"] == 0
    assert any(item.action == "review_clip" for item in plan_work(package))

    # Nothing is approved automatically; once approved, Filmmaker consumes the clips as usual.
    for asset in assets:
        approve_asset(package, asset.shot_id, "clip", asset.asset_id)
    timeline = resolve_final_media(package)
    assert [item["shot_id"] for item in timeline] == ["first", "second"]
    assert all(item["duration_seconds"] == pytest.approx(1, abs=0.05) for item in timeline)


def test_engine_animation_bundle_and_shot_selection(tmp_path):
    package = _package()
    video, _ = _render(tmp_path, audio=False)
    bundle = tmp_path / "godot"
    bundle.mkdir()
    (bundle / "project.godot").write_text("")
    manifest = save_json(bundle / "animation.json", {
        "kind": "forge_studios_animation", "episode_id": "episode", "width": 64, "height": 36,
        "fps": 12, "total_frames": 24, "timing_source": "episode_package",
        "shots": [{"shot_id": "first", "frames": 12}, {"shot_id": "second", "frames": 12}],
    })

    assets = import_render(package, render_manifest=manifest, video=video, output_dir=tmp_path / "out",
                           shot_ids=["second"])

    assert [a.shot_id for a in assets] == ["second"]
    assert assets[0].provider == "godot"
    assert assets[0].metadata["render"]["frame_range"] == [12, 23]
    assert not package.find_shot("first").candidate_clip_asset_ids


def test_mismatched_render_fails_before_registering(tmp_path):
    package = _package()
    video, manifest = _render(tmp_path, frames=20)
    with pytest.raises(ValueError, match="does not match its manifest"):
        import_render(package, render_manifest=manifest, video=video, output_dir=tmp_path / "out")
    assert [a.asset_id for a in package.assets] == ["ref_a", "start_1", "start_2"] and not package.trace.get("generation_attempts")
