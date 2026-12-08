from __future__ import annotations

from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator


class FramePlan(BaseModel):
    """Internal boundary state compiled from the public package.

    mode controls whether this shot authors an outgoing destination frame.
    chain_from_shot_id independently controls whether its incoming start is the
    exact approved endpoint of the preceding shot.
    """

    model_config = ConfigDict(extra="forbid")
    mode: Literal["start_only", "start_and_end"] = "start_only"
    chain_from_shot_id: str | None = None
    start_asset_id: str | None = None
    end_asset_id: str | None = None
    capture_generated_first_frame: bool = False
    capture_generated_last_frame: bool = False


class VocabularySelection(BaseModel):
    """Stable semantic vocabulary choice preserved from Forge Worlds."""

    model_config = ConfigDict(extra="forbid")

    vocabulary_id: str
    term_id: str
    purpose: str = ""


class Shot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shot_id: str
    duration_seconds: float = Field(gt=0, allow_inf_nan=False)
    shot_type: Literal["generated", "finished_clip"] = "generated"
    site_id: str | None = None
    site_area_id: str | None = None
    character_ids: list[str] = Field(default_factory=list)
    visible_entity_ids: list[str] = Field(default_factory=list)
    cinematic_choices: list[VocabularySelection] = Field(default_factory=list)
    reference_asset_ids: list[str] = Field(default_factory=list)
    reference_uses: dict[str, str] = Field(default_factory=dict)
    frame_plan_mode: Literal["start_only", "start_and_end"] | None = None
    inherits_start_from_shot_id: str | None = None
    start_frame_prompt: str | None = None
    video_prompt: str | None = None
    end_frame_prompt: str | None = None
    start_frame_asset_ids: list[str] = Field(default_factory=list)
    approved_start_frame_asset_id: str | None = None
    end_frame_asset_ids: list[str] = Field(default_factory=list)
    approved_end_frame_asset_id: str | None = None
    candidate_clip_asset_ids: list[str] = Field(default_factory=list)
    approved_clip_asset_id: str | None = None
    final_clip_asset_id: str | None = None
    status: str = "prompt_ready"

    # Internal adapters for deterministic Studios services. They are excluded from
    # EpisodePackage serialization and are not creative LLM fields.
    source_shot_ids: list[str] = Field(default_factory=list, exclude=True)
    purpose: str = Field(default="", exclude=True)
    visual: str = Field(default="", exclude=True)
    entity_ids: list[str] = Field(default_factory=list, exclude=True)
    dialogue_ids: list[str] = Field(default_factory=list, exclude=True)
    camera: dict[str, Any] = Field(default_factory=dict, exclude=True)
    visual_constraints: dict[str, Any] = Field(default_factory=dict)
    performance_intent: dict[str, Any] = Field(default_factory=dict, exclude=True)
    edit_intent: dict[str, Any] = Field(default_factory=dict, exclude=True)
    continuity_asset_ids: list[str] = Field(default_factory=list, exclude=True)
    execution_route: Literal["animator"] = Field(default="animator", exclude=True)
    render_strategy: Literal["generated_video"] = Field(default="generated_video", exclude=True)
    frame_plan: FramePlan = Field(default_factory=FramePlan, exclude=True)
    provider_options: dict[str, Any] = Field(default_factory=dict, exclude=True)

    @model_validator(mode="after")
    def compile_internal_video_state(self) -> Shot:
        if self.shot_type == "finished_clip":
            if not self.approved_clip_asset_id or self.final_clip_asset_id:
                raise ValueError("finished_clip requires one approved_clip_asset_id")
            if any(value is not None for value in (
                self.start_frame_prompt, self.end_frame_prompt, self.video_prompt,
                self.frame_plan_mode, self.inherits_start_from_shot_id,
                self.approved_start_frame_asset_id, self.approved_end_frame_asset_id,
            )) or any((
                self.reference_asset_ids, self.reference_uses, self.start_frame_asset_ids,
                self.end_frame_asset_ids, self.candidate_clip_asset_ids,
            )):
                raise ValueError("finished_clip cannot carry generation inputs or candidates")
            return self
        if self.duration_seconds > 20:
            raise ValueError("generated shot duration cannot exceed 20s")
        if self.site_id is None or self.start_frame_prompt is None or self.video_prompt is None:
            raise ValueError("generated shot requires site_id, start_frame_prompt and video_prompt")
        unknown_reference_uses = set(self.reference_uses) - set(self.reference_asset_ids)
        if unknown_reference_uses:
            raise ValueError(
                f"reference_uses names assets not present in reference_asset_ids: {sorted(unknown_reference_uses)}"
            )
        mode = self.frame_plan_mode or (
            "start_and_end" if (self.end_frame_prompt or "").strip() else "start_only"
        )
        self.frame_plan_mode = mode
        self.source_shot_ids = [self.shot_id]
        self.visual = self.end_frame_prompt or self.start_frame_prompt
        self.entity_ids = list(dict.fromkeys([
            *self.character_ids,
            *self.visible_entity_ids,
            self.site_id,
        ]))
        self.continuity_asset_ids = list(self.reference_asset_ids)
        self.frame_plan.mode = mode
        self.frame_plan.chain_from_shot_id = self.inherits_start_from_shot_id
        self.edit_intent = {
            "transition_mode": "inherit_endpoint" if self.inherits_start_from_shot_id else "new_composition"
        }
        if mode == "start_and_end" and not (self.end_frame_prompt or "").strip():
            raise ValueError("start_and_end shot requires end_frame_prompt")
        if mode == "start_only" and self.end_frame_prompt is not None:
            raise ValueError("start_only shot must not carry end_frame_prompt")
        return self


class AssetRecord(BaseModel):
    model_config = ConfigDict(extra="allow")
    asset_id: str = Field(default_factory=lambda: f"asset_{uuid4().hex}")
    world_id: str | None = None
    entity_id: str | None = None
    related_entity_ids: list[str] = Field(default_factory=list)
    kind: str
    uri: str
    storage_key: str | None = None
    status: str = "candidate"
    authority: str = "generated"
    episode_id: str | None = None
    shot_id: str | None = None
    attempt_id: str | None = None
    source_asset_ids: list[str] = Field(default_factory=list)
    provider: str | None = None
    model: str | None = None
    logical_key: str | None = None
    role: str | None = None
    tags: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class NarrationLine(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    line_id: str = Field(min_length=1)
    words: str = Field(min_length=1, max_length=50_000)
    voice: str = Field(default="lucian", min_length=1)
    model: str = Field(default="heygen/heygen-voice-1-turbo", min_length=1)
    start_seconds: float | None = Field(default=None, ge=0)
    shot_id: str | None = Field(default=None, min_length=1)
    offset_seconds: float = Field(default=0, ge=0)
    gain_db: float = 0
    caption: str | None = Field(default=None, min_length=1)
    speed: float | None = Field(default=None, gt=0, le=4)

    @model_validator(mode="after")
    def validate_line(self) -> NarrationLine:
        if (self.start_seconds is None) == (self.shot_id is None):
            raise ValueError("narration requires either start_seconds or shot_id")
        if self.shot_id is None and self.offset_seconds:
            raise ValueError("narration offset_seconds requires shot_id")
        for name in ("line_id", "words", "voice", "model", "caption"):
            value = getattr(self, name)
            if value is not None and not value.strip():
                raise ValueError(f"narration {name} cannot be blank")
        return self


class AudioMaster(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    integrated_lufs: float = Field(ge=-70, le=-5)
    true_peak_dbtp: float = Field(ge=-9, le=0)
    duck_music: bool = True


class EpisodePackage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    package_version: Literal["episode_package"] = "episode_package"
    production_id: str
    episode_id: str
    revision: int = 1
    world_id: str | None = None
    show_id: str
    title: str
    premise: str = ""
    arc: str
    tone: str = ""
    themes: list[str] = Field(default_factory=list)
    status: str = "prompt_ready"
    target_duration_seconds: float
    shots: list[Shot] = Field(default_factory=list)
    assets: list[AssetRecord] = Field(default_factory=list)
    narration: list[NarrationLine] = Field(default_factory=list)
    audio_master: AudioMaster | None = None
    finishing: dict[str, Any] = Field(default_factory=dict)
    trace: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def unique_ids(self) -> EpisodePackage:
        shot_ids = [shot.shot_id for shot in self.shots]
        if len(shot_ids) != len(set(shot_ids)):
            raise ValueError("shot ids must be unique")
        asset_ids = [asset.asset_id for asset in self.assets]
        if len(asset_ids) != len(set(asset_ids)):
            raise ValueError("asset ids must be unique")
        assets = {asset.asset_id: asset for asset in self.assets}
        known_assets = set(assets)
        for shot in self.shots:
            if shot.shot_type == "finished_clip":
                clip = assets.get(shot.approved_clip_asset_id)
                if clip is None or clip.kind != "video" or clip.status != "approved":
                    raise ValueError(f"finished_clip {shot.shot_id!r} requires an approved video asset")
            missing_assets = set(shot.reference_asset_ids) - known_assets
            if missing_assets:
                raise ValueError(
                    f"shot {shot.shot_id!r} references unknown assets: {sorted(missing_assets)}"
                )
        line_ids = {line.line_id for line in self.narration}
        if len(line_ids) != len(self.narration):
            raise ValueError("narration line ids must be unique")
        for line in self.narration:
            if line.shot_id is not None and line.shot_id not in shot_ids:
                raise ValueError(f"narration line {line.line_id!r} references unknown shot {line.shot_id!r}")
        total = sum(shot.duration_seconds for shot in self.shots)
        if abs(total - self.target_duration_seconds) > 0.5:
            raise ValueError(
                f"package duration is {total:g}s but target is {self.target_duration_seconds:g}s"
            )
        return self

    def find_shot(self, shot_id: str) -> Shot:
        for shot in self.shots:
            if shot.shot_id == shot_id:
                return shot
        raise KeyError(shot_id)

    def find_asset(self, asset_id: str) -> AssetRecord:
        for asset in self.assets:
            if asset.asset_id == asset_id:
                return asset
        raise KeyError(asset_id)


class GenerationAttempt(BaseModel):
    attempt_id: str = Field(default_factory=lambda: f"attempt_{uuid4().hex}")
    production_id: str
    episode_id: str
    shot_id: str
    role: Literal["start_frame", "end_frame", "video", "physical_take", "final_render"]
    provider: str
    model: str | None = None
    prompt: str | None = None
    reference_asset_ids: list[str] = Field(default_factory=list)
    options: dict[str, Any] = Field(default_factory=dict)
    outcome: Literal["started", "succeeded", "failed", "rejected", "approved"] = "started"
    asset_ids: list[str] = Field(default_factory=list)
    error: str | None = None
    cost_usd: float | None = None
    latency_ms: float | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
