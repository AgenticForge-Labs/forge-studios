from __future__ import annotations

import inspect
import json
import re
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .contracts import AssetRecord, EpisodePackage, Shot

DEFAULT_CLIP_QA_MODEL = "google/gemini-2.5-flash"


@dataclass(frozen=True)
class ClipQAConfig:
    enabled: bool = False
    strict: bool = False
    model: str = DEFAULT_CLIP_QA_MODEL
    max_retries: int = 0


_SHOT_JSON_HEADER_RE = re.compile(
    r"(?:SHOT CONSTRAINTS \(JSON\)|SHOT SPECIFICATION \(JSON\))[ \t]*\r?\n"
)


def _extract_shot_json_block(prompt_text: str | None) -> dict[str, Any]:
    if not isinstance(prompt_text, str) or not prompt_text.strip():
        return {}
    decoder = json.JSONDecoder()
    for match in _SHOT_JSON_HEADER_RE.finditer(prompt_text):
        pos = match.end()
        while pos < len(prompt_text) and prompt_text[pos].isspace():
            pos += 1
        if pos < len(prompt_text) and prompt_text[pos] == "{":
            try:
                parsed, _ = decoder.raw_decode(prompt_text, pos)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                continue
    return {}


def _shot_has_dialogue(package: EpisodePackage, shot: Shot) -> bool:
    trace = package.trace if isinstance(package.trace, Mapping) else {}
    accounting = trace.get("dialogue_accounting")
    if isinstance(accounting, Mapping):
        shots_acc = accounting.get("shots")
        if isinstance(shots_acc, Mapping):
            shot_acc = shots_acc.get(shot.shot_id)
            if (
                isinstance(shot_acc, Mapping)
                and isinstance(shot_acc.get("dialogue"), list)
                and len(shot_acc["dialogue"]) > 0
            ):
                return True
    spec = _extract_shot_json_block(shot.video_prompt)
    if isinstance(spec.get("dialogue"), list) and len(spec["dialogue"]) > 0:
        return True
    audio = spec.get("audio")
    if isinstance(audio, Mapping):
        if isinstance(audio.get("voice_profiles"), list) and len(audio["voice_profiles"]) > 0:
            return True
        dialogue_policy = str(audio.get("dialogue") or "").strip().casefold()
        if dialogue_policy:
            if "no dialogue" in dialogue_policy or dialogue_policy == "none":
                return False
            if "verbatim" in dialogue_policy or "speech" in dialogue_policy:
                return True
    return False


def _local_reference_image_paths(package: EpisodePackage, shot: Shot) -> dict[str, Path]:
    refs: dict[str, Path] = {}
    for asset_id in shot.reference_asset_ids:
        try:
            asset = package.find_asset(asset_id)
        except KeyError:
            continue
        if not asset.uri or "://" in asset.uri:
            continue
        candidate = Path(asset.uri).expanduser()
        if candidate.is_file():
            refs[asset_id] = candidate
    return refs


def resolve_shot_video_asset(package: EpisodePackage, shot_id: str) -> AssetRecord | None:
    """Resolve the most authoritative local video AssetRecord for a shot."""
    shot = package.find_shot(shot_id)
    candidate_ids: list[str] = []
    if shot.approved_clip_asset_id:
        candidate_ids.append(shot.approved_clip_asset_id)
    if shot.final_clip_asset_id:
        candidate_ids.append(shot.final_clip_asset_id)
    candidate_ids.extend(reversed(shot.candidate_clip_asset_ids))

    seen: set[str] = set()
    for asset_id in candidate_ids:
        if not asset_id or asset_id in seen:
            continue
        seen.add(asset_id)
        try:
            asset = package.find_asset(asset_id)
        except KeyError:
            continue
        if not asset.uri or "://" in asset.uri:
            continue
        if Path(asset.uri).expanduser().is_file():
            return asset
    return None


def collect_reference_audio_clips(
    package: EpisodePackage,
    shot_id: str,
    max_refs: int = 2,
) -> dict[str, Path]:
    """Collect up to max_refs earlier dialogue shot video paths for voice consistency QA."""
    if max_refs <= 0:
        return {}
    earlier_clips: list[tuple[str, Path]] = []
    for shot in package.shots:
        if shot.shot_id == shot_id:
            break
        if not _shot_has_dialogue(package, shot):
            continue
        asset = resolve_shot_video_asset(package, shot.shot_id)
        if asset is None:
            continue
        earlier_clips.append((shot.shot_id, Path(asset.uri).expanduser()))
    return dict(earlier_clips[-max_refs:])


def _recorded_shot_acoustic_observation(
    package: EpisodePackage,
    shot_id: str,
) -> dict[str, Any] | None:
    qa_record: Mapping[str, Any] | None = None
    trace_clip_qa = package.trace.get("clip_qa") if isinstance(package.trace, Mapping) else None
    if isinstance(trace_clip_qa, Mapping):
        candidate = trace_clip_qa.get(shot_id)
        if isinstance(candidate, Mapping):
            qa_record = candidate
    if qa_record is None:
        asset = resolve_shot_video_asset(package, shot_id)
        if asset is not None and isinstance(asset.metadata, Mapping):
            candidate = asset.metadata.get("clip_qa")
            if isinstance(candidate, Mapping):
                qa_record = candidate
    if qa_record is None:
        return None
    blind = qa_record.get("blind_acoustic_observation")
    if isinstance(blind, Mapping) and isinstance(blind.get("turns"), list) and len(blind["turns"]) > 0:
        return {
            "blind_turns": list(blind["turns"]),
            "mapped_transcript": list(qa_record.get("transcript") or []),
        }
    return None


def collect_prior_acoustic_observations(
    package: EpisodePackage,
    shot_id: str,
    *,
    max_refs: int = 2,
) -> dict[str, Any]:
    """Collect up to max_refs prior shots' blind acoustic observations and mapped transcripts."""
    if max_refs <= 0:
        return {}
    collected: list[tuple[str, dict[str, Any]]] = []
    for prev_shot in package.shots:
        if prev_shot.shot_id == shot_id:
            break
        obs = _recorded_shot_acoustic_observation(package, prev_shot.shot_id)
        if obs is not None:
            collected.append((prev_shot.shot_id, obs))
    return dict(collected[-max_refs:])


class _SubprocessClipEvaluator:
    """Invoke forge-worlds multimodal clip evaluator via sibling forge-worlds/.venv."""

    def __init__(self, python_bin: Path, *, model: str = DEFAULT_CLIP_QA_MODEL) -> None:
        self._python_bin = python_bin
        self._model = model

    def close(self) -> None:
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def evaluate_clip(
        self,
        shot: Shot,
        video_path: str | Path,
        *,
        package: EpisodePackage | None = None,
        unit_id: str | None = None,
        reference_audio_paths: Mapping[str, str | Path] | None = None,
        reference_image_paths: Mapping[str, str | Path] | Sequence[str | Path] | None = None,
        prior_shot_acoustic_observations: Mapping[str, Any] | None = None,
        blind_audio_pass: bool = True,
        model: str | None = None,
    ) -> dict[str, Any]:
        shot_data = shot.model_dump(mode="json") if hasattr(shot, "model_dump") else dict(shot)
        # Strip Forge Studios extra fields that forge_worlds.episode.PackageShot forbids if any
        package_data = (
            package.model_dump(mode="json")
            if package is not None and hasattr(package, "model_dump")
            else None
        )
        ref_img_payload: dict[str, str] | None = None
        if reference_image_paths is not None:
            if isinstance(reference_image_paths, Mapping):
                ref_img_payload = {str(k): str(v) for k, v in reference_image_paths.items()}
            else:
                ref_img_payload = {
                    f"reference_{idx}": str(v)
                    for idx, v in enumerate(reference_image_paths, 1)
                }
        payload = {
            "shot": shot_data,
            "package": package_data,
            "video_path": str(video_path),
            "unit_id": unit_id,
            "model": model or self._model,
            "reference_audio_paths": (
                {str(k): str(v) for k, v in reference_audio_paths.items()}
                if reference_audio_paths
                else None
            ),
            "reference_image_paths": ref_img_payload,
            "prior_shot_acoustic_observations": (
                {str(k): v for k, v in prior_shot_acoustic_observations.items()}
                if prior_shot_acoustic_observations
                else None
            ),
            "blind_audio_pass": bool(blind_audio_pass),
        }
        script = (
            "import json, sys\n"
            "from forge_worlds.episode import EpisodePackage, PackageShot\n"
            "from forge_worlds.story.rendered_evaluation import create_rendered_clip_evaluator\n"
            "data = json.load(sys.stdin)\n"
            "shot_keys = set(PackageShot.model_fields)\n"
            "shot_dict = {k: v for k, v in data['shot'].items() if k in shot_keys}\n"
            "shot = PackageShot.model_validate(shot_dict)\n"
            "pkg = None\n"
            "raw_pkg = data.get('package')\n"
            "if isinstance(raw_pkg, dict):\n"
            "    pkg_keys = set(EpisodePackage.model_fields)\n"
            "    clean_pkg = {k: v for k, v in raw_pkg.items() if k in pkg_keys}\n"
            "    clean_pkg['shots'] = [{k: v for k, v in s.items() if k in shot_keys} for s in raw_pkg.get('shots', [])]\n"
            "    pkg = EpisodePackage.model_validate(clean_pkg)\n"
            "with create_rendered_clip_evaluator(model=data['model']) as ev:\n"
            "    rec = ev.evaluate_clip(\n"
            "        shot,\n"
            "        data['video_path'],\n"
            "        package=pkg,\n"
            "        unit_id=data.get('unit_id'),\n"
            "        reference_audio_paths=data.get('reference_audio_paths'),\n"
            "        reference_image_paths=data.get('reference_image_paths'),\n"
            "        prior_shot_acoustic_observations=data.get('prior_shot_acoustic_observations'),\n"
            "        blind_audio_pass=data.get('blind_audio_pass', True),\n"
            "        model=data['model'],\n"
            "    )\n"
            "print(rec.model_dump_json())\n"
        )
        proc = subprocess.run(
            [str(self._python_bin), "-c", script],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            raise RuntimeError(f"forge-worlds clip QA subprocess failed: {detail}")
        return json.loads(proc.stdout)


class _InProcessClipEvaluatorAdapter:
    """Adapt Forge Studios Shot/EpisodePackage models cleanly to forge_worlds RenderedMediaEvaluator."""

    def __init__(self, inner: Any, package_shot_cls: Any, episode_pkg_cls: Any) -> None:
        self._inner = inner
        self._package_shot_cls = package_shot_cls
        self._episode_pkg_cls = episode_pkg_cls

    def close(self) -> None:
        self._inner.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _to_fw_shot(self, shot: Any) -> Any:
        if isinstance(shot, self._package_shot_cls):
            return shot
        raw = shot.model_dump(mode="json") if hasattr(shot, "model_dump") else dict(shot)
        allowed = set(self._package_shot_cls.model_fields)
        return self._package_shot_cls.model_validate({k: v for k, v in raw.items() if k in allowed})

    def _to_fw_package(self, package: Any) -> Any:
        if package is None or isinstance(package, self._episode_pkg_cls):
            return package
        raw = package.model_dump(mode="json") if hasattr(package, "model_dump") else dict(package)
        allowed_pkg = set(self._episode_pkg_cls.model_fields)
        allowed_shot = set(self._package_shot_cls.model_fields)
        clean = {k: v for k, v in raw.items() if k in allowed_pkg}
        clean["shots"] = [
            {k: v for k, v in s.items() if k in allowed_shot}
            for s in raw.get("shots", [])
        ]
        return self._episode_pkg_cls.model_validate(clean)

    def evaluate_clip(
        self,
        shot: Any,
        video_path: str | Path,
        *,
        package: Any = None,
        unit_id: str | None = None,
        reference_audio_paths: Mapping[str, str | Path] | None = None,
        reference_image_paths: Mapping[str, str | Path] | Sequence[str | Path] | None = None,
        prior_shot_acoustic_observations: Mapping[str, Any] | None = None,
        blind_audio_pass: bool = True,
        model: str | None = None,
    ) -> Any:
        return self._inner.evaluate_clip(
            self._to_fw_shot(shot),
            video_path,
            package=self._to_fw_package(package),
            unit_id=unit_id,
            reference_audio_paths=reference_audio_paths,
            reference_image_paths=reference_image_paths,
            prior_shot_acoustic_observations=prior_shot_acoustic_observations,
            blind_audio_pass=blind_audio_pass,
            model=model,
        )


def create_clip_qa_evaluator(*, model: str = DEFAULT_CLIP_QA_MODEL):
    """Resolve forge-worlds clip QA evaluator in-process or via sibling checkout."""
    resolved_model = (model or DEFAULT_CLIP_QA_MODEL).strip()
    try:
        from forge_worlds.episode import EpisodePackage as FwEpisodePackage
        from forge_worlds.episode import PackageShot
        from forge_worlds.story.rendered_evaluation import (
            create_rendered_clip_evaluator,
        )

        inner = create_rendered_clip_evaluator(model=resolved_model)
        return _InProcessClipEvaluatorAdapter(inner, PackageShot, FwEpisodePackage)
    except ModuleNotFoundError:
        sibling_root = Path(__file__).resolve().parents[3] / "forge-worlds"
        sibling_src = sibling_root / "src"
        if sibling_src.is_dir() and str(sibling_src) not in sys.path:
            sys.path.insert(0, str(sibling_src))
            try:
                from forge_worlds.episode import EpisodePackage as FwEpisodePackage
                from forge_worlds.episode import PackageShot
                from forge_worlds.story.rendered_evaluation import (
                    create_rendered_clip_evaluator,
                )

                inner = create_rendered_clip_evaluator(model=resolved_model)
                return _InProcessClipEvaluatorAdapter(inner, PackageShot, FwEpisodePackage)
            except ModuleNotFoundError:
                pass
        sibling_python = sibling_root / ".venv" / "bin" / "python"
        if sibling_python.is_file():
            return _SubprocessClipEvaluator(sibling_python, model=resolved_model)
        raise RuntimeError(
            "Clip QA requires forge-worlds (with Pillow and ffmpeg) installed in the active "
            "environment or available via a sibling forge-worlds/.venv checkout."
        )


def _normalize_clip_qa_result(
    record: Any,
    *,
    video_path: str | Path,
    model: str = DEFAULT_CLIP_QA_MODEL,
) -> dict[str, Any]:
    if hasattr(record, "model_dump"):
        data = record.model_dump(mode="json")
    elif isinstance(record, Mapping):
        data = dict(record)
    else:
        data = {
            "passed": getattr(record, "passed", None),
            "flagged_criteria": getattr(record, "flagged_criteria", None),
            "summary": getattr(record, "summary", {}),
            "blind_acoustic_observation": getattr(record, "blind_acoustic_observation", None),
            "transcript": getattr(record, "transcript", []),
            "criteria": getattr(record, "criteria", {}),
            "sampled_timestamps_seconds": getattr(record, "sampled_timestamps_seconds", []),
            "has_audio": getattr(record, "has_audio", False),
            "duration_seconds": getattr(record, "duration_seconds", 0.0),
            "evaluator_model": getattr(record, "evaluator_model", model),
            "evaluated_at": getattr(record, "evaluated_at", None),
            "video_path": getattr(record, "video_path", str(video_path)),
        }

    criteria_raw = data.get("criteria") if isinstance(data.get("criteria"), Mapping) else {}
    criteria: dict[str, dict[str, Any]] = {}
    for name, value in criteria_raw.items():
        if hasattr(value, "model_dump"):
            criteria[str(name)] = value.model_dump(mode="json")
        elif isinstance(value, Mapping):
            criteria[str(name)] = dict(value)

    summary_raw = data.get("summary") if isinstance(data.get("summary"), Mapping) else {}
    flagged_criteria = list(
        data.get("flagged_criteria")
        if data.get("flagged_criteria") is not None
        else summary_raw.get("flagged_criteria")
        if summary_raw.get("flagged_criteria") is not None
        else [k for k, v in criteria.items() if not v.get("passed", True)]
    )
    if data.get("passed") is not None:
        passed = bool(data["passed"])
    elif "passed" in summary_raw:
        passed = bool(summary_raw["passed"])
    else:
        passed = len(flagged_criteria) == 0

    flagged = not passed
    summary = dict(summary_raw)
    summary.setdefault("passed_count", max(0, len(criteria) - len(flagged_criteria)))
    summary.setdefault("failed_count", len(flagged_criteria))
    summary.setdefault("flagged_criteria", flagged_criteria)

    transcript_raw = data.get("transcript") if isinstance(data.get("transcript"), list) else []
    transcript = [
        item.model_dump(mode="json") if hasattr(item, "model_dump") else dict(item)
        for item in transcript_raw
        if hasattr(item, "model_dump") or isinstance(item, Mapping)
    ]

    blind_raw = data.get("blind_acoustic_observation")
    if hasattr(blind_raw, "model_dump"):
        blind_acoustic_observation: dict[str, Any] | None = blind_raw.model_dump(mode="json")
    elif isinstance(blind_raw, Mapping):
        blind_dict = dict(blind_raw)
        if isinstance(blind_dict.get("turns"), list):
            blind_dict["turns"] = [
                t.model_dump(mode="json") if hasattr(t, "model_dump") else dict(t)
                for t in blind_dict["turns"]
                if hasattr(t, "model_dump") or isinstance(t, Mapping)
            ]
        blind_acoustic_observation = blind_dict
    else:
        blind_acoustic_observation = None

    return {
        "passed": passed,
        "flagged": flagged,
        "flagged_criteria": flagged_criteria,
        "summary": summary,
        "blind_acoustic_observation": blind_acoustic_observation,
        "transcript": transcript,
        "criteria": criteria,
        "sampled_timestamps_seconds": list(data.get("sampled_timestamps_seconds") or []),
        "has_audio": bool(data.get("has_audio", False)),
        "duration_seconds": float(data.get("duration_seconds") or 0.0),
        "evaluator_model": str(data.get("evaluator_model") or model),
        "evaluated_at": str(data.get("evaluated_at") or datetime.now(UTC).isoformat()),
        "video_path": str(data.get("video_path") or video_path),
    }


def evaluate_generated_clip(
    package: EpisodePackage,
    shot: Shot,
    video_path: str | Path,
    *,
    model: str = DEFAULT_CLIP_QA_MODEL,
    reference_audio_paths: Mapping[str, str | Path] | None = None,
    reference_image_paths: Mapping[str, str | Path] | Sequence[str | Path] | None = None,
    prior_shot_acoustic_observations: Mapping[str, Any] | None = None,
    blind_audio_pass: bool = True,
    evaluator: Any = None,
) -> dict[str, Any]:
    """Run optional multimodal clip QA on a generated video clip and return normalized JSON dict."""
    resolved_model = (model or DEFAULT_CLIP_QA_MODEL).strip()
    refs_audio = (
        reference_audio_paths
        if reference_audio_paths is not None
        else collect_reference_audio_clips(package, shot.shot_id)
    )
    refs_images = (
        reference_image_paths
        if reference_image_paths is not None
        else _local_reference_image_paths(package, shot)
    )
    prior_obs = (
        prior_shot_acoustic_observations
        if prior_shot_acoustic_observations is not None
        else collect_prior_acoustic_observations(package, shot.shot_id)
    )

    owns_evaluator = evaluator is None
    active_evaluator = evaluator if evaluator is not None else create_clip_qa_evaluator(model=resolved_model)
    eval_kwargs: dict[str, Any] = {
        "package": package,
        "reference_audio_paths": refs_audio or None,
        "reference_image_paths": refs_images or None,
        "model": resolved_model,
    }
    try:
        sig = inspect.signature(active_evaluator.evaluate_clip)
        accepts_var_kw = any(
            param.kind == inspect.Parameter.VAR_KEYWORD
            for param in sig.parameters.values()
        )
        if accepts_var_kw or "prior_shot_acoustic_observations" in sig.parameters:
            eval_kwargs["prior_shot_acoustic_observations"] = dict(prior_obs) if prior_obs else None
        if accepts_var_kw or "blind_audio_pass" in sig.parameters:
            eval_kwargs["blind_audio_pass"] = blind_audio_pass
    except (TypeError, ValueError):
        pass

    try:
        record = active_evaluator.evaluate_clip(
            shot,
            video_path,
            **eval_kwargs,
        )
    finally:
        if owns_evaluator and hasattr(active_evaluator, "close"):
            active_evaluator.close()

    return _normalize_clip_qa_result(record, video_path=video_path, model=resolved_model)


def record_clip_qa_result(
    package: EpisodePackage,
    shot_id: str,
    asset_id: str,
    qa_result: Mapping[str, Any],
) -> None:
    """Persist clip QA flags inline on both AssetRecord.metadata and EpisodePackage.trace without deleting media."""
    payload = dict(qa_result)
    flagged = bool(payload.get("flagged", not payload.get("passed", True)))
    payload["flagged"] = flagged

    asset = package.find_asset(asset_id)
    asset.metadata["clip_qa"] = dict(payload)
    asset.metadata["clip_qa_flagged"] = flagged

    clip_trace = package.trace.setdefault("clip_qa", {})
    if not isinstance(clip_trace, dict):
        clip_trace = {}
        package.trace["clip_qa"] = clip_trace
    clip_trace[shot_id] = {**payload, "asset_id": asset_id}


def qa_package_clips(
    package: EpisodePackage,
    *,
    shot_ids: Sequence[str] | None = None,
    model: str = DEFAULT_CLIP_QA_MODEL,
    evaluator: Any = None,
    record_in_package: bool = True,
    blind_audio_pass: bool = True,
) -> dict[str, Any]:
    """Evaluate all (or selected) shots in an EpisodePackage that have a local video clip asset."""
    resolved_model = (model or DEFAULT_CLIP_QA_MODEL).strip()
    selected = set(shot_ids) if shot_ids else None

    owns_evaluator = evaluator is None
    active_evaluator = evaluator if evaluator is not None else create_clip_qa_evaluator(model=resolved_model)
    results_by_shot: dict[str, dict[str, Any]] = {}
    criteria_failure_counts: dict[str, int] = {}
    prior_obs_list: list[tuple[str, dict[str, Any]]] = []

    try:
        for shot in package.shots:
            if selected is not None and shot.shot_id not in selected:
                existing_obs = _recorded_shot_acoustic_observation(package, shot.shot_id)
                if existing_obs is not None:
                    prior_obs_list.append((shot.shot_id, existing_obs))
                continue
            asset = resolve_shot_video_asset(package, shot.shot_id)
            if asset is None:
                continue
            qa_result = evaluate_generated_clip(
                package,
                shot,
                asset.uri,
                model=resolved_model,
                prior_shot_acoustic_observations=dict(prior_obs_list[-2:]) or None,
                blind_audio_pass=blind_audio_pass,
                evaluator=active_evaluator,
            )
            if record_in_package:
                record_clip_qa_result(package, shot.shot_id, asset.asset_id, qa_result)
            blind = qa_result.get("blind_acoustic_observation")
            if isinstance(blind, Mapping) and isinstance(blind.get("turns"), list) and len(blind["turns"]) > 0:
                prior_obs_list.append((
                    shot.shot_id,
                    {
                        "blind_turns": list(blind["turns"]),
                        "mapped_transcript": list(qa_result.get("transcript") or []),
                    },
                ))
            results_by_shot[shot.shot_id] = {**qa_result, "asset_id": asset.asset_id}
            for criterion in qa_result.get("flagged_criteria") or []:
                criteria_failure_counts[criterion] = criteria_failure_counts.get(criterion, 0) + 1
    finally:
        if owns_evaluator and hasattr(active_evaluator, "close"):
            active_evaluator.close()

    passed_clips = sum(1 for item in results_by_shot.values() if item.get("passed"))
    flagged_shots = [sid for sid, item in results_by_shot.items() if item.get("flagged")]
    return {
        "episode_id": package.episode_id,
        "evaluator_model": resolved_model,
        "evaluated_at": datetime.now(UTC).isoformat(),
        "results": results_by_shot,
        "summary": {
            "total_clips": len(results_by_shot),
            "passed_clips": passed_clips,
            "flagged_clips": len(results_by_shot) - passed_clips,
            "flagged_shots": flagged_shots,
            "criteria_failure_counts": criteria_failure_counts,
        },
    }
