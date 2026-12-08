"""Measure engine capture timing and compare sampled shot boundaries."""

from __future__ import annotations

import subprocess
from pathlib import Path

from .engine_animation import _validate_movie_capture
from .io import load_json, save_json
from .storage import sha256_file

_SAMPLE_SIZE = (96, 54)
_RGB_BYTES = _SAMPLE_SIZE[0] * _SAMPLE_SIZE[1] * 3


def _rgb_frames(path: Path, filters: str, count: int) -> list[bytes]:
    result = subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-an", "-vf", filters,
         "-fps_mode", "passthrough", "-frames:v", str(count), "-pix_fmt", "rgb24",
         "-threads", "1", "-f", "rawvideo", "-"],
        capture_output=True, check=False,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors="replace").strip())
    if len(result.stdout) != count * _RGB_BYTES:
        raise ValueError(f"could not decode all {count} requested frames from {path}")
    return [result.stdout[i:i + _RGB_BYTES] for i in range(0, len(result.stdout), _RGB_BYTES)]


def _difference(first: bytes, second: bytes) -> float:
    return round(sum(abs(a - b) for a, b in zip(first, second, strict=True)) / _RGB_BYTES, 3)


def audit_animation_capture(
    project: str | Path,
    video: str | Path,
    out: str | Path,
    *,
    reference_video: str | Path | None = None,
) -> Path:
    """Check capture format and measure start, middle, and end samples of each shot."""
    project = Path(project).resolve(strict=True)
    video = Path(video).resolve(strict=True)
    output = Path(out)
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"animation audit already exists: {output}")

    manifest_path = project / "animation.json"
    manifest = load_json(manifest_path)
    if manifest.get("kind") != "forge_studios_animation":
        raise ValueError("animation.json is not a Forge Studios engine bundle")
    size = (manifest["width"], manifest["height"])
    fps = manifest["fps"]
    count = manifest["total_frames"]
    shots = manifest["shots"]
    if not shots or any(shot["frames"] < 1 for shot in shots) or sum(shot["frames"] for shot in shots) != count:
        raise ValueError("animation shot lengths do not match total_frames")

    sample_shots = []
    offset = 0
    for shot in shots:
        length = shot["frames"]
        sample_shots.append((shot, (offset, offset + length // 2, offset + length - 1)))
        offset += length
    indices = sorted({frame for _, frames in sample_shots for frame in frames})
    sample_w, sample_h = _SAMPLE_SIZE
    scale = f"scale={sample_w}:{sample_h}:flags=area,format=rgb24"
    selection = "+".join(f"eq(n,{index})" for index in indices)

    def video_samples(source: Path) -> dict[int, bytes]:
        _validate_movie_capture(source, count, size, fps)
        pixels = _rgb_frames(source, f"select='{selection}',{scale}", len(indices))
        return dict(zip(indices, pixels, strict=True))

    def boundary_difference(asset_id: str | None, frame: int) -> float | None:
        if asset_id is None:
            return None
        asset = manifest["media"][asset_id]
        image = (project / asset["file"]).resolve(strict=True)
        if not image.is_relative_to(project) or sha256_file(image) != asset["sha256"]:
            raise ValueError(f"bundle media failed integrity check: {asset_id!r}")
        width, height = size
        fit = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}"
        return _difference(candidate[frame], _rgb_frames(image, f"{fit},{scale}", 1)[0])

    candidate = video_samples(video)
    reference = Path(reference_video).resolve(strict=True) if reference_video else None
    baseline = video_samples(reference) if reference else None
    results = []
    for shot, (first, middle, last) in sample_shots:
        result = {
            "shot_id": shot["shot_id"],
            "frame_range_inclusive": [first, last],
            "approved_start_rgb_mae": boundary_difference(shot["approved_start_asset_id"], first),
            "approved_end_rgb_mae": boundary_difference(shot["approved_end_asset_id"], last),
            "first_to_middle_rgb_mae": _difference(candidate[first], candidate[middle]),
            "middle_to_last_rgb_mae": _difference(candidate[middle], candidate[last]),
        }
        if baseline is not None:
            result["reference_capture_rgb_mae"] = {
                name: _difference(candidate[index], baseline[index])
                for name, index in (("start", first), ("middle", middle), ("end", last))
            }
        results.append(result)
    return save_json(output, {
        "kind": "forge_studios_animation_audit",
        "episode_id": manifest["episode_id"],
        "animation_sha256": sha256_file(manifest_path),
        "source_package_sha256": manifest["source_package_sha256"],
        "video_sha256": sha256_file(video),
        "reference_capture_sha256": sha256_file(reference) if reference else None,
        "width": size[0], "height": size[1], "fps": fps, "frames": count,
        "sample_size": [sample_w, sample_h],
        "metric": "mean absolute RGB difference across sampled pixels, on a 0–255 scale",
        "shots": results,
    })
