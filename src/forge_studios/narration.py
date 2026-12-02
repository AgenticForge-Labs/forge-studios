"""Narration takes, measured placement, and timed captions."""

from __future__ import annotations

import hashlib
import html
import io
import math
import struct
import wave
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from .ai_runtime import AIRuntimeError, AIRuntimeMediaClient, studios_trace
from .contracts import AssetRecord, EpisodePackage, NarrationLine
from .telemetry import TelemetrySink

# Forge Conversationalist's verified OpenRouter speech format overrides.
_HEYGEN_PCM = {
    "heygen/heygen-voice-1",
    "heygen/heygen-voice-1-turbo",
    "heygen/heygen-voice-1-turbo:free",
}
TAKE_KIND = "narration_wav"


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _wav_bytes(pcm: bytes, sample_rate: int) -> bytes:
    if not pcm or len(pcm) % 2:
        raise ValueError("speech PCM must contain complete 16-bit samples")
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, 2, sample_rate, 0, "NONE", "not compressed"))
        wav.writeframes(pcm)
    return output.getvalue()


def measure_wav(data: bytes) -> tuple[int, int]:
    """Return complete PCM frame count and sample rate."""
    if (
        len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE"
        or int.from_bytes(data[4:8], "little") != len(data) - 8
    ):
        raise ValueError("invalid or incomplete PCM WAV container")
    try:
        with wave.open(io.BytesIO(data)) as stream:
            frames = stream.getnframes()
            rate = stream.getframerate()
            frame_size = stream.getsampwidth() * stream.getnchannels()
            # Request one extra frame to catch a partial frame in the data chunk.
            pcm = stream.readframes(frames + 1)
    except (EOFError, wave.Error, struct.error) as exc:
        raise ValueError("invalid PCM WAV") from exc
    if not frames or rate <= 0 or len(pcm) != frames * frame_size:
        raise ValueError("PCM WAV has empty, partial, or truncated audio")
    return frames, rate


def _mock_wav(words: str) -> bytes:
    rate = 44100
    frames = round(rate * max(0.5, len(words.split()) * 0.3))
    pcm = bytearray(frames * 2)
    for index in range(frames):
        time = index / rate
        edge = min(1.0, index / 440, (frames - index - 1) / 440)
        envelope = (0.65 + 0.35 * math.sin(2 * math.pi * 4 * time)) * edge
        value = math.sin(2 * math.pi * 220 * time) + 0.25 * math.sin(2 * math.pi * 440 * time)
        struct.pack_into("<h", pcm, index * 2, round(12000 * value * envelope))
    return _wav_bytes(pcm, rate)


def _speech_identity(line: NarrationLine) -> dict:
    return {
        "line_id": line.line_id,
        "text_sha256": _digest(line.words.encode("utf-8")),
        "voice": line.voice,
        "speed": line.speed,
    }


def _matching_take(asset: AssetRecord, line: NarrationLine) -> bool:
    return (
        asset.kind == TAKE_KIND and asset.model == line.model
        and all(asset.metadata.get(key) == value for key, value in _speech_identity(line).items())
    )


def _read_take(asset: AssetRecord, package_path: Path) -> tuple[Path, float]:
    path = package_path.parent / asset.uri
    data = path.read_bytes()
    if _digest(data) != asset.metadata.get("wav_sha256"):
        raise ValueError(f"narration take {asset.asset_id!r} failed its WAV checksum")
    frames, rate = measure_wav(data)
    if (frames, rate) != (asset.metadata.get("sample_frames"), asset.metadata.get("sample_rate")):
        raise ValueError(f"narration take {asset.asset_id!r} failed its WAV length check")
    return path, frames / rate


def acquire_take(
    package: EpisodePackage,
    line: NarrationLine,
    *,
    package_path: Path,
    output_dir: Path,
    provider: str = "mock",
    confirm_paid: bool = False,
    sample_wav: Path | None = None,
    runtime: AIRuntimeMediaClient | None = None,
    telemetry: TelemetrySink | None = None,
) -> tuple[AssetRecord, bool]:
    """Return a candidate and whether it reused a previously registered take."""
    if provider not in {"mock", "runtime", "sample"}:
        raise ValueError(f"unknown narration provider {provider!r}")
    if (provider == "sample") != (sample_wav is not None):
        raise ValueError("sample narration requires --provider sample and --sample-wav")
    sample_data = sample_wav.read_bytes() if sample_wav is not None else None
    sample_hash = _digest(sample_data) if sample_data is not None else None
    for status in ("approved", "candidate"):
        for asset in reversed(package.assets):
            if (
                asset.status == status and asset.provider == provider and _matching_take(asset, line)
                and asset.metadata.get("sample_sha256") == sample_hash
            ):
                try:
                    _read_take(asset, package_path)
                except (OSError, ValueError) as exc:
                    raise ValueError(f"cannot reuse narration take {asset.asset_id}: {exc}") from exc
                return asset, True

    take_id = f"narration_{uuid4().hex}"
    request_id = None
    response_format = "wav"
    if provider == "runtime":
        if not confirm_paid:
            raise ValueError("Runtime speech requires explicit --confirm-paid")
        if line.model in _HEYGEN_PCM:
            response_format = "pcm"
        trace = studios_trace(
            production_id=package.production_id, episode_id=package.episode_id, show_id=package.show_id,
            shot_id=line.shot_id, attempt_id=take_id, role="narration", purpose="narration take",
        )
        trace["lineage"]["narration_line_id"] = line.line_id
        if runtime is None:
            with AIRuntimeMediaClient() as client:
                response = client.speech(
                    model=line.model, words=line.words, voice=line.voice,
                    response_format=response_format, speed=line.speed, trace=trace,
                )
        else:
            response = runtime.speech(
                model=line.model, words=line.words, voice=line.voice,
                response_format=response_format, speed=line.speed, trace=trace,
            )
        resolved_model = response.headers.get("X-AgenticForge-Model")
        if resolved_model and resolved_model != line.model:
            raise AIRuntimeError(f"Runtime returned model {resolved_model!r} for requested {line.model!r}")
        request_id = response.headers.get("X-Generation-Id")
        data = _wav_bytes(response.content, 44100) if response_format == "pcm" else response.content
    elif sample_data is not None:
        data = sample_data
    else:
        data = _mock_wav(line.words)
    frames, rate = measure_wav(data)
    output = output_dir.resolve() / f"{take_id}.wav"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(data)
    try:
        uri = str(output.relative_to(package_path.resolve().parent))
    except ValueError:
        uri = str(output)
    asset = AssetRecord(
        asset_id=take_id, attempt_id=take_id, kind=TAKE_KIND, uri=uri,
        authority="provided" if provider == "sample" else "generated",
        provider=provider, model=line.model, episode_id=package.episode_id, shot_id=line.shot_id,
        role="narration", metadata={
            **_speech_identity(line), "response_format": response_format, "request_id": request_id,
            "cost_usd": None if provider == "runtime" else 0.0,
            "sample_frames": frames, "sample_rate": rate, "duration_seconds": frames / rate,
            "wav_sha256": _digest(data), "sample_sha256": sample_hash,
        },
    )
    package.assets.append(asset)
    if telemetry is not None:
        telemetry.emit(
            "narration.take_created", production_id=package.production_id, episode_id=package.episode_id,
            show_id=package.show_id, shot_id=line.shot_id, asset_id=take_id, attempt_id=take_id,
            provider=provider, model=line.model, uri=uri, **asset.metadata,
        )
    return asset, False


def review_take(
    package: EpisodePackage, asset_id: str, *, approve: bool, package_path: Path,
) -> AssetRecord:
    asset = package.find_asset(asset_id)
    if asset.kind != TAKE_KIND:
        raise ValueError(f"asset {asset_id!r} is not a narration take")
    if approve:
        line = next((line for line in package.narration if line.line_id == asset.metadata.get("line_id")), None)
        if line is None or not _matching_take(asset, line):
            raise ValueError(f"narration take {asset_id!r} does not match the current line")
        _read_take(asset, package_path)
        for other in package.assets:
            if other is not asset and other.kind == TAKE_KIND and other.status == "approved":
                if other.metadata.get("line_id") == line.line_id:
                    other.status = "superseded"
    asset.status = "approved" if approve else "rejected"
    return asset


@dataclass(frozen=True)
class PlacedLine:
    line: NarrationLine
    path: Path
    start_seconds: float
    end_seconds: float


def place_narration(
    package: EpisodePackage, *, package_path: Path,
    shot_starts: dict[str, float], duration: float,
) -> list[PlacedLine]:
    placed = []
    for line in package.narration:
        approved = [
            asset for asset in package.assets
            if asset.status == "approved" and _matching_take(asset, line)
        ]
        if len(approved) != 1:
            raise ValueError(f"narration line {line.line_id!r} needs exactly one matching approved take")
        path, length = _read_take(approved[0], package_path)
        start = line.start_seconds if line.shot_id is None else shot_starts[line.shot_id] + line.offset_seconds
        placed.append(PlacedLine(line, path, start, start + length))
    placed.sort(key=lambda line: line.start_seconds)
    for index, line in enumerate(placed):
        if line.end_seconds > duration + 1e-8:
            raise ValueError(
                f"narration line {line.line.line_id!r} ends at {line.end_seconds:.3f}s, "
                f"past the video end at {duration:.3f}s"
            )
        if index and line.start_seconds < placed[index - 1].end_seconds - 1e-8:
            raise ValueError(
                f"narration lines {placed[index - 1].line.line_id!r} and {line.line.line_id!r} overlap"
            )
    return placed


def _caption_time(milliseconds: int, separator: str) -> str:
    seconds, milliseconds = divmod(milliseconds, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}{separator}{milliseconds:03d}"


def write_captions(lines: list[PlacedLine], output: Path) -> None:
    for suffix, separator, header in ((".srt", ",", ""), (".vtt", ".", "WEBVTT\n\n")):
        cues = []
        for number, placed in enumerate(lines, 1):
            words = html.escape(" ".join((placed.line.caption or placed.line.words).split()), quote=False)
            start = round(placed.start_seconds * 1000)
            end = max(start + 1, round(placed.end_seconds * 1000))
            cues.append(
                f"{number}\n{_caption_time(start, separator)} --> {_caption_time(end, separator)}\n{words}\n"
            )
        output.with_suffix(suffix).write_text(header + "\n".join(cues), encoding="utf-8")
