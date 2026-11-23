from forge_studios.animator import AnimatorService
from forge_studios.animator.service import _reference_input
from forge_studios.contracts import AssetRecord, EpisodePackage, Shot
from forge_studios.frame_plan import validate_frame_plans
from forge_studios.providers import MockProvider
from forge_studios.providers.base import MediaRequest
from forge_studios.providers.fal import FalProvider
from forge_studios.telemetry import TelemetrySink
from forge_studios.io import save_json


def package():
    return EpisodePackage(
        package_version="episode_package",
        production_id="p",
        episode_id="e",
        world_id="w",
        show_id="s",
        title="Episode",
        arc="A small discovery.",
        target_duration_seconds=40,
        shots=[
            Shot(
                shot_id="one", duration_seconds=20,
                site_id="place", reference_asset_ids=["ref"],
                start_frame_prompt="Ember rests on the altar with closed eyes in a wide objective view.",
                end_frame_prompt="Ember stands alert at the altar edge in a medium objective view.",
                video_prompt="Ember opens his eyes, rises, speaks in his established voice, and finishes standing at the edge.",
            ),
            Shot(
                shot_id="two", duration_seconds=20,
                site_id="place", reference_asset_ids=["ref"],
                inherits_start_from_shot_id="one",
                start_frame_prompt="Ember stands alert at the altar edge in a medium objective view.",
                end_frame_prompt="Ember stands at the southern opening looking toward the path in a wide objective view.",
                video_prompt="Ember walks from the altar to the southern opening while the objective camera tracks beside him.",
            ),
        ],
        assets=[AssetRecord(asset_id="ref", entity_id="place", kind="reference_image", uri="/tmp/ref.png", status="canon")],
    )


def test_current_package_validates_without_scene_or_route_fields(tmp_path):
    value = package()
    assert validate_frame_plans(value) == []
    path = save_json(tmp_path / "package.json", value)
    text = path.read_text()
    assert '"scenes"' not in text
    assert '"execution_route"' not in text
    assert '"frame_plan"' not in text


def test_visual_constraints_are_part_of_the_public_handoff():
    value = package()
    value.shots[0].visual_constraints = {
        "must_show": ["raised circular altar"],
        "must_not_show": ["arch", "glowing rune grooves"],
    }

    payload = value.model_dump(mode="json", exclude_none=True)

    assert payload["package_version"] == "episode_package"
    assert payload["shots"][0]["visual_constraints"]["must_show"] == ["raised circular altar"]
    assert payload["shots"][0]["visual_constraints"]["must_not_show"] == [
        "arch",
        "glowing rune grooves",
    ]


def test_reference_uses_are_public_and_override_catalog_default_for_provider():
    value = package()
    value.shots[0].reference_uses = {
        "ref": (
            "Supporting site reference only: distant background landmark visible beyond "
            "the path. Do not use it as the primary scene composition."
        )
    }

    payload = value.model_dump(mode="json", exclude_none=True, exclude_defaults=True)
    assert payload["shots"][0]["reference_uses"]["ref"].startswith(
        "Supporting site reference only"
    )

    reference = _reference_input(
        value,
        value.shots[0],
        "ref",
        start_id=None,
    )
    assert reference["use"].startswith("Supporting site reference only")
    assert "primary scene composition" in reference["use"]


def test_reference_uses_must_target_bound_reference_assets():
    import pytest

    value = package()
    with pytest.raises(ValueError, match="reference_uses names assets"):
        value.shots[0].__class__(
            shot_id="bad",
            duration_seconds=20,
            site_id="place",
            reference_asset_ids=["ref"],
            reference_uses={"not_bound": "supporting landmark"},
            start_frame_prompt="A settled frame.",
            video_prompt="A short action.",
        )



def test_studios_sends_package_prompt_verbatim(tmp_path):
    value = package()
    authored = (
        "REFERENCES\n"
        "@image1: base composition; preserve its geometry and viewpoint.\n\n"
        "EDIT\n"
        "Add exactly one character on the existing surface.\n\n"
        "OUTPUT\nSingle clean 16:9 cinematic frame. No text, UI, or collage."
    )
    value.shots[0].start_frame_prompt = authored

    service = AnimatorService(
        MockProvider(tmp_path / "media"),
        TelemetrySink(tmp_path / "telemetry.jsonl"),
    )
    service.generate(value, "one", role="start_frame")

    attempt = value.trace["generation_attempts"][-1]
    assert attempt["prompt"] == authored


def test_fal_reference_transport_does_not_append_prompt_text():
    payload = FalProvider._image_reference_payload(
        "fal-ai/kling-image/o3/image-to-image",
        ["https://example.test/one.png", "https://example.test/two.png"],
    )

    assert payload == {
        "image_urls": [
            "https://example.test/one.png",
            "https://example.test/two.png",
        ]
    }


def test_fal_kling_prompt_limit_fails_before_provider_call():
    import pytest

    provider = FalProvider(
        image_edit_model="fal-ai/kling-image/o3/image-to-image",
    )
    request = MediaRequest(
        kind="image",
        shot_id="one",
        role="start_frame",
        prompt="x" * 2501,
        reference_assets=("https://example.test/one.png",),
    )
    model = provider.model_for(request)

    with pytest.raises(ValueError, match="up to 2500 characters"):
        provider._apply_profile_defaults(
            request,
            model,
            {"prompt": request.prompt},
        )


def test_fal_ltx_fast_video_prompt_limit_fails_before_provider_call():
    import pytest

    provider = FalProvider(mode="normal", video_model="fal-ai/ltx-2.3/image-to-video/fast")
    request = MediaRequest(
        kind="video", shot_id="one", role="video", prompt="x" * 5001,
        duration_seconds=20,
    )
    model = provider.model_for(request)
    with pytest.raises(ValueError, match="up to 5000 characters"):
        provider._apply_profile_defaults(request, model, {"prompt": request.prompt})


def test_fal_ltx_fast_duration_uses_numeric_provider_field():
    provider = FalProvider(mode="normal", video_model="fal-ai/ltx-2.3/image-to-video/fast")
    request = MediaRequest(
        kind="video", shot_id="one", role="video", prompt="A short action.",
        duration_seconds=20,
    )
    model = provider.model_for(request)
    payload = {"prompt": request.prompt}
    provider._apply_profile_defaults(request, model, payload)
    assert payload["duration"] == 20
    assert isinstance(payload["duration"], int)


def test_fal_translates_only_reference_alias_casing_for_kling():
    authored = "REFERENCES\n@image1: character identity.\n@image2: base composition.\n\nEDIT\nMove the character."
    assert FalProvider._provider_prompt(
        "fal-ai/flux-2-pro/edit",
        authored,
    ) == authored
    assert FalProvider._provider_prompt(
        "fal-ai/kling-image/o3/image-to-image",
        authored,
    ) == authored.replace("@image1", "@Image1").replace("@image2", "@Image2")
