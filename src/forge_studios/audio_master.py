"""Assemble and measure the complete program audio against an optional target."""

from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from .contracts import AudioMaster
from .narration import PlacedLine

_RATE = 48000
_STEREO_FORMAT = "aformat=sample_fmts=fltp:channel_layouts=stereo"
_STEREO = f"aresample={_RATE},{_STEREO_FORMAT}"


def _ffmpeg(command: list[str]) -> str:
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        raise ValueError(f"audio finishing failed: {result.stderr.strip()[-3000:]}")
    return result.stderr


def _duck_expression(lines: list[PlacedLine]) -> str:
    ramps = []
    for line in lines:
        start, end = line.start_seconds, line.end_seconds
        ramps.append(f"max(0,min(1,min((t-({start:.9f}-0.12))/0.12,(({end:.9f}+0.30)-t)/0.30)))")
    return f"max(0.25,1-0.75*({'+'.join(ramps)}))"


def _measure(ffmpeg: str, path: Path, target: str) -> dict[str, str]:
    log = _ffmpeg([
        ffmpeg, "-nostdin", "-hide_banner", "-i", str(path), "-vn",
        "-af", f"loudnorm={target}:print_format=json", "-f", "null", "-",
    ])
    start, end = log.rfind("{"), log.rfind("}")
    if start < 0 or end < start:
        raise ValueError("FFmpeg loudnorm did not report program measurements")
    return json.loads(log[start:end + 1])


def mix_program_audio(
    picture: Path,
    output: Path,
    *,
    duration: float,
    lines: list[PlacedLine],
    music: Path | None,
    music_level: float,
    master: AudioMaster | None,
    ffmpeg: str,
    fade_in: float = 0,
    fade_out: float = 0,
    fade_out_start: float | None = None,
) -> dict[str, float]:
    if not math.isfinite(music_level) or music_level < 0:
        raise ValueError("music level must be finite and nonnegative")
    if music is not None and not music.is_file():
        raise FileNotFoundError(music)
    if picture.resolve() == output.resolve() or (music is not None and music.resolve() == output.resolve()):
        raise ValueError("the final mix needs a separate output path")
    # Respect the picture lock's packet timestamps at clip boundaries. AAC
    # padding can otherwise accumulate as a delay against picture and cues.
    timed_audio = f"aresample={_RATE}:async=1:min_hard_comp=0.006:first_pts=0,{_STEREO_FORMAT}"
    filters = [f"[0:a]{timed_audio},apad,atrim=duration={duration:.9f}[base]"]
    tracks = ["[base]"]
    inputs = ["-i", str(picture)]
    if music is not None:
        inputs += ["-i", str(music)]
        music_chain = f"[1:a]{_STEREO},asetpts=PTS-STARTPTS,volume={music_level:g}"
        if fade_in > 0:
            music_chain += f",afade=t=in:st=0:d={min(fade_in, duration):.9f}"
        if fade_out > 0:
            start = max(0.0, duration - fade_out) if fade_out_start is None else fade_out_start
            fade_out = min(fade_out, duration - start)
            if fade_out > 0:
                music_chain += f",afade=t=out:st={start:.9f}:d={fade_out:.9f}"
        if lines and (master is None or master.duck_music):
            music_chain += f",asetnsamples=n=240:p=0,volume='{_duck_expression(lines)}':eval=frame"
        filters.append(f"{music_chain}[music]")
        tracks.append("[music]")
    for index, placed in enumerate(lines, start=len(tracks)):
        inputs += ["-i", str(placed.path)]
        delay = round(placed.start_seconds * _RATE)
        filters.append(
            f"[{index}:a]{_STEREO},asetpts=PTS-STARTPTS,volume={placed.line.gain_db:g}dB,"
            f"adelay={delay}S:all=1[voice{index}]"
        )
        tracks.append(f"[voice{index}]")
    filters.append(f"{''.join(tracks)}amix=inputs={len(tracks)}:duration=first:normalize=0[mix]")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="studios-mix-", dir=output.parent) as temp:
        mixed = Path(temp) / "mix.wav"
        encoded = Path(temp) / output.name
        _ffmpeg([
            ffmpeg, "-nostdin", "-v", "error", *inputs, "-filter_complex", ";".join(filters),
            "-map", "[mix]", "-c:a", "pcm_f32le", str(mixed),
        ])
        # The decoded AAC can peak above the float master. Measure the actual delivery
        # stream and leave room for that encoding overshoot.
        loudness_filter = "alimiter=limit=0.89:level=false:latency=true"
        verification_target = None
        metrics = {}
        if master is not None:
            true_peak = max(-9.0, master.true_peak_dbtp - 0.5)
            verification_target = f"I={master.integrated_lufs:g}:TP={true_peak:g}:LRA=7"
            measured = _measure(ffmpeg, mixed, verification_target)
            input_loudness = float(measured["input_i"])
            if not math.isfinite(input_loudness):
                raise ValueError("program audio is too quiet or short to measure integrated loudness")
            if master.duck_music:
                loudness_filter = (
                    f"loudnorm={verification_target}:linear=true:"
                    f"measured_I={measured['input_i']}:measured_TP={measured['input_tp']}:"
                    f"measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}:"
                    f"offset={measured['target_offset']}"
                )
            else:
                gain = master.integrated_lufs - input_loudness
                ceiling = 10 ** (true_peak / 20)
                loudness_filter = (
                    f"volume={gain:.4f}dB,aresample=192000,"
                    f"alimiter=limit={ceiling:.8f}:attack=2:release=20:level=false:latency=true"
                )
        def encode(audio_filter: str) -> None:
            # Dynamic loudnorm may pad its final analysis window. Trim the
            # mastered audio after resampling and leave video packets intact.
            sample_limit = round(duration * _RATE)
            audio_filter += f",aresample={_RATE},atrim=end_sample={sample_limit},asetpts=N/SR/TB"
            _ffmpeg([
                ffmpeg, "-nostdin", "-v", "error", "-y", "-i", str(picture), "-i", str(mixed),
                "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
                "-af", audio_filter, "-c:a", "aac", "-b:a", "192k", "-ar", str(_RATE),
                "-movflags", "+faststart", str(encoded),
            ])

        encode(loudness_filter)
        if verification_target is not None:
            measured = _measure(ffmpeg, encoded, verification_target)
            integrated = float(measured["input_i"])
            peak = float(measured["input_tp"])
            if not master.duck_music and math.isfinite(integrated) and integrated < master.integrated_lufs - 0.5:
                # Restore loudness lost to peak limiting with a single fixed
                # gain correction, applied before the same limiter.
                correction = master.integrated_lufs - integrated
                loudness_filter = f"volume={correction:.4f}dB,{loudness_filter}"
                encode(loudness_filter)
                measured = _measure(ffmpeg, encoded, verification_target)
                integrated = float(measured["input_i"])
                peak = float(measured["input_tp"])
            # A small AAC reconstruction overshoot can be corrected without
            # violating the loudness target. Verify the re-encode as well.
            if math.isfinite(integrated) and math.isfinite(peak) and peak > master.true_peak_dbtp:
                attenuation = peak - master.true_peak_dbtp + 0.2
                if integrated - attenuation >= master.integrated_lufs - 0.5:
                    encode(f"{loudness_filter},volume=-{attenuation:.4f}dB")
                    measured = _measure(ffmpeg, encoded, verification_target)
                    integrated = float(measured["input_i"])
                    peak = float(measured["input_tp"])
            if (
                not math.isfinite(integrated) or not math.isfinite(peak)
                or abs(integrated - master.integrated_lufs) > 0.5 or peak > master.true_peak_dbtp
            ):
                raise ValueError(
                    f"encoded master measured {integrated:.2f} LUFS and {peak:.2f} dBTP, "
                    f"expected {master.integrated_lufs:g} ±0.5 LUFS and at most "
                    f"{master.true_peak_dbtp:g} dBTP"
                )
            metrics = {"integrated_lufs": integrated, "true_peak_dbtp": peak}
        encoded.replace(output)
    return metrics
