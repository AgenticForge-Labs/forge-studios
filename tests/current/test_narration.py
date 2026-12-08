import json
import math
import shutil
import struct
import subprocess
from pathlib import Path

import httpx
import pytest

from forge_studios.ai_runtime import AIRuntimeMediaClient
from forge_studios.cli import main
from forge_studios.contracts import EpisodePackage, NarrationLine
from forge_studios.io import load_package, save_json
from forge_studios.narration import acquire_take, measure_wav, place_narration, review_take


def _package() -> EpisodePackage:
    return EpisodePackage(
        production_id="production", episode_id="episode", show_id="show", title="Title", arc="Arc",
        target_duration_seconds=0,
        narration=[NarrationLine(line_id="line1", words="One two three four", start_seconds=0.6)],
    )


def test_runtime_request_registers_measured_pcm_and_reuses_approved_take(tmp_path):
    package = _package()
    line = package.narration[0]
    line.model = "heygen/heygen-voice-1"
    line.speed = 1.1
    requests = []

    def speech(request):
        requests.append(request)
        assert request.url.path == "/v1/audio/speech"
        body = json.loads(request.content)
        assert body == {
            "model": "heygen/heygen-voice-1", "voice": "lucian", "input": line.words,
            "speed": 1.1, "response_format": "pcm",
            "trace": {
                "source_system": "forge-studios", "trace_id": "production:production",
                "role": "narration", "purpose": "narration take",
                "lineage": {
                    "production_id": "production", "episode_id": "episode", "show_id": "show",
                    "attempt_id": body["trace"]["lineage"]["attempt_id"], "narration_line_id": "line1",
                },
            },
        }
        return httpx.Response(
            200, content=b"\x01\x00" * 22050,
            headers={"x-agenticforge-model": line.model, "x-generation-id": "speech-request"},
        )

    path = tmp_path / "package.json"
    with httpx.Client(transport=httpx.MockTransport(speech)) as client:
        runtime = AIRuntimeMediaClient(base_url="http://runtime.test", token="test-token", client=client)
        options = dict(package_path=path, output_dir=tmp_path, provider="runtime", runtime=runtime)
        with pytest.raises(ValueError, match="--confirm-paid"):
            acquire_take(package, line, **options)
        take, reused = acquire_take(package, line, confirm_paid=True, **options)
        assert (take.status, reused) == ("candidate", False)
        assert take.metadata["request_id"] == "speech-request"
        assert take.metadata["cost_usd"] is None
        assert take.metadata["duration_seconds"] == 0.5
        wav_path = tmp_path / take.uri
        assert measure_wav(wav_path.read_bytes()) == (22050, 44100)
        with pytest.raises(ValueError, match="invalid or incomplete"):
            measure_wav(wav_path.read_bytes()[:-1])
        review_take(package, take.asset_id, approve=True, package_path=path)
        assert acquire_take(package, line, **options) == (take, True)
        assert len(requests) == 1
        line.words = "Different"
        with pytest.raises(ValueError, match="--confirm-paid"):
            acquire_take(package, line, **options)
        with pytest.raises(ValueError, match="matching approved take"):
            place_narration(package, package_path=path, shot_starts={}, duration=3.0)
        line.words = "One two three four"
        review_take(package, take.asset_id, approve=False, package_path=path)
        with pytest.raises(ValueError, match="--confirm-paid"):
            acquire_take(package, line, **options)


def _ffmpeg(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["ffmpeg", "-hide_banner", *args], capture_output=True, check=True)


def _frequency_level(audio: tuple, time: float, frequency: float) -> float:
    start = round(time * 48000)
    section = audio[start:start + 2400]
    real = sum(sample * math.cos(2 * math.pi * index * frequency / 48000) for index, sample in enumerate(section))
    imag = sum(sample * math.sin(2 * math.pi * index * frequency / 48000) for index, sample in enumerate(section))
    return 20 * math.log10(max(1e-10, 2 * math.hypot(real, imag) / len(section)))


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg and FFprobe required")
def test_cli_measures_real_mock_wavs_and_masters_voice_with_or_without_finished_score(tmp_path, capsys):
    package = _package()
    data = package.model_dump(mode="json", exclude_defaults=True)
    data["target_duration_seconds"] = 4  # Deliberately shorter than the selected clips.
    data["audio_master"] = {"integrated_lufs": -14, "true_peak_dbtp": -1}
    data["narration"].append(dict(
        line_id="line2", words="Meet M C P today", caption="Meet MCP today", shot_id="cut2", offset_seconds=0.4,
    ))
    for index, color in enumerate(("black", "blue"), 1):
        path = tmp_path / f"clip{index}.mp4"
        _ffmpeg("-v", "error", "-f", "lavfi", "-i", f"color={color}:s=160x90:r=30:d=3", str(path))
        data.setdefault("shots", []).append(dict(
            shot_id=f"cut{index}", shot_type="finished_clip", duration_seconds=2, approved_clip_asset_id=f"clip{index}",
        ))
        data.setdefault("assets", []).append(dict(asset_id=f"clip{index}", kind="video", uri=str(path), status="approved"))
    music = tmp_path / "music.wav"
    _ffmpeg("-v", "error", "-f", "lavfi", "-i", "sine=f=680:r=48000:d=6", "-af", "volume=1.8", str(music))
    path = save_json(tmp_path / "package.json", data)
    options = ["--package", str(path), "--telemetry", str(tmp_path / "telemetry.jsonl")]
    assert main(["narrate", *options]) == 0
    takes = [json.loads(row) for row in capsys.readouterr().out.splitlines()]
    assert [take["duration_seconds"] for take in takes] == [1.2, 1.5]
    for take in takes:
        assert take["status"] == "candidate"
        assert main(["narrate", *options, "--approve", take["asset_id"]]) == 0
    capsys.readouterr()
    assert main(["narrate", *options]) == 0
    rerun = [json.loads(row) for row in capsys.readouterr().out.splitlines()]
    assert [take["asset_id"] for take in rerun] == [take["asset_id"] for take in takes]
    assert all(take["status"] == "approved" and take["reused"] for take in rerun)

    for name, duck_music in (("voice", None), ("voice-and-music", True), ("steady-music", False)):
        score_args = ["--music-wav", str(music)] if duck_music is not None else []
        if duck_music is False:
            steady_package = json.loads(path.read_text())
            steady_package["audio_master"]["duck_music"] = False
            save_json(path, steady_package)
        output = tmp_path / f"{name}.mp4"
        assert main(["render", *options, "--out", str(output), "--music-mode", "none", *score_args]) == 0
        assert "00:00:00,600 --> 00:00:01,800\nOne two three four" in output.with_suffix(".srt").read_text()
        assert "00:00:03.400 --> 00:00:04.900\nMeet MCP today" in output.with_suffix(".vtt").read_text()
        measured = _ffmpeg("-i", str(output), "-vn", "-af", "loudnorm=print_format=json", "-f", "null", "-")
        log = measured.stderr.decode()
        stats = json.loads(log[log.rfind("{"):log.rfind("}") + 1])
        assert float(stats["input_i"]) == pytest.approx(-14, abs=0.5)
        assert float(stats["input_tp"]) <= -1
        pcm = _ffmpeg("-v", "error", "-i", str(output), "-vn", "-ac", "1", "-f", "f32le", "-").stdout
        audio = struct.unpack(f"<{len(pcm) // 4}f", pcm)
        assert _frequency_level(audio, 0.75, 220) > _frequency_level(audio, 0.45, 220) + 20
        assert _frequency_level(audio, 3.55, 220) > _frequency_level(audio, 3.2, 220) + 20
        if duck_music is True:
            assert _frequency_level(audio, 0.75, 680) < _frequency_level(audio, 0.25, 680) - 9
        if duck_music is False:
            assert abs(_frequency_level(audio, 0.75, 680) - _frequency_level(audio, 0.25, 680)) < 0.5
        if score_args:
            assert abs(_frequency_level(audio, 2.90, 680) - _frequency_level(audio, 3.05, 680)) < 0.5

    package = load_package(path)
    package.narration[0].start_seconds = 3.0
    with pytest.raises(ValueError, match="line1.*line2.*overlap"):
        place_narration(package, package_path=path, shot_starts={"cut2": 3}, duration=6)
    package.narration[0].start_seconds = 5.0
    with pytest.raises(ValueError, match="line1.*6.200s.*6.000s"):
        place_narration(package, package_path=path, shot_starts={"cut2": 3}, duration=6)
