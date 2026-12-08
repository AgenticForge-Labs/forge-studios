from __future__ import annotations

import base64
from pathlib import Path

import pytest

from forge_studios import cli, storyboard
from forge_studios.animator import AnimatorService
from forge_studios.contracts import AssetRecord, EpisodePackage, Shot
from forge_studios.io import load_package, save_json
from forge_studios.providers.base import MediaRequest, MediaResult
from forge_studios.storyboard import build_storyboard, generate_boundary_candidates
from forge_studios.telemetry import TelemetrySink

_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


class RecordingImageProvider:
    name = "mock"

    def __init__(self, out_dir: Path, *, image_edit_model: str | None = None) -> None:
        self.out_dir = out_dir
        self.image_edit_model = image_edit_model
        self.requests: list[MediaRequest] = []

    def generate(self, request: MediaRequest) -> list[MediaResult]:
        self.requests.append(request)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        idx = len(self.requests)
        path = self.out_dir / f"{request.shot_id}-{request.role}-{idx}.png"
        path.write_bytes(_PNG)
        return [
            MediaResult(
                uri=str(path.resolve()),
                provider=self.name,
                model=self.image_edit_model or "mock-image",
            )
        ]


class FakeRenderedEvaluator:
    def __init__(self, outcomes: list[dict]) -> None:
        self._outcomes = list(outcomes)
        self.calls: list[dict] = []
        self.closed = False

    def evaluate_frame(
        self,
        *,
        image_path,
        shot,
        frame_role="start_frame",
        reference_image_paths=None,
    ):
        self.calls.append(
            {
                "image_path": str(image_path),
                "shot_id": shot.shot_id,
                "frame_role": frame_role,
                "reference_image_paths": reference_image_paths,
            }
        )
        outcome = self._outcomes.pop(0)
        failed = list(outcome.get("failed_criteria") or [])
        passed = outcome.get("passed", len(failed) == 0)
        return {
            "evaluation_id": f"eval_{len(self.calls)}",
            "evaluator_model": outcome.get("evaluator_model", "test/vlm"),
            "summary": {
                "passed": passed,
                "score": 1.0 if passed else 0.875,
                "failed_criteria": failed,
            },
            "criteria": outcome.get("criteria") or {
                name: {
                    "passed": False,
                    "confidence": 0.9,
                    "observed": outcome.get("observed", "Issue observed"),
                    "rationale": outcome.get("rationale", "Must fix mutable state."),
                    "evidence": outcome.get("evidence", ["stale prop visible"]),
                }
                for name in failed
            },
        }

    def close(self) -> None:
        self.closed = True


def _make_package(tmp_path: Path, *, shots: list[Shot]) -> EpisodePackage:
    canon_char = tmp_path / "canon_char.png"
    canon_char.write_bytes(_PNG)
    canon_site = tmp_path / "canon_site.png"
    canon_site.write_bytes(_PNG)
    total_duration = sum(s.duration_seconds for s in shots)
    return EpisodePackage(
        production_id="run-verify",
        episode_id="ep-verify",
        show_id="test-show",
        title="Verify Test",
        arc="Arc 1",
        target_duration_seconds=total_duration,
        shots=shots,
        assets=[
            AssetRecord(
                asset_id="canon_char",
                kind="reference_image",
                entity_id="character_hero",
                uri=str(canon_char),
                role="canonical-identity",
                status="canon",
                authority="locked",
            ),
            AssetRecord(
                asset_id="canon_site",
                kind="reference_image",
                entity_id="place_ruins",
                uri=str(canon_site),
                role="canonical-establishing",
                status="canon",
                authority="locked",
            ),
        ],
    )


def test_cli_verify_flags_defaults_and_no_spend_without_generate(tmp_path: Path, monkeypatch):
    parser = cli.build_parser()
    defaults = parser.parse_args(["storyboard", "--package", "p.json", "--out", "o.html"])
    assert defaults.verify is False
    assert defaults.max_retries == 1
    assert defaults.vision_model is None

    pkg = _make_package(
        tmp_path,
        shots=[
            Shot(
                shot_id="s1",
                duration_seconds=8,
                site_id="place_ruins",
                reference_asset_ids=["canon_char"],
                start_frame_prompt="Hero standing in ruins.",
                video_prompt="Hero looks left.",
            )
        ],
    )
    pkg_path = save_json(tmp_path / "package.json", pkg)

    called = []
    monkeypatch.setattr(storyboard, "create_rendered_evaluator", lambda **kw: called.append(kw))
    out_html = tmp_path / "board.html"
    cli.main(["storyboard", "--package", str(pkg_path), "--out", str(out_html), "--verify"])
    assert called == []
    assert out_html.is_file()

    with pytest.raises(ValueError, match="non-negative"):
        cli.main([
            "storyboard", "--package", str(pkg_path), "--out", str(out_html),
            "--max-retries", "-1",
        ])


def test_verify_passes_on_first_try_without_retry(tmp_path: Path):
    pkg = _make_package(
        tmp_path,
        shots=[
            Shot(
                shot_id="s1",
                duration_seconds=8,
                site_id="place_ruins",
                reference_asset_ids=["canon_char"],
                start_frame_prompt="Hero standing in courtyard.",
                video_prompt="Hero turns.",
            )
        ],
    )
    provider = RecordingImageProvider(tmp_path / "media")
    animator = AnimatorService(provider, TelemetrySink(tmp_path / "telemetry.jsonl"))
    evaluator = FakeRenderedEvaluator([{"passed": True}])

    report: dict = {}
    generated = generate_boundary_candidates(
        pkg,
        animator,
        verify=True,
        max_retries=1,
        evaluator=evaluator,
        verification_report=report,
    )

    assert len(generated) == 1
    assert len(provider.requests) == 1
    assert len(evaluator.calls) == 1
    assert evaluator.calls[0]["reference_image_paths"] == {"canon_char": Path(pkg.find_asset("canon_char").uri)}
    assert generated[0].metadata["verification"]["passed"] is True
    assert generated[0].metadata["verification"]["attempt"] == 1
    assert report["s1"]["start_frame"]["passed"] is True
    assert report["s1"]["start_frame"]["attempts"] == 1
    assert pkg.trace["storyboard_verification"]["s1"]["start_frame"]["passed"] is True

    board = build_storyboard(pkg, tmp_path / "storyboard.html")
    assert "Verified PASS" in board.read_text()


def test_verify_retries_with_targeted_correction_and_preserves_authored_prompt(tmp_path: Path):
    authored_prompt = (
        "IMAGE PROMPT\nCURRENT STATE\nThe socket is empty.\n\n"
        "EDIT\nMedium shot of hero in courtyard."
    )
    pkg = _make_package(
        tmp_path,
        shots=[
            Shot(
                shot_id="s1",
                duration_seconds=8,
                site_id="place_ruins",
                reference_asset_ids=["canon_char"],
                start_frame_prompt=authored_prompt,
                video_prompt="Hero turns.",
            )
        ],
    )
    pkg_path = save_json(tmp_path / "package.json", pkg)
    provider = RecordingImageProvider(tmp_path / "media")
    animator = AnimatorService(provider, TelemetrySink(tmp_path / "telemetry.jsonl"))
    evaluator = FakeRenderedEvaluator([
        {
            "passed": False,
            "failed_criteria": ["mutable_state_fidelity"],
            "evidence": ["socket still filled instead of empty"],
            "rationale": "Rendered pixels reverted to canonical reference prop instead of honoring empty socket.",
        },
        {"passed": True},
    ])

    generated = generate_boundary_candidates(
        pkg,
        animator,
        verify=True,
        max_retries=1,
        evaluator=evaluator,
        on_frame_complete=lambda p, _s, _r, _a: save_json(pkg_path, p),
    )

    assert len(provider.requests) == 2
    assert len(evaluator.calls) == 2
    assert len(generated) == 2
    assert provider.requests[0].prompt == authored_prompt
    assert "TARGETED VERIFICATION CORRECTIONS" in provider.requests[1].prompt
    assert "mutable_state_fidelity" in provider.requests[1].prompt
    assert "socket still filled instead of empty" in provider.requests[1].prompt

    # Authored prompt on the Shot model and saved JSON package must never be mutated.
    assert pkg.shots[0].start_frame_prompt == authored_prompt
    saved = load_package(pkg_path)
    assert saved.shots[0].start_frame_prompt == authored_prompt
    assert len(saved.shots[0].start_frame_asset_ids) == 2
    assert saved.trace["storyboard_verification"]["s1"]["start_frame"]["passed"] is True
    assert saved.trace["storyboard_verification"]["s1"]["start_frame"]["attempts"] == 2
    assert saved.find_asset(saved.shots[0].start_frame_asset_ids[0]).metadata["verification"]["passed"] is False
    assert saved.find_asset(saved.shots[0].start_frame_asset_ids[1]).metadata["verification"]["passed"] is True


def test_verify_exhausts_max_retries_and_records_final_failure(tmp_path: Path):
    pkg = _make_package(
        tmp_path,
        shots=[
            Shot(
                shot_id="s1",
                duration_seconds=8,
                site_id="place_ruins",
                reference_asset_ids=["canon_char"],
                start_frame_prompt="Hero standing in ruins.",
                video_prompt="Hero turns.",
            )
        ],
    )
    provider = RecordingImageProvider(tmp_path / "media")
    animator = AnimatorService(provider, TelemetrySink(tmp_path / "telemetry.jsonl"))
    evaluator = FakeRenderedEvaluator([
        {"passed": False, "failed_criteria": ["character_count"], "evidence": ["two characters visible"]},
        {"passed": False, "failed_criteria": ["character_count"], "evidence": ["duplicate character remains"]},
        {"passed": False, "failed_criteria": ["character_count"], "evidence": ["still duplicated"]},
    ])

    generated = generate_boundary_candidates(
        pkg,
        animator,
        verify=True,
        max_retries=2,
        evaluator=evaluator,
    )

    assert len(generated) == 3
    assert len(provider.requests) == 3
    summary = pkg.trace["storyboard_verification"]["s1"]["start_frame"]
    assert summary["passed"] is False
    assert summary["attempts"] == 3
    assert summary["max_attempts"] == 3
    assert summary["failed_criteria"] == ["character_count"]

    board = build_storyboard(pkg, tmp_path / "storyboard.html")
    assert "Verified FAIL (character_count)" in board.read_text()


def test_cli_storyboard_verify_forwards_vision_model_and_retries(tmp_path: Path, monkeypatch):
    pkg = _make_package(
        tmp_path,
        shots=[
            Shot(
                shot_id="s1",
                duration_seconds=8,
                site_id="place_ruins",
                reference_asset_ids=["canon_char"],
                start_frame_prompt="Hero standing in ruins.",
                video_prompt="Hero turns.",
            )
        ],
    )
    pkg_path = save_json(tmp_path / "package.json", pkg)
    provider = RecordingImageProvider(tmp_path / "media")
    evaluator = FakeRenderedEvaluator([
        {"passed": False, "failed_criteria": ["visual_cleanliness"], "evidence": ["text overlay"]},
        {"passed": True},
    ])
    captured_models: list[str | None] = []

    monkeypatch.setattr(cli, "_provider", lambda *_a, **_kw: provider)

    def fake_create_evaluator(*, vision_model=None):
        captured_models.append(vision_model)
        return evaluator

    monkeypatch.setattr(storyboard, "create_rendered_evaluator", fake_create_evaluator)

    out_html = tmp_path / "storyboard.html"
    cli.main([
        "storyboard",
        "--package", str(pkg_path),
        "--out", str(out_html),
        "--generate",
        "--verify",
        "--max-retries", "1",
        "--vision-model", "custom/vlm-check",
        "--output-dir", str(tmp_path / "media"),
        "--telemetry", str(tmp_path / "telemetry.jsonl"),
    ])

    assert captured_models == ["custom/vlm-check"]
    assert evaluator.closed is True
    assert len(provider.requests) == 2
    saved = load_package(pkg_path)
    assert saved.trace["storyboard_verification"]["s1"]["start_frame"]["passed"] is True
    assert "Verified PASS" in out_html.read_text()


def test_site_state_continuity_passthrough_rules(tmp_path: Path):
    s1 = Shot(
        shot_id="s1",
        duration_seconds=6,
        site_id="place_ruins",
        site_area_id="altar_view",
        reference_asset_ids=["canon_site"],
        start_frame_prompt="Wide view of intact stone altar.",
        video_prompt="A burst scorches the altar.",
    )
    s2_same_site_mutated = Shot(
        shot_id="s2",
        duration_seconds=6,
        site_id="place_ruins",
        site_area_id="altar_view",
        reference_asset_ids=["canon_site"],
        start_frame_prompt=(
            "IMAGE PROMPT\n"
            "CURRENT STATE\n"
            "The stone altar bears a dark scorch ring and the ambient lighting is dimmed.\n\n"
            "EDIT\nMedium shot of the scorched altar."
        ),
        video_prompt="Dust settles on the altar.",
    )
    s3_same_site_no_mutation = Shot(
        shot_id="s3",
        duration_seconds=6,
        site_id="place_ruins",
        site_area_id="altar_view",
        reference_asset_ids=["canon_site"],
        start_frame_prompt="Plain shot without mutable state cues.",
        video_prompt="Wind blows across stones.",
    )
    s4_different_site_mutated = Shot(
        shot_id="s4",
        duration_seconds=6,
        site_id="place_forest",
        site_area_id="clearing",
        reference_asset_ids=["canon_char"],
        start_frame_prompt=(
            "IMAGE PROMPT\n"
            "CURRENT STATE\n"
            "The forest clearing ground is scorched and dimmed by smoke.\n\n"
            "EDIT\nWide shot of clearing."
        ),
        video_prompt="Smoke drifts.",
    )

    pkg = _make_package(tmp_path, shots=[s1, s2_same_site_mutated, s3_same_site_no_mutation, s4_different_site_mutated])
    provider = RecordingImageProvider(tmp_path / "media", image_edit_model="openai/gpt-image-2/edit")
    animator = AnimatorService(provider, TelemetrySink(tmp_path / "telemetry.jsonl"))

    generated = generate_boundary_candidates(pkg, animator)
    assert len(generated) == 4

    s1_uri = generated[0].uri
    canon_site_uri = pkg.find_asset("canon_site").uri
    canon_char_uri = pkg.find_asset("canon_char").uri

    # s1: only canonical site ref
    assert provider.requests[0].reference_assets == (canon_site_uri,)

    # s2: same site + persistent site-state mutation -> includes s1's generated frame as auxiliary ref
    assert provider.requests[1].reference_assets == (canon_site_uri, s1_uri)
    assert "SITE-STATE & LIGHTING CONTINUITY REFERENCE: @image2" in provider.requests[1].prompt
    assert "without overriding canonical character designs or canonical site geometry" in provider.requests[1].prompt
    ref_inputs_s2 = generated[1].metadata["generation"]["reference_inputs"]
    assert ref_inputs_s2[1]["production_role"] == "site_state_continuity"
    assert ref_inputs_s2[1]["source_shot_id"] == "s1"
    # Authored shot.reference_asset_ids on package must remain unmutated
    assert pkg.find_shot("s2").reference_asset_ids == ["canon_site"]

    # s3: same site, NO persistent site state -> NO passthrough ref
    assert provider.requests[2].reference_assets == (canon_site_uri,)
    assert "SITE-STATE" not in provider.requests[2].prompt

    # s4: different site -> NO passthrough ref
    assert provider.requests[3].reference_assets == (canon_char_uri,)
    assert "SITE-STATE" not in provider.requests[3].prompt


def test_site_state_continuity_respects_max_references_limit(tmp_path: Path):
    s1 = Shot(
        shot_id="s1",
        duration_seconds=6,
        site_id="place_ruins",
        reference_asset_ids=["canon_site"],
        start_frame_prompt="Initial wide shot.",
        video_prompt="Flame hits altar.",
    )
    s2 = Shot(
        shot_id="s2",
        duration_seconds=6,
        site_id="place_ruins",
        reference_asset_ids=["canon_site"],
        start_frame_prompt=(
            "IMAGE PROMPT\nCURRENT STATE\nThe altar has a dark scorch ring.\n\n"
            "EDIT\nClose shot of altar."
        ),
        video_prompt="Smoke rises.",
    )

    pkg = _make_package(tmp_path, shots=[s1, s2])
    # fal-ai/flux-pro/kontext has max_references == 1; s2 already uses 1 canonical reference.
    provider = RecordingImageProvider(tmp_path / "media", image_edit_model="fal-ai/flux-pro/kontext")
    animator = AnimatorService(provider, TelemetrySink(tmp_path / "telemetry.jsonl"))

    generate_boundary_candidates(pkg, animator)
    canon_site_uri = pkg.find_asset("canon_site").uri
    assert provider.requests[1].reference_assets == (canon_site_uri,)
    assert "SITE-STATE" not in provider.requests[1].prompt


def test_site_state_continuity_never_crosses_views_or_stale_epochs_or_location_only(tmp_path: Path):
    s1_est_pre = Shot(
        shot_id="s1",
        duration_seconds=6,
        site_id="place_ruins",
        reference_asset_ids=["canon_site"],
        start_frame_prompt=(
            "IMAGE PROMPT\nCURRENT STATE\n"
            "Keep current mutable state small red hero.location = standing-stone ruin.\n\n"
            "EDIT\nWide establishing shot before mutation."
        ),
        video_prompt="Hero arrives.",
    )
    s2_altar_mutates = Shot(
        shot_id="s2",
        duration_seconds=6,
        site_id="place_ruins",
        reference_asset_ids=["canon_site"],
        start_frame_prompt=(
            "IMAGE PROMPT\nCURRENT STATE\n"
            "Keep current mutable state small red hero.location = standing-stone ruin.\n\n"
            "EDIT\nClose altar view during scorch event."
        ),
        video_prompt="Altar scorches and dims.",
    )
    s3_altar_after = Shot(
        shot_id="s3",
        duration_seconds=6,
        site_id="place_ruins",
        reference_asset_ids=["canon_site"],
        start_frame_prompt=(
            "IMAGE PROMPT\nCURRENT STATE\n"
            "The altar has a dark scorch ring and dimmed runes.\n\n"
            "EDIT\nClose altar view after scorch event."
        ),
        video_prompt="Dust settles.",
    )
    s4_est_after = Shot(
        shot_id="s4",
        duration_seconds=6,
        site_id="place_ruins",
        reference_asset_ids=["canon_site"],
        start_frame_prompt=(
            "IMAGE PROMPT\nCURRENT STATE\n"
            "The altar has a dark scorch ring and dimmed runes.\n\n"
            "EDIT\nWide establishing view after scorch event."
        ),
        video_prompt="Characters step toward the exit.",
    )
    s5_south_after = Shot(
        shot_id="s5",
        duration_seconds=6,
        site_id="place_ruins",
        reference_asset_ids=["canon_site"],
        start_frame_prompt=(
            "IMAGE PROMPT\nCURRENT STATE\n"
            "The ambient lighting is dimmed.\n\n"
            "EDIT\nRear view facing outward down the trail."
        ),
        video_prompt="Characters look down the trail.",
    )

    pkg = _make_package(tmp_path, shots=[s1_est_pre, s2_altar_mutates, s3_altar_after, s4_est_after, s5_south_after])
    pkg.trace["spatial_context_by_shot"] = {
        "s1": {"resolved_site_view_id": "view_establishing"},
        "s2": {"resolved_site_view_id": "view_altar"},
        "s3": {"resolved_site_view_id": "view_altar"},
        "s4": {"resolved_site_view_id": "view_establishing"},
        "s5": {"resolved_site_view_id": "view_south"},
    }
    pkg.trace["persistent_state_by_shot"] = {
        "s1": {"before": {}, "after": {}},
        "s2": {"before": {}, "after": {"place_ruins": {"scorch": True, "light": "dimmed"}}},
        "s3": {
            "before": {"place_ruins": {"scorch": True, "light": "dimmed"}},
            "after": {"place_ruins": {"scorch": True, "light": "dimmed"}},
        },
        "s4": {
            "before": {"place_ruins": {"scorch": True, "light": "dimmed"}},
            "after": {"place_ruins": {"scorch": True, "light": "dimmed"}},
        },
        "s5": {
            "before": {"place_ruins": {"scorch": True, "light": "dimmed"}},
            "after": {"place_ruins": {"scorch": True, "light": "dimmed"}},
        },
    }

    provider = RecordingImageProvider(tmp_path / "media", image_edit_model="openai/gpt-image-2/edit")
    animator = AnimatorService(provider, TelemetrySink(tmp_path / "telemetry.jsonl"))
    generated = generate_boundary_candidates(pkg, animator)

    canon_site_uri = pkg.find_asset("canon_site").uri
    s2_uri = generated[1].uri

    # s1 and s2: location-only state must NOT trigger site_state_continuity
    assert provider.requests[0].reference_assets == (canon_site_uri,)
    assert provider.requests[1].reference_assets == (canon_site_uri,)

    # s3: same view (view_altar) AND matching post-scorch state epoch -> inherits s2
    assert provider.requests[2].reference_assets == (canon_site_uri, s2_uri)
    assert "SITE-STATE & LIGHTING CONTINUITY REFERENCE: @image2" in provider.requests[2].prompt

    # s4: view_establishing differs from s3 (view_altar) and s1's view_establishing was pre-scorch -> NO continuity ref
    assert provider.requests[3].reference_assets == (canon_site_uri,)
    assert "SITE-STATE" not in provider.requests[3].prompt

    # s5: view_south has no prior frame -> MUST NOT receive s3/s4 from incompatible angles
    assert provider.requests[4].reference_assets == (canon_site_uri,)
    assert "SITE-STATE" not in provider.requests[4].prompt
