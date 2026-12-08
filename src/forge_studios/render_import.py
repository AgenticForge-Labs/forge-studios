"""Register an offline whole-episode render as per-shot clip candidates.

Blender cuts (``forge_studios_render`` manifests) and Godot/Unreal captures
(``forge_studios_animation`` bundles) render an entire episode in one pass.
The rest of Forge Studios works per shot: Director asks for clip review,
``approve --kind clip`` selects a take, and Filmmaker assembles approved clips
in ``package.shots`` order. This module splits the render at its recorded shot
boundaries and registers each part exactly like a provider video candidate, so
the existing review, QA, approval, render and finishing commands apply
unchanged. Nothing is auto-approved and no prompt is altered.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import time
from fractions import Fraction
from pathlib import Path

from .animator.service import ROLE_KIND, _persist_generation_attempt
from .contracts import AssetRecord, EpisodePackage, GenerationAttempt
from .io import load_json
from .storage import sha256_file
from .telemetry import TelemetrySink

RENDER_KINDS = ("forge_studios_render", "forge_studios_animation")


def _run(*command: str) -> str:
    result = subprocess.run(command, check=False, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"{command[0]} failed: {result.stderr.strip()}")
    return result.stdout


def _probe(path: Path) -> dict:
    raw = json.loads(_run(
        "ffprobe", "-v", "error", "-count_packets", "-show_entries",
        "stream=codec_type,width,height,avg_frame_rate,nb_read_packets", "-of", "json", str(path),
    ))
    video = next((s for s in raw.get("streams", []) if s.get("codec_type") == "video"), None)
    if video is None:
        raise ValueError(f"render has no video stream: {path}")
    try:
        return {
            "width": int(video["width"]), "height": int(video["height"]),
            "fps": Fraction(video["avg_frame_rate"]), "frames": int(video["nb_read_packets"]),
            "has_audio": any(s.get("codec_type") == "audio" for s in raw["streams"]),
        }
    except (KeyError, ValueError, ZeroDivisionError):
        raise ValueError(f"render has incomplete video metadata: {path}") from None


def load_render_manifest(path: str | Path) -> dict:
    """Normalize a Blender render manifest or an engine animation bundle."""
    manifest_path = Path(path).expanduser().resolve(strict=True)
    manifest = load_json(manifest_path)
    kind = manifest.get("kind")
    if kind not in RENDER_KINDS:
        raise ValueError(f"{manifest_path} is not a Forge Studios render manifest or animation bundle")
    shots = []
    offset = 0
    for shot in manifest.get("shots", []):
        first = shot.get("first_frame", offset) if kind == "forge_studios_render" else offset
        frames = shot["frames"]
        if not isinstance(frames, int) or frames < 1 or first != offset:
            raise ValueError(f"render shot ranges must be contiguous and non-empty: {shot.get('shot_id')!r}")
        shots.append({"shot_id": shot["shot_id"], "first_frame": first, "frames": frames})
        offset += frames
    if not shots or offset != manifest.get("total_frames"):
        raise ValueError("render shot lengths do not add up to total_frames")
    engine = manifest.get("engine")
    if engine is None:
        project = manifest_path.parent
        engine = "godot" if (project / "project.godot").is_file() else (
            "unreal" if any(project.glob("*.uproject")) else "engine")
    return {
        "path": manifest_path, "kind": kind, "engine": engine,
        "engine_version": manifest.get("engine_version"), "render_engine": manifest.get("render_engine"),
        "episode_id": manifest.get("episode_id"), "width": manifest["width"], "height": manifest["height"],
        "fps": manifest["fps"], "total_frames": offset, "shots": shots,
        "source_package_sha256": manifest.get("source_package_sha256"),
        "sha256": sha256_file(manifest_path),
        "provenance": {key: manifest[key] for key in (
            "project_file", "project_sha256", "samples", "preview", "soundtrack", "lipsync_sha256",
            "timing_source", "retention",
        ) if key in manifest},
    }


def import_render(
    package: EpisodePackage,
    *,
    render_manifest: str | Path,
    video: str | Path,
    output_dir: str | Path,
    asset_root: str | Path | None = None,
    shot_ids: list[str] | None = None,
    crf: int = 16,
    telemetry: TelemetrySink | None = None,
) -> list[AssetRecord]:
    """Split ``video`` into per-shot clip candidates and register them on ``package``."""
    sink = telemetry or TelemetrySink()
    render = load_render_manifest(render_manifest)
    source = Path(video).expanduser().resolve(strict=True)
    if render["episode_id"] and render["episode_id"] != package.episode_id:
        raise ValueError("render manifest targets a different episode")
    package_order = [shot.shot_id for shot in package.shots]
    rendered = [shot["shot_id"] for shot in render["shots"]]
    unknown = set(rendered) - set(package_order)
    if unknown:
        raise ValueError(f"render names shots missing from the package: {sorted(unknown)}")
    if rendered != [shot_id for shot_id in package_order if shot_id in set(rendered)]:
        raise ValueError("render shot order differs from package.shots narrative order")
    selected = list(dict.fromkeys(shot_ids or rendered))
    missing = set(selected) - set(rendered)
    if missing:
        raise ValueError(f"requested shots are not in the render: {sorted(missing)}")

    media = _probe(source)
    fps = render["fps"]
    expected = ((render["width"], render["height"]), Fraction(fps), render["total_frames"])
    actual = ((media["width"], media["height"]), media["fps"], media["frames"])
    if actual != expected:
        raise ValueError(
            f"render video does not match its manifest: expected {expected[2]} frames at {fps} fps and "
            f"{expected[0][0]}x{expected[0][1]}, found {actual[2]} at {float(actual[1]):g} fps and "
            f"{actual[0][0]}x{actual[0][1]}"
        )

    out_dir = Path(output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    root = Path(asset_root).expanduser().resolve() if asset_root else None
    video_sha256 = sha256_file(source)
    ranges = {shot["shot_id"]: shot for shot in render["shots"]}
    model = " ".join(str(v) for v in (render["engine"], render["engine_version"], render["render_engine"]) if v)
    assets = []
    for shot_id in selected:
        shot = package.find_shot(shot_id)
        span = ranges[shot_id]
        first, frames = span["first_frame"], span["frames"]
        seconds = frames / fps
        attempt = GenerationAttempt(
            production_id=package.production_id, episode_id=package.episode_id, shot_id=shot_id,
            role="video", provider=render["engine"], model=model or None, prompt=shot.video_prompt,
            reference_asset_ids=list(shot.reference_asset_ids), cost_usd=0.0,
            metadata={"route": "offline_render", "render_manifest_sha256": render["sha256"],
                      "frame_range": [first, first + frames - 1]},
        )
        _persist_generation_attempt(package, attempt)
        sink.emit("generation_attempt.started", show_id=package.show_id, **attempt.model_dump(mode="json"))
        started = time.perf_counter()
        target = out_dir / f"{shot_id}-{render['engine']}-{attempt.attempt_id.removeprefix('attempt_')[:12]}.mp4"
        try:
            with tempfile.TemporaryDirectory(prefix=".render-import-", dir=out_dir) as scratch:
                temp = Path(scratch) / target.name
                audio = (["-af", f"atrim=start={first / fps:.9f}:end={(first + frames) / fps:.9f},asetpts=PTS-STARTPTS",
                          "-c:a", "aac", "-b:a", "192k", "-ar", "48000"] if media["has_audio"] else ["-an"])
                _run("ffmpeg", "-v", "error", "-i", str(source),
                     "-vf", f"trim=start_frame={first}:end_frame={first + frames},setpts=PTS-STARTPTS",
                     *audio, "-r", str(fps), "-c:v", "libx264", "-crf", str(crf), "-preset", "medium",
                     "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(temp))
                clip = _probe(temp)
                if clip["frames"] != frames:
                    raise ValueError(f"{shot_id!r} split produced {clip['frames']} frames, expected {frames}")
                temp.rename(target)
        except Exception as exc:
            attempt.outcome = "failed"
            attempt.error = str(exc)
            attempt.latency_ms = (time.perf_counter() - started) * 1000
            _persist_generation_attempt(package, attempt)
            sink.emit("generation_attempt.failed", show_id=package.show_id, **attempt.model_dump(mode="json"))
            raise
        storage_key = None
        if root is not None and target.is_relative_to(root):
            storage_key = target.relative_to(root).as_posix()
        matches = abs(seconds - shot.duration_seconds) <= 1 / fps
        render_metadata = {
            "route": "offline_render", "engine": render["engine"], "engine_version": render["engine_version"],
            "render_engine": render["render_engine"], "manifest_kind": render["kind"],
            "manifest_sha256": render["sha256"], "source_video_sha256": video_sha256,
            "source_package_sha256": render["source_package_sha256"],
            "frame_range": [first, first + frames - 1], "fps": fps,
            "width": render["width"], "height": render["height"],
            "duration_seconds": seconds, "authored_duration_seconds": shot.duration_seconds,
            "duration_matches_package": matches, **render["provenance"],
        }
        asset = AssetRecord(
            kind=ROLE_KIND["video"], uri=str(target), storage_key=storage_key, status="candidate",
            authority="generated", episode_id=package.episode_id, shot_id=shot_id,
            attempt_id=attempt.attempt_id, provider=render["engine"], model=model or None,
            source_asset_ids=list(shot.reference_asset_ids),
            metadata={
                "sha256": sha256_file(target), "retention": "draft_local", "backup_required": False,
                "actual_media": {"width": render["width"], "height": render["height"], "fps": fps,
                                 "frames": frames, "duration_seconds": seconds, "has_audio": media["has_audio"]},
                "generation": {"attempt_id": attempt.attempt_id, "role": "video", "prompt": shot.video_prompt,
                               "provider": render["engine"], "model": model or None,
                               "reference_asset_ids": list(shot.reference_asset_ids)},
                "render": render_metadata,
            },
        )
        package.assets.append(asset)
        shot.candidate_clip_asset_ids.append(asset.asset_id)
        attempt.outcome = "succeeded"
        attempt.asset_ids = [asset.asset_id]
        attempt.latency_ms = (time.perf_counter() - started) * 1000
        _persist_generation_attempt(package, attempt)
        sink.emit("asset.generated", show_id=package.show_id, production_id=package.production_id,
                  episode_id=package.episode_id, shot_id=shot_id, attempt_id=attempt.attempt_id,
                  asset_id=asset.asset_id, role="video", kind=asset.kind, provider=asset.provider,
                  model=asset.model, source_asset_ids=asset.source_asset_ids, render=render_metadata,
                  retention="draft_local", backup_required=False, cost_usd=0)
        sink.emit("generation_attempt.succeeded", show_id=package.show_id, **attempt.model_dump(mode="json"))
        assets.append(asset)
    return assets
