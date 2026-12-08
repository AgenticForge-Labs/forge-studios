from __future__ import annotations

import json
from pathlib import Path

from forge_studios import cli, clip_qa
from forge_studios.animator import AnimatorService
from forge_studios.clip_qa import (
    DEFAULT_CLIP_QA_MODEL,
    _InProcessClipEvaluatorAdapter,
    _normalize_clip_qa_result,
    _SubprocessClipEvaluator,
    collect_prior_acoustic_observations,
    collect_reference_audio_clips,
    evaluate_generated_clip,
    qa_package_clips,
    record_clip_qa_result,
)
from forge_studios.contracts import AssetRecord, EpisodePackage, Shot
from forge_studios.director import AutonomyPolicy, DirectorService
from forge_studios.io import load_package, save_json
from forge_studios.providers import MockProvider
from forge_studios.telemetry import TelemetrySink


def _sample_package(tmp_path: Path, *, with_existing_clips: bool = False) -> EpisodePackage:
    ref_img = tmp_path / "ref_subject.png"
    ref_img.write_bytes(b"png-bytes")

    assets = [
        AssetRecord(
            asset_id="ref_subject",
            entity_id="char_a",
            kind="reference_image",
            uri=str(ref_img),
            status="canon",
        )
    ]
    shots = [
        Shot(
            shot_id="shot_1",
            duration_seconds=5.0,
            site_id="site_hall",
            character_ids=["char_a"],
            visible_entity_ids=["char_a"],
            reference_asset_ids=["ref_subject"],
            frame_plan_mode="start_only",
            start_frame_prompt="CURRENT STATE\nSubject stands calmly.",
            video_prompt=(
                "PERFORMANCE\nSubject speaks: \"Ready to begin.\"\n\n"
                "SHOT CONSTRAINTS (JSON)\n"
                + json.dumps({
                    "subjects": [{"description": "Subject A"}],
                    "audio": {
                        "music": "none",
                        "dialogue": "Use only speech in PERFORMANCE verbatim.",
                        "voice_profiles": [{"speaker": "Subject A", "voice": "warm alto"}],
                    },
                })
            ),
        ),
        Shot(
            shot_id="shot_2",
            duration_seconds=5.0,
            site_id="site_hall",
            character_ids=["char_a"],
            visible_entity_ids=["char_a"],
            reference_asset_ids=["ref_subject"],
            frame_plan_mode="start_only",
            start_frame_prompt="CURRENT STATE\nSubject holds a lantern.",
            video_prompt=(
                "PERFORMANCE\nSubject says: \"Follow the path.\"\n\n"
                "SHOT CONSTRAINTS (JSON)\n"
                + json.dumps({
                    "subjects": [{"description": "Subject A"}],
                    "audio": {
                        "music": "none",
                        "dialogue": "Use only speech in PERFORMANCE verbatim.",
                        "voice_profiles": [{"speaker": "Subject A", "voice": "warm alto"}],
                    },
                })
            ),
        ),
    ]
    if with_existing_clips:
        for idx, shot in enumerate(shots, 1):
            clip_file = tmp_path / f"{shot.shot_id}.mp4"
            clip_file.write_bytes(b"fake-mp4")
            clip_id = f"clip_{idx}"
            assets.append(
                AssetRecord(
                    asset_id=clip_id,
                    kind="video",
                    uri=str(clip_file),
                    shot_id=shot.shot_id,
                    status="candidate",
                )
            )
            shot.candidate_clip_asset_ids.append(clip_id)

    return EpisodePackage(
        package_version="episode_package",
        production_id="prod_qa",
        episode_id="ep_qa",
        world_id="w_qa",
        show_id="s_qa",
        title="QA Test",
        premise="Test premise",
        arc="Test arc",
        target_duration_seconds=10.0,
        shots=shots,
        assets=assets,
    )


class _FakeClipEvaluator:
    def __init__(self, outcomes: list[dict]) -> None:
        self._outcomes = list(outcomes)
        self.calls: list[dict] = []

    def evaluate_clip(
        self,
        shot,
        video_path,
        *,
        package=None,
        unit_id=None,
        reference_audio_paths=None,
        reference_image_paths=None,
        model=None,
    ) -> dict:
        self.calls.append({
            "shot_id": shot.shot_id,
            "video_path": str(video_path),
            "reference_audio_paths": reference_audio_paths,
            "reference_image_paths": reference_image_paths,
            "model": model,
        })
        outcome = self._outcomes.pop(0) if self._outcomes else {"passed": True, "flagged_criteria": []}
        flagged = list(outcome.get("flagged_criteria") or [])
        passed = bool(outcome.get("passed", len(flagged) == 0))
        criteria = {
            name: {
                "passed": name not in flagged,
                "confidence": 0.9,
                "observed": f"Observed {name}",
                "rationale": "Failed" if name in flagged else "OK",
                "evidence": [],
            }
            for name in (
                "dialogue_verbatim",
                "speaker_voice_mapping",
                "voice_consistency",
                "audio_cleanliness",
                "character_count_stability",
                "visual_continuity",
                "visual_cleanliness",
            )
        }
        return {
            "shot_id": shot.shot_id,
            "video_path": str(video_path),
            "duration_seconds": 5.0,
            "has_audio": True,
            "sampled_timestamps_seconds": [0.25, 2.5],
            "evaluated_at": "2026-11-23T12:00:00+00:00",
            "evaluator_model": model or DEFAULT_CLIP_QA_MODEL,
            "transcript": [],
            "criteria": criteria,
            "passed": passed,
            "flagged_criteria": flagged,
            "summary": {
                "passed_count": 7 - len(flagged),
                "failed_count": len(flagged),
                "flagged_criteria": flagged,
                "overall_notes": "Flagged" if not passed else "OK",
                "audio_passed": not any(c in flagged for c in ("dialogue_verbatim", "speaker_voice_mapping", "voice_consistency", "audio_cleanliness")),
                "visual_passed": not any(c in flagged for c in ("character_count_stability", "visual_continuity", "visual_cleanliness")),
            },
        }


def test_evaluate_generated_clip_and_record_clip_qa_result(tmp_path: Path):
    pkg = _sample_package(tmp_path, with_existing_clips=True)
    shot2 = pkg.find_shot("shot_2")
    clip2_path = Path(pkg.find_asset("clip_2").uri)
    fake_eval = _FakeClipEvaluator([
        {"passed": False, "flagged_criteria": ["speaker_voice_mapping", "audio_cleanliness"]}
    ])

    refs = collect_reference_audio_clips(pkg, "shot_2")
    assert list(refs) == ["shot_1"]

    qa_result = evaluate_generated_clip(
        pkg,
        shot2,
        clip2_path,
        evaluator=fake_eval,
    )
    assert qa_result["passed"] is False
    assert qa_result["flagged"] is True
    assert qa_result["flagged_criteria"] == ["speaker_voice_mapping", "audio_cleanliness"]
    assert fake_eval.calls[0]["reference_audio_paths"] == refs

    record_clip_qa_result(pkg, "shot_2", "clip_2", qa_result)

    asset2 = pkg.find_asset("clip_2")
    assert clip2_path.is_file()
    assert asset2.metadata["clip_qa_flagged"] is True
    assert asset2.metadata["clip_qa"]["flagged_criteria"] == ["speaker_voice_mapping", "audio_cleanliness"]
    assert pkg.trace["clip_qa"]["shot_2"]["asset_id"] == "clip_2"
    assert pkg.trace["clip_qa"]["shot_2"]["flagged"] is True


def test_director_qa_clips_disabled_leaves_behavior_unchanged(tmp_path: Path):
    pkg = _sample_package(tmp_path)
    pkg.shots = [pkg.shots[0]]
    pkg.target_duration_seconds = 5.0

    fake_eval = _FakeClipEvaluator([{"passed": False, "flagged_criteria": ["dialogue_verbatim"]}])
    animator = AnimatorService(MockProvider(tmp_path / "media"), TelemetrySink(tmp_path / "tel.jsonl"))
    director = DirectorService(animator, telemetry=TelemetrySink(tmp_path / "tel.jsonl"), clip_qa_evaluator=fake_eval)

    result = director.run_until_blocked(
        pkg,
        AutonomyPolicy(
            auto_approve_frames=True,
            auto_approve_clips=True,
            allow_generated_video=True,
            qa_clips=False,
        ),
    )
    assert result.status == "complete"
    assert fake_eval.calls == []
    assert "clip_qa" not in pkg.trace


def test_director_qa_clips_flag_only_keeps_inline_flag_and_continues(tmp_path: Path):
    pkg = _sample_package(tmp_path)
    pkg.shots = [pkg.shots[0]]
    pkg.target_duration_seconds = 5.0

    fake_eval = _FakeClipEvaluator([
        {"passed": False, "flagged_criteria": ["speaker_voice_mapping"]}
    ])
    animator = AnimatorService(MockProvider(tmp_path / "media"), TelemetrySink(tmp_path / "tel.jsonl"))
    director = DirectorService(animator, telemetry=TelemetrySink(tmp_path / "tel.jsonl"), clip_qa_evaluator=fake_eval)

    result = director.run_until_blocked(
        pkg,
        AutonomyPolicy(
            auto_approve_frames=True,
            auto_approve_clips=True,
            allow_generated_video=True,
            qa_clips=True,
            qa_strict=False,
        ),
    )
    assert result.status == "complete"
    assert len(fake_eval.calls) == 1
    approved_id = pkg.shots[0].approved_clip_asset_id
    assert approved_id is not None
    assert pkg.find_asset(approved_id).metadata["clip_qa_flagged"] is True
    assert pkg.trace["clip_qa"]["shot_1"]["flagged_criteria"] == ["speaker_voice_mapping"]


def test_director_qa_clips_strict_blocks_flagged_clip_at_review_clip(tmp_path: Path):
    pkg = _sample_package(tmp_path)
    pkg.shots = [pkg.shots[0]]
    pkg.target_duration_seconds = 5.0

    fake_eval = _FakeClipEvaluator([
        {"passed": False, "flagged_criteria": ["dialogue_verbatim", "audio_cleanliness"]}
    ])
    animator = AnimatorService(MockProvider(tmp_path / "media"), TelemetrySink(tmp_path / "tel.jsonl"))
    director = DirectorService(animator, telemetry=TelemetrySink(tmp_path / "tel.jsonl"), clip_qa_evaluator=fake_eval)

    result = director.run_until_blocked(
        pkg,
        AutonomyPolicy(
            auto_approve_frames=True,
            auto_approve_clips=True,
            allow_generated_video=True,
            qa_clips=True,
            qa_strict=True,
        ),
    )
    assert result.status == "awaiting_review"
    assert result.next_work is not None
    assert result.next_work.action == "review_clip"
    assert "dialogue_verbatim" in result.next_work.reason
    assert "audio_cleanliness" in result.next_work.reason
    assert pkg.shots[0].approved_clip_asset_id is None
    assert pkg.trace["clip_qa"]["shot_1"]["flagged"] is True


def test_director_qa_clips_retries_and_passes_on_retry(tmp_path: Path):
    pkg = _sample_package(tmp_path)
    pkg.shots = [pkg.shots[0]]
    pkg.target_duration_seconds = 5.0

    fake_eval = _FakeClipEvaluator([
        {"passed": False, "flagged_criteria": ["dialogue_verbatim"]},
        {"passed": True, "flagged_criteria": []},
    ])
    animator = AnimatorService(MockProvider(tmp_path / "media"), TelemetrySink(tmp_path / "tel.jsonl"))
    director = DirectorService(animator, telemetry=TelemetrySink(tmp_path / "tel.jsonl"), clip_qa_evaluator=fake_eval)

    result = director.run_until_blocked(
        pkg,
        AutonomyPolicy(
            auto_approve_frames=True,
            auto_approve_clips=True,
            allow_generated_video=True,
            qa_clips=True,
            qa_strict=True,
            qa_max_retries=1,
        ),
    )
    assert result.status == "complete"
    assert len(fake_eval.calls) == 2
    assert len(pkg.shots[0].candidate_clip_asset_ids) == 2
    approved_id = pkg.shots[0].approved_clip_asset_id
    assert approved_id == pkg.shots[0].candidate_clip_asset_ids[-1]
    assert pkg.find_asset(approved_id).metadata["clip_qa_flagged"] is False
    assert pkg.trace["clip_qa"]["shot_1"]["passed"] is True


def test_cli_qa_clips_and_generate_video_qa(tmp_path: Path, monkeypatch, capsys):
    pkg = _sample_package(tmp_path, with_existing_clips=True)
    start_img = tmp_path / "start_1.png"
    start_img.write_bytes(b"png-start")
    pkg.assets.append(
        AssetRecord(
            asset_id="start_1",
            kind="start_frame",
            uri=str(start_img),
            shot_id="shot_1",
            status="approved",
        )
    )
    pkg.shots[0].start_frame_asset_ids.append("start_1")
    pkg.shots[0].approved_start_frame_asset_id = "start_1"
    pkg_path = tmp_path / "package.json"
    save_json(pkg_path, pkg)
    report_path = tmp_path / "report.json"

    fake_eval = _FakeClipEvaluator([
        {"passed": True, "flagged_criteria": []},
        {"passed": False, "flagged_criteria": ["visual_continuity"]},
    ])
    monkeypatch.setattr(clip_qa, "create_clip_qa_evaluator", lambda model=DEFAULT_CLIP_QA_MODEL: fake_eval)

    rc = cli.main([
        "qa-clips",
        "--package",
        str(pkg_path),
        "--write-package",
        "--out",
        str(report_path),
    ])
    assert rc == 0
    stdout_report = json.loads(capsys.readouterr().out)
    assert stdout_report["summary"]["total_clips"] == 2
    assert stdout_report["summary"]["passed_clips"] == 1
    assert stdout_report["summary"]["flagged_clips"] == 1
    assert stdout_report["summary"]["flagged_shots"] == ["shot_2"]
    assert report_path.is_file()

    reloaded = load_package(pkg_path)
    assert reloaded.trace["clip_qa"]["shot_2"]["flagged"] is True
    assert reloaded.find_asset("clip_2").metadata["clip_qa_flagged"] is True

    # Test generate --role video --qa with retry
    fake_eval_gen = _FakeClipEvaluator([
        {"passed": False, "flagged_criteria": ["dialogue_verbatim"]},
        {"passed": True, "flagged_criteria": []},
    ])
    monkeypatch.setattr(clip_qa, "create_clip_qa_evaluator", lambda model=DEFAULT_CLIP_QA_MODEL: fake_eval_gen)
    rc2 = cli.main([
        "generate",
        "--package",
        str(pkg_path),
        "--shot-id",
        "shot_1",
        "--role",
        "video",
        "--provider",
        "mock",
        "--output-dir",
        str(tmp_path / "media_out"),
        "--telemetry",
        str(tmp_path / "tel.jsonl"),
        "--qa",
        "--qa-max-retries",
        "1",
    ])
    assert rc2 == 0
    gen_out = json.loads(capsys.readouterr().out)
    assert gen_out["clip_qa"]["passed"] is True
    assert gen_out["clip_qa"]["flagged"] is False
    assert len(fake_eval_gen.calls) == 2

    parser = cli.build_parser()
    auto_args = parser.parse_args([
        "auto",
        "--package",
        str(pkg_path),
        "--allow-video",
        "--qa",
        "--qa-strict",
        "--qa-model",
        "google/gemini-2.5-flash",
        "--qa-max-retries",
        "2",
    ])
    assert auto_args.qa is True
    assert auto_args.qa_strict is True
    assert auto_args.qa_model == "google/gemini-2.5-flash"
    assert auto_args.qa_max_retries == 2
class _AcousticFakeClipEvaluator:
    def __init__(self, outcomes: list[dict]) -> None:
        self._outcomes = list(outcomes)
        self.calls: list[dict] = []

    def evaluate_clip(
        self,
        shot,
        video_path,
        *,
        package=None,
        unit_id=None,
        reference_audio_paths=None,
        reference_image_paths=None,
        prior_shot_acoustic_observations=None,
        blind_audio_pass=True,
        model=None,
    ) -> dict:
        self.calls.append({
            "shot_id": shot.shot_id,
            "video_path": str(video_path),
            "prior_shot_acoustic_observations": prior_shot_acoustic_observations,
            "blind_audio_pass": blind_audio_pass,
            "model": model,
        })
        outcome = self._outcomes.pop(0) if self._outcomes else {}
        flagged = list(outcome.get("flagged_criteria") or [])
        passed = bool(outcome.get("passed", len(flagged) == 0))
        return {
            "shot_id": shot.shot_id,
            "video_path": str(video_path),
            "duration_seconds": 5.0,
            "has_audio": bool(outcome.get("has_audio", True)),
            "sampled_timestamps_seconds": [0.25, 2.5],
            "evaluated_at": "2026-11-23T12:00:00+00:00",
            "evaluator_model": model or DEFAULT_CLIP_QA_MODEL,
            "blind_acoustic_observation": outcome.get("blind_acoustic_observation"),
            "transcript": list(outcome.get("transcript") or []),
            "criteria": {},
            "passed": passed,
            "flagged_criteria": flagged,
            "summary": {"passed_count": 7 - len(flagged), "failed_count": len(flagged), "flagged_criteria": flagged},
        }


def _make_multi_shot_package(tmp_path: Path, count: int = 4) -> EpisodePackage:
    tmp_path.mkdir(parents=True, exist_ok=True)
    shots: list[Shot] = []
    assets: list[AssetRecord] = []
    for idx in range(1, count + 1):
        shot_id = f"shot_{idx}"
        clip_id = f"clip_{idx}"
        clip_file = tmp_path / f"{shot_id}.mp4"
        clip_file.write_bytes(b"fake-mp4")
        assets.append(
            AssetRecord(
                asset_id=clip_id,
                kind="video",
                uri=str(clip_file),
                shot_id=shot_id,
                status="candidate",
            )
        )
        shots.append(
            Shot(
                shot_id=shot_id,
                duration_seconds=5.0,
                site_id="site_stage",
                character_ids=["char_a", "char_b"],
                visible_entity_ids=["char_a", "char_b"],
                frame_plan_mode="start_only",
                start_frame_prompt="CURRENT STATE\nTwo speakers stand in a room.",
                video_prompt=f"PERFORMANCE\nSpeaker A says: \"Line {idx}.\"",
                candidate_clip_asset_ids=[clip_id],
            )
        )
    return EpisodePackage(
        package_version="episode_package",
        production_id="prod_acoustic",
        episode_id="ep_acoustic",
        world_id="w_acoustic",
        show_id="s_acoustic",
        title="Acoustic Test",
        premise="Test premise",
        arc="Test arc",
        target_duration_seconds=float(count * 5),
        shots=shots,
        assets=assets,
    )


def test_blind_acoustic_observation_preserved_and_recorded(tmp_path: Path):
    pkg = _sample_package(tmp_path, with_existing_clips=True)
    clip_path = Path(pkg.find_asset("clip_1").uri)
    blind_obs = {
        "turns": [
            {
                "timestamp_hint": "0.2s-2.0s",
                "speaker_label": "Speaker 1",
                "perceived_gender": "female",
                "perceived_pitch": "medium",
                "perceived_age": "adult",
                "voice_notes": "warm alto",
                "verbatim_text": "Ready to begin.",
            }
        ],
        "background_music_detected": False,
        "audio_glitches_detected": False,
        "audio_notes": "Clear voice.",
    }
    raw_record = {
        "passed": True,
        "flagged_criteria": [],
        "blind_acoustic_observation": blind_obs,
        "transcript": [
            {
                "timestamp_hint": "0.2s-2.0s",
                "speaker_guess": "Subject A",
                "perceived_voice": "warm alto",
                "text": "Ready to begin.",
            }
        ],
        "criteria": {},
    }

    normalized = _normalize_clip_qa_result(raw_record, video_path=clip_path)
    assert normalized["blind_acoustic_observation"] == blind_obs

    record_clip_qa_result(pkg, "shot_1", "clip_1", normalized)
    assert pkg.find_asset("clip_1").metadata["clip_qa"]["blind_acoustic_observation"] == blind_obs
    assert pkg.trace["clip_qa"]["shot_1"]["blind_acoustic_observation"] == blind_obs


def test_collect_prior_acoustic_observations_limits_and_skips_empty(tmp_path: Path):
    pkg = _make_multi_shot_package(tmp_path, count=5)

    # shot_1: in trace with non-empty turns
    pkg.trace.setdefault("clip_qa", {})["shot_1"] = {
        "blind_acoustic_observation": {
            "turns": [{"speaker_label": "Speaker 1", "verbatim_text": "One."}]
        },
        "transcript": [{"speaker_guess": "Speaker A", "text": "One."}],
    }
    # shot_2: silent / empty turns -> must be skipped
    pkg.trace["clip_qa"]["shot_2"] = {
        "blind_acoustic_observation": {"turns": []},
        "transcript": [],
    }
    # shot_3: only on asset.metadata["clip_qa"] (fallback) with non-empty turns
    pkg.find_asset("clip_3").metadata["clip_qa"] = {
        "blind_acoustic_observation": {
            "turns": [{"speaker_label": "Speaker 2", "verbatim_text": "Three."}]
        },
        "transcript": [{"speaker_guess": "Speaker B", "text": "Three."}],
    }
    # shot_4: in trace with non-empty turns
    pkg.trace["clip_qa"]["shot_4"] = {
        "blind_acoustic_observation": {
            "turns": [{"speaker_label": "Speaker 1", "verbatim_text": "Four."}]
        },
        "transcript": [{"speaker_guess": "Speaker A", "text": "Four."}],
    }

    collected = collect_prior_acoustic_observations(pkg, "shot_5", max_refs=2)
    assert list(collected.keys()) == ["shot_3", "shot_4"]
    assert collected["shot_3"]["blind_turns"] == [{"speaker_label": "Speaker 2", "verbatim_text": "Three."}]
    assert collected["shot_3"]["mapped_transcript"] == [{"speaker_guess": "Speaker B", "text": "Three."}]
    assert collected["shot_4"]["blind_turns"] == [{"speaker_label": "Speaker 1", "verbatim_text": "Four."}]
    assert collect_prior_acoustic_observations(pkg, "shot_1") == {}


def test_qa_package_clips_forwards_prior_observations_with_and_without_recording(tmp_path: Path):
    outcomes = [
        {
            "blind_acoustic_observation": {
                "turns": [{"speaker_label": "Speaker 1", "verbatim_text": "Line 1."}],
            },
            "transcript": [{"speaker_guess": "Speaker A", "text": "Line 1."}],
        },
        {
            # Silent shot: empty turns -> should not be added to prior observations
            "blind_acoustic_observation": {"turns": []},
            "transcript": [],
        },
        {
            "blind_acoustic_observation": {
                "turns": [{"speaker_label": "Speaker 2", "verbatim_text": "Line 3."}],
            },
            "transcript": [{"speaker_guess": "Speaker B", "text": "Line 3."}],
        },
        {
            "blind_acoustic_observation": {
                "turns": [{"speaker_label": "Speaker 1", "verbatim_text": "Line 4."}],
            },
            "transcript": [{"speaker_guess": "Speaker A", "text": "Line 4."}],
        },
    ]

    for record_flag in (True, False):
        pkg = _make_multi_shot_package(tmp_path / f"rec_{record_flag}", count=4)
        fake_eval = _AcousticFakeClipEvaluator(list(outcomes))
        qa_package_clips(
            pkg,
            evaluator=fake_eval,
            record_in_package=record_flag,
            blind_audio_pass=False,
        )

        assert [c["shot_id"] for c in fake_eval.calls] == ["shot_1", "shot_2", "shot_3", "shot_4"]
        assert all(c["blind_audio_pass"] is False for c in fake_eval.calls)
        assert fake_eval.calls[0]["prior_shot_acoustic_observations"] is None
        assert list(fake_eval.calls[1]["prior_shot_acoustic_observations"].keys()) == ["shot_1"]
        assert list(fake_eval.calls[2]["prior_shot_acoustic_observations"].keys()) == ["shot_1"]
        assert list(fake_eval.calls[3]["prior_shot_acoustic_observations"].keys()) == ["shot_1", "shot_3"]
        if record_flag:
            assert "clip_qa" in pkg.trace
            assert pkg.trace["clip_qa"]["shot_3"]["blind_acoustic_observation"] == outcomes[2]["blind_acoustic_observation"]
        else:
            assert "clip_qa" not in pkg.trace


def test_qa_package_clips_seeds_prior_observations_for_unselected_earlier_shots(tmp_path: Path):
    pkg = _make_multi_shot_package(tmp_path, count=3)
    pkg.trace["clip_qa"] = {
        "shot_1": {
            "blind_acoustic_observation": {
                "turns": [{"speaker_label": "Speaker 1", "verbatim_text": "Prior 1."}],
            },
            "transcript": [{"speaker_guess": "Speaker A", "text": "Prior 1."}],
        }
    }
    fake_eval = _AcousticFakeClipEvaluator([
        {
            "blind_acoustic_observation": {
                "turns": [{"speaker_label": "Speaker 2", "verbatim_text": "Line 2."}],
            },
            "transcript": [{"speaker_guess": "Speaker B", "text": "Line 2."}],
        },
        {
            "blind_acoustic_observation": {
                "turns": [{"speaker_label": "Speaker 1", "verbatim_text": "Line 3."}],
            },
            "transcript": [{"speaker_guess": "Speaker A", "text": "Line 3."}],
        },
    ])

    qa_package_clips(
        pkg,
        shot_ids=["shot_2", "shot_3"],
        evaluator=fake_eval,
        record_in_package=False,
    )

    assert [c["shot_id"] for c in fake_eval.calls] == ["shot_2", "shot_3"]
    assert list(fake_eval.calls[0]["prior_shot_acoustic_observations"].keys()) == ["shot_1"]
    assert list(fake_eval.calls[1]["prior_shot_acoustic_observations"].keys()) == ["shot_1", "shot_2"]


def test_subprocess_clip_evaluator_serializes_acoustic_fields(tmp_path: Path, monkeypatch):
    pkg = _sample_package(tmp_path, with_existing_clips=True)
    shot = pkg.find_shot("shot_2")
    clip_path = Path(pkg.find_asset("clip_2").uri)
    prior_obs = {
        "shot_1": {
            "blind_turns": [{"speaker_label": "Speaker 1", "verbatim_text": "Ready to begin."}],
            "mapped_transcript": [{"speaker_guess": "Subject A", "text": "Ready to begin."}],
        }
    }
    captured: dict = {}

    class _ProcResult:
        returncode = 0
        stdout = json.dumps({"passed": True, "flagged_criteria": [], "criteria": {}})
        stderr = ""

    def _fake_run(cmd, *, input, text, capture_output, check):
        captured["cmd"] = cmd
        captured["payload"] = json.loads(input)
        return _ProcResult()

    monkeypatch.setattr(clip_qa.subprocess, "run", _fake_run)

    ev = _SubprocessClipEvaluator(tmp_path / "python")
    result = ev.evaluate_clip(
        shot,
        clip_path,
        package=pkg,
        prior_shot_acoustic_observations=prior_obs,
        blind_audio_pass=False,
    )

    assert result["passed"] is True
    assert captured["payload"]["prior_shot_acoustic_observations"] == prior_obs
    assert captured["payload"]["blind_audio_pass"] is False
    script_src = captured["cmd"][2]
    assert "prior_shot_acoustic_observations=data.get('prior_shot_acoustic_observations')" in script_src
    assert "blind_audio_pass=data.get('blind_audio_pass', True)" in script_src


def test_in_process_adapter_and_simple_mock_evaluator_compatibility(tmp_path: Path):
    pkg = _sample_package(tmp_path, with_existing_clips=True)
    shot2 = pkg.find_shot("shot_2")
    clip2_path = Path(pkg.find_asset("clip_2").uri)

    # Simple mock evaluator without prior_shot_acoustic_observations / blind_audio_pass params
    simple_eval = _FakeClipEvaluator([{"passed": True, "flagged_criteria": []}])
    pkg.trace["clip_qa"] = {
        "shot_1": {
            "blind_acoustic_observation": {
                "turns": [{"speaker_label": "Speaker 1", "verbatim_text": "Ready to begin."}],
            },
            "transcript": [],
        }
    }
    res = evaluate_generated_clip(pkg, shot2, clip2_path, evaluator=simple_eval)
    assert res["passed"] is True
    assert len(simple_eval.calls) == 1

    # _InProcessClipEvaluatorAdapter forwards both new arguments
    class _DummyModel:
        model_fields = frozenset({"shot_id", "duration_seconds"})

        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

        @classmethod
        def model_validate(cls, data):
            return cls(**data)

    class _DummyPkgModel:
        model_fields = frozenset({"episode_id", "shots"})

        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

        @classmethod
        def model_validate(cls, data):
            return cls(**data)

    inner_calls: list[dict] = []

    class _InnerEval:
        def close(self):
            return None

        def evaluate_clip(
            self,
            shot,
            video_path,
            *,
            package=None,
            unit_id=None,
            reference_audio_paths=None,
            reference_image_paths=None,
            prior_shot_acoustic_observations=None,
            blind_audio_pass=True,
            model=None,
        ):
            inner_calls.append({
                "prior_shot_acoustic_observations": prior_shot_acoustic_observations,
                "blind_audio_pass": blind_audio_pass,
            })
            return {"passed": True, "flagged_criteria": [], "criteria": {}}

    adapter = _InProcessClipEvaluatorAdapter(_InnerEval(), _DummyModel, _DummyPkgModel)
    prior_obs = {"shot_1": {"blind_turns": [{"speaker_label": "S1"}], "mapped_transcript": []}}
    out = evaluate_generated_clip(
        pkg,
        shot2,
        clip2_path,
        prior_shot_acoustic_observations=prior_obs,
        blind_audio_pass=False,
        evaluator=adapter,
    )
    assert out["passed"] is True
    assert inner_calls == [{
        "prior_shot_acoustic_observations": prior_obs,
        "blind_audio_pass": False,
    }]
