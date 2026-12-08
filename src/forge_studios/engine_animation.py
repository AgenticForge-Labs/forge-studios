"""Compile authored 2D motion into portable, offline engine projects."""

from __future__ import annotations

import json
import shutil
import struct
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .asset_resolution import (
    manifest_asset_records,
    manifest_storage_keys,
    resolve_local_media,
)
from .contracts import AssetRecord
from .filmmaker import probe_media
from .frame_plan import validate_frame_plans
from .io import load_json, load_package, save_json
from .media_types import sniff_image_bytes
from .storage import sha256_file
from .telemetry import TelemetrySink

Engine = Literal["godot", "unreal"]
_TEMPLATE_ROOT = Path(__file__).with_name("engine_templates")
_PLATE = {"x": 0.5, "y": 0.5, "scale": 1.0, "opacity": 1.0}


class MotionKey(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    at: float = Field(ge=0, le=1)
    x: float = 0.5
    y: float = 0.5
    scale: float = Field(default=1, gt=0)
    opacity: float = Field(default=1, ge=0, le=1)


class MotionLayer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_id: str | None = None
    keyframes: list[MotionKey] = Field(min_length=1)

    @model_validator(mode="after")
    def check_order(self) -> MotionLayer:
        positions = [key.at for key in self.keyframes]
        if sorted(set(positions)) != positions:
            raise ValueError("motion keyframes must have strictly increasing positions")
        return self


class ShotMotion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Bind per-shot edits to the exact reviewed plate for which they were authored.
    start_asset_id: str
    layers: list[MotionLayer] = Field(min_length=1)


class MotionSheet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    episode_id: str
    shots: dict[str, ShotMotion]


def _run(*command: str) -> str:
    result = subprocess.run(command, check=False, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"{command[0]} failed: {result.stderr.strip()}")
    return result.stdout


def _audio_segment(source: Path, out: Path, duration: float, *, tempo: float) -> None:
    streams = _run("ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                   "stream=index", "-of", "csv=p=0", str(source))
    filters = []
    # FFmpeg's atempo preserves pitch. Keep individual stages within the range
    # that avoids its fast sample-skipping mode and supports any shot length.
    while tempo < 0.5:
        filters.append("atempo=0.5")
        tempo *= 2
    while tempo > 2:
        filters.append("atempo=2")
        tempo /= 2
    if tempo != 1:
        filters.append(f"atempo={tempo:.10f}")
    filters.append("apad")
    inputs = ["-i", str(source), "-map", "0:a:0", "-af", ",".join(filters)]
    if not streams.strip():
        inputs = ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    _run("ffmpeg", "-v", "error", *inputs, "-t", f"{duration:.9f}",
         "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", str(out))


def _boundary_layer(file: str, frame: int, count: int) -> dict:
    adjacent = 1 if frame == 0 else count - 2
    visible = {"frame": frame, **_PLATE}
    if count == 1:
        return {"file": file, "keyframes": [visible]}
    hidden = {"frame": adjacent, **_PLATE, "opacity": 0.0}
    return {"file": file, "keyframes": sorted((visible, hidden), key=lambda key: key["frame"])}


def export_animation_projects(
    package_path: str | Path,
    *,
    out: str | Path,
    asset_root: str | Path,
    asset_manifest: str | Path,
    engines: tuple[Engine, ...] = ("godot", "unreal"),
    motion_path: str | Path | None = None,
    art_manifest: str | Path | None = None,
    width: int = 960,
    height: int = 540,
    fps: int = 24,
    approved_clip_audio: bool = False,
    preserve_authored_timing: bool = False,
    telemetry: TelemetrySink | None = None,
) -> Path:
    """Export projects from approved boundaries and an optional explicit motion sheet."""
    source = Path(package_path).expanduser().resolve()
    target = Path(out).expanduser().absolute()
    if target.exists() or target.is_symlink():
        raise FileExistsError(f"animation output already exists: {target}")
    if width < 2 or height < 2 or width % 2 or height % 2 or not 1 <= fps <= 120:
        raise ValueError("animation requires even width/height and an integer FPS from 1 to 120")
    if not engines or set(engines) - {"godot", "unreal"}:
        raise ValueError("choose at least one supported engine: godot, unreal")

    if preserve_authored_timing and not approved_clip_audio:
        raise ValueError("--preserve-authored-timing applies only with --approved-clip-audio")
    timing_source = "approved_clip" if approved_clip_audio and not preserve_authored_timing else "episode_package"
    package = load_package(source)
    if not package.shots:
        raise ValueError("cannot animate an empty episode")
    issues = validate_frame_plans(package, require_approved_end_frames=True)
    if issues:
        raise ValueError("; ".join(issue.message for issue in issues))

    motion = MotionSheet(episode_id=package.episode_id, shots={})
    if motion_path:
        motion = MotionSheet.model_validate(load_json(motion_path))
    if motion.episode_id != package.episode_id:
        raise ValueError("motion sheet targets a different episode")
    unknown_shots = motion.shots.keys() - {shot.shot_id for shot in package.shots}
    if unknown_shots:
        raise ValueError(f"unknown motion shot IDs: {sorted(unknown_shots)}")

    root = Path(asset_root).expanduser().resolve(strict=True)
    storage_keys = manifest_storage_keys(asset_manifest)
    assets = {asset.asset_id: asset for asset in package.assets}
    if art_manifest:
        records = manifest_asset_records(art_manifest)
        collisions = records.keys() & (assets.keys() | storage_keys.keys())
        if collisions:
            raise ValueError(f"animation art shadows existing asset IDs: {sorted(collisions)}")
        for asset_id, record in records.items():
            assets[asset_id] = AssetRecord.model_validate({
                **record, "uri": "asset://animation", "status": "candidate", "kind": "animation_layer",
            })

    def resolve(asset_id: str) -> tuple[AssetRecord, Path]:
        asset = assets.get(asset_id)
        if asset is None:
            if asset_id not in storage_keys:
                raise ValueError(f"unknown animation asset {asset_id!r}")
            asset = AssetRecord(asset_id=asset_id, kind="animation_layer", uri="asset://animation")
        if asset.status == "rejected":
            raise ValueError(f"animation asset {asset_id!r} was rejected")
        path = resolve_local_media(asset, source.parent, root, storage_keys)
        if path is None:
            raise FileNotFoundError(f"animation asset {asset_id!r} has no local media")
        return asset, path

    source_hash = sha256_file(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".animation-", dir=target.parent) as scratch:
        staging = Path(scratch)
        common = staging / "common"
        (common / "media").mkdir(parents=True)
        media = {}
        images = {}

        def image_file(asset_id: str) -> str:
            if asset_id not in images:
                asset, path = resolve(asset_id)
                with path.open("rb") as stream:
                    if not sniff_image_bytes(stream.read(64)):
                        raise ValueError(f"animation layer {asset_id!r} must be a supported still image")
                digest = sha256_file(path)
                name = f"media/{digest}.png"
                destination = common / name
                if not destination.exists():
                    _run("ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v:0", "-frames:v", "1",
                         "-vf", "setsar=1", "-pix_fmt", "rgba", "-threads", "1", str(destination))
                images[asset_id] = name
                media[asset_id] = {
                    "file": name, "source_sha256": digest, "sha256": sha256_file(destination),
                    "status": asset.status, "source_asset_ids": asset.source_asset_ids,
                }
                clip_time = asset.metadata.get("source_clip_time_seconds")
                if isinstance(clip_time, (float, int)):
                    media[asset_id]["source_clip_time_seconds"] = clip_time
            return images[asset_id]

        shots = []
        previous_end = None
        audio_segments = []
        elapsed = 0.0
        total = 0
        for shot in package.shots:
            start = previous_end if shot.inherits_start_from_shot_id else shot.approved_start_frame_asset_id
            end = shot.approved_end_frame_asset_id if shot.frame_plan_mode == "start_and_end" else None
            if not start or (shot.frame_plan_mode == "start_and_end" and not end):
                raise ValueError(f"{shot.shot_id!r} is missing an approved boundary frame")
            for boundary in (start, end):
                if boundary and boundary not in assets:
                    raise ValueError(f"{shot.shot_id!r} names unknown approved boundary {boundary!r}")
            authored = motion.shots.get(shot.shot_id)
            if authored and authored.start_asset_id != start:
                raise ValueError(f"{shot.shot_id!r} motion was authored for a different start asset")

            duration = shot.duration_seconds
            clip_id = None
            if approved_clip_audio:
                clip_id = shot.approved_clip_asset_id
                if not clip_id or clip_id not in assets:
                    raise ValueError(f"{shot.shot_id!r} has no approved clip to take audio from")
                _, clip = resolve(clip_id)
                clip_duration = probe_media(str(clip))["duration_seconds"]
                if not preserve_authored_timing:
                    duration = clip_duration
            elapsed += duration
            count = max(1, round(elapsed * fps) - total)
            if end and count < 2:
                raise ValueError(f"{shot.shot_id!r} needs at least two frames for its boundaries")
            tempo = None
            if approved_clip_audio:
                segment = staging / f"audio-{len(shots):05d}.wav"
                audio_seconds = count / fps
                tempo = clip_duration / audio_seconds if preserve_authored_timing else 1.0
                _audio_segment(clip, segment, audio_seconds, tempo=tempo)
                audio_segments.append(segment.name)

            start_file = image_file(start)
            layers = []
            if authored:
                for layer in authored.layers:
                    file = image_file(layer.asset_id) if layer.asset_id else start_file
                    # If two positions round to the same output frame, keep the latter.
                    keys = {round(key.at * (count - 1)): key for key in layer.keyframes}
                    layers.append({"file": file, "asset_id": layer.asset_id or start, "keyframes": [
                        {"frame": frame, **key.model_dump(exclude={"at"})} for frame, key in keys.items()
                    ]})
                if layers[0]["asset_id"] != start or layers[0]["keyframes"][0] != {"frame": 0, **_PLATE} or any(
                    layer["keyframes"][0]["opacity"] > 0 for layer in layers[1:]
                ):
                    layers.append({"asset_id": start, **_boundary_layer(start_file, 0, count)})
            else:
                layers = [{"file": start_file, "asset_id": start, "keyframes": [{"frame": 0, **_PLATE}]}]
            if end:
                layers.append({"asset_id": end, **_boundary_layer(image_file(end), count - 1, count)})

            total += count
            previous_end = end
            shots.append({
                "shot_id": shot.shot_id, "frames": count, "layers": layers,
                "approved_start_asset_id": start, "approved_end_asset_id": end,
                "audio_source_asset_id": clip_id, "audio_tempo": tempo,
                "authored_duration_seconds": shot.duration_seconds,
                "reference_asset_ids": shot.reference_asset_ids, "reference_uses": shot.reference_uses,
                "start_frame_prompt": shot.start_frame_prompt, "end_frame_prompt": shot.end_frame_prompt,
                "video_prompt": shot.video_prompt, "visual_constraints": shot.visual_constraints,
            })

        soundtrack = None
        if approved_clip_audio:
            playlist = staging / "audio.ffconcat"
            playlist.write_text("ffconcat version 1.0\n" + "".join(f"file '{name}'\n" for name in audio_segments))
            _run("ffmpeg", "-v", "error", "-f", "concat", "-i", str(playlist),
                 "-c", "copy", str(common / "soundtrack.wav"))
            soundtrack = {"file": "soundtrack.wav", "sha256": sha256_file(common / "soundtrack.wav")}

        animation = {
            "kind": "forge_studios_animation", "retention": "draft_local",
            "production_id": package.production_id, "episode_id": package.episode_id,
            "title": package.title, "source_package_sha256": source_hash,
            "width": width, "height": height, "fps": fps, "total_frames": total,
            "timing_source": timing_source,
            "shots": shots, "media": media, "soundtrack": soundtrack,
        }
        save_json(common / "animation.json", animation)
        if motion_path:
            save_json(common / "motion-source.json", motion.model_dump(mode="json", exclude_none=True))
        projects = staging / "projects"
        projects.mkdir()
        for engine in dict.fromkeys(engines):
            project = projects / engine
            shutil.copytree(
                _TEMPLATE_ROOT / engine, project,
                ignore=shutil.ignore_patterns(".godot", "*.import", "__pycache__", "Binaries", "Intermediate", "Saved"),
            )
            shutil.copytree(common, project, dirs_exist_ok=True)
            if engine == "godot":
                config = project / "project.godot"
                config.write_text(config.read_text().replace("viewport_width=960", f"viewport_width={width}")
                                  .replace("viewport_height=540", f"viewport_height={height}"))
        projects.rename(target)

    if telemetry:
        telemetry.emit("animation_projects_exported", production_id=package.production_id,
                       episode_id=package.episode_id, engines=list(dict.fromkeys(engines)),
                       source_package_sha256=source_hash, frames=total, fps=fps, timing_source=timing_source,
                       shot_ids=[shot["shot_id"] for shot in shots], asset_ids=list(media),
                       audio_asset_ids=[shot["audio_source_asset_id"] for shot in shots if shot["audio_source_asset_id"]],
                       retention="draft_local", backup_required=False, cost_usd=0)
    return target


def encode_animation_capture(
    project: str | Path, capture_path: str | Path, out: str | Path, *, telemetry: TelemetrySink | None = None,
) -> Path:
    """Validate an engine capture and encode a draft comparison MP4."""
    project = Path(project).expanduser().resolve(strict=True)
    capture = Path(capture_path).expanduser().resolve(strict=True)
    output = Path(out).expanduser().absolute()
    if output.suffix.lower() != ".mp4":
        raise ValueError("animation capture output must be an .mp4")
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"animation video already exists: {output}")

    manifest = load_json(project / "animation.json")
    if manifest.get("kind") != "forge_studios_animation":
        raise ValueError("animation.json is not a Forge Studios engine bundle")
    count = manifest["total_frames"]
    size = (manifest["width"], manifest["height"])
    fps = manifest["fps"]
    if not isinstance(count, int) or count < 1 or not isinstance(fps, int) or not 1 <= fps <= 120:
        raise ValueError("invalid animation capture timing")
    command = ["ffmpeg", "-v", "error"]
    if capture.is_dir():
        _validate_png_capture(capture, count, size)
        command.extend(["-framerate", str(fps), "-i", str(capture / "frame%08d.png")])
    else:
        _validate_movie_capture(capture, count, size, fps)
        command.extend(["-i", str(capture)])
    soundtrack = manifest.get("soundtrack")
    if soundtrack:
        audio = project / "soundtrack.wav"
        if soundtrack["file"] != audio.name or sha256_file(audio) != soundtrack["sha256"]:
            raise ValueError("animation soundtrack does not match the bundle checksum")
        command.extend(["-i", str(audio)])
    command.extend(["-map", "0:v:0"])
    if soundtrack:
        command.extend(["-map", "1:a:0", "-c:a", "aac", "-b:a", "192k"])
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".animation-", dir=output.parent) as scratch:
        temp = Path(scratch) / "capture.mp4"
        _run(*command, "-frames:v", str(count), "-c:v", "libx264", "-pix_fmt", "yuv420p",
             "-movflags", "+faststart", str(temp))
        temp.rename(output)

    if telemetry:
        engine = "godot" if (project / "project.godot").is_file() else "unreal"
        telemetry.emit("animation_capture_encoded", production_id=manifest["production_id"], engine=engine,
                       animation_sha256=sha256_file(project / "animation.json"),
                       episode_id=manifest["episode_id"], frames=count, fps=fps,
                       source_package_sha256=manifest["source_package_sha256"],
                       output_sha256=sha256_file(output), retention="draft_local", backup_required=False, cost_usd=0)
    return output


def _validate_png_capture(capture: Path, count: int, size: tuple[int, int]) -> None:
    actual = sorted(path.name for path in capture.glob("frame*.png"))
    if actual != [f"frame{frame:08d}.png" for frame in range(count)]:
        raise ValueError(f"expected {count} consecutively numbered engine PNG frames starting at zero")
    for name in actual:
        with (capture / name).open("rb") as stream:
            header = stream.read(24)
        if len(header) != 24 or header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
            raise ValueError(f"invalid engine PNG: {name}")
        if struct.unpack(">II", header[16:24]) != size:
            raise ValueError(f"{name} does not match capture dimensions {size[0]}x{size[1]}")


def _validate_movie_capture(capture: Path, count: int, size: tuple[int, int], fps: int) -> None:
    raw = _run("ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
               "stream=width,height,avg_frame_rate,nb_frames", "-of", "json", str(capture))
    stream = next(iter(json.loads(raw)["streams"]), {})
    expected = (size, Fraction(fps), str(count))
    try:
        actual = ((stream["width"], stream["height"]), Fraction(stream["avg_frame_rate"]), stream["nb_frames"])
    except (KeyError, ValueError, ZeroDivisionError):
        raise ValueError(f"capture has incomplete video metadata: {capture}") from None
    if actual != expected:
        raise ValueError(f"expected {count} frames at {fps} fps and {size[0]}x{size[1]} in the captured movie")
