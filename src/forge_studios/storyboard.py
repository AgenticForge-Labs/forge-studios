from __future__ import annotations

import html
import inspect
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from .contracts import EpisodePackage
from .frame_plan import predecessor_for
from .providers.base import MediaRequest

_STATE_SECTION_STOP_RE = re.compile(
    r"^(?:EDIT|END EDIT|IMAGE PROMPT|VIDEO PROMPT|PERFORMANCE|SHOT SPECIFICATION(?:\s*\(JSON\))?|REFERENCE AND GENERATION INSTRUCTIONS)\b"
)
_CURRENT_STATE_HEADER_RE = re.compile(r"^CURRENT STATE(?::[ \t]*(.*))?[ \t]*$")
_ENTITY_LOCATION_STATE_RE = re.compile(r"\.\s*location\s*=", flags=re.IGNORECASE)
_STRONG_SITE_MUTATION_RE = re.compile(
    r"\b(lighting|ambient|ambience|atmosphere|illuminat\w*|extinguish\w*|"
    r"scorch\w*|char\w*|soot|smoke|smolder\w*|debris|rubble|shatter\w*|"
    r"damage\w*|flood\w*|weather|storm|rain|fog|mist|crater|collapse\w*)\b",
    flags=re.IGNORECASE,
)
_SITE_FEATURE_RE = re.compile(
    r"\b(site|place|environment|room|chamber|hall|cavern|ruin|ruins|"
    r"altar|floor|ground|wall|walls|ceiling|pillar|pillars|column|surface|"
    r"terrain|sky|clearing|courtyard|pedestal|basin|fountain|bridge|door|"
    r"gate|window|torch\w*|lamp\w*|lantern\w*)\b",
    flags=re.IGNORECASE,
)
_SITE_STATE_CHANGE_RE = re.compile(
    r"\b(dim|dimmed|dimming|dark|darken\w*|light|lit|unlit|shadow\w*|"
    r"glow\w*|burn\w*|ash|flame\w*|crack\w*|broken|stain\w*|wet|frost|"
    r"ice|snow)\b",
    flags=re.IGNORECASE,
)


def _extract_current_state_lines(prompt_text: str | None) -> list[str]:
    """Extract mutable state constraints from a compiled CURRENT STATE block."""
    if not isinstance(prompt_text, str) or not prompt_text.strip():
        return []
    lines = prompt_text.splitlines()
    blocks: list[str] = []
    i = 0
    while i < len(lines):
        match = _CURRENT_STATE_HEADER_RE.match(lines[i].strip())
        if match:
            inline = (match.group(1) or "").strip()
            if inline:
                blocks.append(inline)
            collected: list[str] = []
            i += 1
            while i < len(lines):
                stripped = lines[i].strip()
                if _STATE_SECTION_STOP_RE.match(stripped) or _CURRENT_STATE_HEADER_RE.match(stripped):
                    break
                collected.append(lines[i])
                i += 1
            body = "\n".join(collected).strip()
            if body:
                for paragraph in re.split(r"\n\s*\n", body):
                    cleaned = paragraph.strip()
                    if cleaned:
                        blocks.append(cleaned)
            continue
        i += 1
    return list(dict.fromkeys(blocks))


def _has_persistent_site_state_mutation(shot, package: EpisodePackage | None = None) -> bool:
    """Return True when a shot carries active persistent site-state or lighting mutations."""
    visual_constraints = getattr(shot, "visual_constraints", None)
    if isinstance(visual_constraints, dict):
        for key in ("site_state", "persistent_site_state", "site_state_continuity", "mutable_site_state"):
            val = visual_constraints.get(key)
            if val:
                return True
    if package is not None and isinstance(package.trace, dict):
        site_meta = package.trace.get("site_state_continuity")
        if isinstance(site_meta, dict) and site_meta.get(shot.shot_id):
            return True
        if isinstance(site_meta, list) and shot.shot_id in site_meta:
            return True

    for entry in _extract_current_state_lines(getattr(shot, "start_frame_prompt", None)):
        if "OFF-CAMERA REFERENCE CORRECTION ONLY" in entry.upper():
            continue
        if _ENTITY_LOCATION_STATE_RE.search(entry):
            continue
        normalized = re.sub(r"_+", " ", entry)
        if _STRONG_SITE_MUTATION_RE.search(normalized):
            return True
        if _SITE_FEATURE_RE.search(normalized) and _SITE_STATE_CHANGE_RE.search(normalized):
            return True
    return False


def _shot_site_view_key(package: EpisodePackage, shot) -> str | None:
    """Identify the camera/view angle for a shot at its site so continuity refs stay view-compatible."""
    if isinstance(package.trace, dict):
        spatial_map = package.trace.get("spatial_context_by_shot")
        if isinstance(spatial_map, dict):
            spatial = spatial_map.get(shot.shot_id)
            if isinstance(spatial, dict):
                view_id = spatial.get("resolved_site_view_id")
                if isinstance(view_id, str) and view_id.strip():
                    return view_id.strip()
    area_id = getattr(shot, "site_area_id", None)
    if isinstance(area_id, str) and area_id.strip():
        return area_id.strip()
    for asset_id in getattr(shot, "reference_asset_ids", None) or ():
        try:
            asset = package.find_asset(asset_id)
        except KeyError:
            continue
        if asset.entity_id == shot.site_id:
            return asset.asset_id
    return None


def _shot_site_state_signature(
    package: EpisodePackage,
    shot_id: str,
    site_id: str,
    boundary: str,
) -> str | None:
    """Return a stable JSON signature of site persistent state at a shot boundary, when traced."""
    if not isinstance(package.trace, dict):
        return None
    state_by_shot = package.trace.get("persistent_state_by_shot")
    if not isinstance(state_by_shot, dict):
        return None
    shot_state = state_by_shot.get(shot_id)
    if not isinstance(shot_state, dict):
        return None
    boundary_state = shot_state.get(boundary)
    site_state = boundary_state.get(site_id) if isinstance(boundary_state, dict) else None
    return json.dumps(site_state or {}, sort_keys=True, ensure_ascii=False)


def _provider_image_limits(animator) -> tuple[int | None, int | None]:
    provider = getattr(animator, "provider", None)
    if provider is None:
        return None, None
    model = getattr(provider, "image_edit_model", None)
    if not model:
        return None, None
    try:
        from .providers.fal import image_model_profile

        profile = image_model_profile(model)
        return profile.max_references, profile.max_prompt_chars
    except Exception:
        return None, None


def _is_usable_asset_uri(package: EpisodePackage, asset_id: str) -> bool:
    try:
        asset = package.find_asset(asset_id)
    except KeyError:
        return False
    uri = asset.uri or ""
    if not uri or uri.startswith("asset://"):
        return False
    if uri.startswith(("http://", "https://", "data:")):
        return True
    return Path(uri).expanduser().is_file()


def _select_site_state_continuity_ref(
    package: EpisodePackage,
    shot,
    *,
    site_view_frames: dict[tuple[str, str], tuple[str, str, str | None]],
    site_frames: dict[str, tuple[str, str, str | None]],
    animator,
) -> dict[str, str] | None:
    if not _has_persistent_site_state_mutation(shot, package):
        return None
    view_key = _shot_site_view_key(package, shot)
    if view_key is not None:
        prior = site_view_frames.get((shot.site_id, view_key))
    else:
        prior = site_frames.get(shot.site_id)
    if prior is None:
        return None
    source_shot_id, source_asset_id, prior_after_sig = prior
    if source_shot_id == shot.shot_id:
        return None
    current_before_sig = _shot_site_state_signature(package, shot.shot_id, shot.site_id, "before")
    if (
        current_before_sig is not None
        and prior_after_sig is not None
        and prior_after_sig != current_before_sig
    ):
        return None
    if source_asset_id in shot.reference_asset_ids:
        return None
    if not _is_usable_asset_uri(package, source_asset_id):
        return None
    max_references, _ = _provider_image_limits(animator)
    if max_references is not None and len(shot.reference_asset_ids) + 1 > max_references:
        return None
    return {
        "asset_id": source_asset_id,
        "source_shot_id": source_shot_id,
        "production_role": "site_state_continuity",
        "use": (
            "auxiliary site-state and lighting continuity reference from an earlier shot at "
            "the same site; preserve established persistent site-state changes and ambient "
            "lighting without overriding canonical character designs or canonical site geometry"
        ),
    }


def _append_site_continuity_note(
    prompt: str,
    *,
    ref_index: int,
    source_shot_id: str,
    max_prompt_chars: int | None = None,
) -> str:
    note = (
        f"SITE-STATE & LIGHTING CONTINUITY REFERENCE: @image{ref_index} "
        f"(auxiliary reference from earlier shot {source_shot_id} at this site) "
        "shows prior site-state and lighting continuity only. Preserve established "
        "persistent site-state changes and ambient lighting consistent with CURRENT STATE, "
        "without overriding canonical character designs or canonical site geometry."
    )
    combined = f"{prompt.rstrip()}\n\n{note}"
    if max_prompt_chars is not None and len(combined) > max_prompt_chars:
        short_note = (
            f"SITE-STATE CONTINUITY: @image{ref_index} (shot {source_shot_id}) is lighting/site-state "
            "continuity only; never override canonical character or site geometry."
        )
        combined_short = f"{prompt.rstrip()}\n\n{short_note}"
        if len(combined_short) <= max_prompt_chars:
            return combined_short
        return prompt
    return combined


class _SubprocessRenderedEvaluator:
    """Invoke forge-worlds RenderedMediaEvaluator in sibling forge-worlds venv when not in-process."""

    def __init__(self, python_bin: Path, *, vision_model: str | None = None) -> None:
        self._python_bin = python_bin
        self._vision_model = vision_model

    def close(self) -> None:
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def evaluate_frame(
        self,
        *,
        image_path: str | Path,
        shot,
        frame_role: str = "start_frame",
        reference_image_paths: dict[str, str | Path] | None = None,
    ) -> dict[str, Any]:
        payload = {
            "image_path": str(image_path),
            "shot": shot.model_dump(mode="json") if hasattr(shot, "model_dump") else dict(shot),
            "frame_role": frame_role,
            "vision_model": self._vision_model,
            "reference_image_paths": (
                {str(k): str(v) for k, v in reference_image_paths.items()}
                if reference_image_paths
                else None
            ),
        }
        script = (
            "import json, sys; "
            "from forge_worlds.episode import PackageShot; "
            "from forge_worlds.runtime.agent import RuntimeConfig; "
            "from forge_worlds.story.rendered_evaluation import RenderedMediaEvaluator; "
            "data = json.load(sys.stdin); "
            "cfg = RuntimeConfig.from_env(); "
            "shot = PackageShot.model_validate(data['shot']); "
            "ev = RenderedMediaEvaluator(config=cfg, model=data.get('vision_model')); "
            "rec = ev.evaluate_frame("
            "image_path=data['image_path'], shot=shot, frame_role=data['frame_role'], "
            "reference_image_paths=data.get('reference_image_paths')); "
            "ev.close(); "
            "print(rec.model_dump_json())"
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
            raise RuntimeError(f"forge-worlds rendered evaluation subprocess failed: {detail}")
        return json.loads(proc.stdout)


def create_rendered_evaluator(*, vision_model: str | None = None):
    """Resolve forge-worlds RenderedMediaEvaluator in-process or via sibling checkout."""
    try:
        from forge_worlds.runtime.agent import RuntimeConfig
        from forge_worlds.story.rendered_evaluation import RenderedMediaEvaluator

        return RenderedMediaEvaluator(config=RuntimeConfig.from_env(), model=vision_model)
    except ModuleNotFoundError:
        sibling_root = Path(__file__).resolve().parents[3] / "forge-worlds"
        sibling_src = sibling_root / "src"
        if sibling_src.is_dir() and str(sibling_src) not in sys.path:
            sys.path.insert(0, str(sibling_src))
            try:
                from forge_worlds.runtime.agent import RuntimeConfig
                from forge_worlds.story.rendered_evaluation import RenderedMediaEvaluator

                return RenderedMediaEvaluator(config=RuntimeConfig.from_env(), model=vision_model)
            except ModuleNotFoundError:
                pass
        sibling_python = sibling_root / ".venv" / "bin" / "python"
        if sibling_python.is_file():
            return _SubprocessRenderedEvaluator(sibling_python, vision_model=vision_model)
        raise RuntimeError(
            "Storyboard --verify requires forge-worlds (with Pillow) installed in the active "
            "environment or available via a sibling forge-worlds/.venv checkout."
        )


def _local_reference_paths(package: EpisodePackage, shot) -> dict[str, Path]:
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


def _normalize_eval_result(record: Any) -> dict[str, Any]:
    if hasattr(record, "model_dump"):
        data = record.model_dump(mode="json")
    elif isinstance(record, dict):
        data = dict(record)
    else:
        data = {
            "summary": getattr(record, "summary", {}),
            "criteria": getattr(record, "criteria", {}),
            "evaluator_model": getattr(record, "evaluator_model", None),
            "evaluation_id": getattr(record, "evaluation_id", None),
        }
    summary = data.get("summary") if isinstance(data.get("summary"), dict) else {}
    criteria_raw = data.get("criteria") if isinstance(data.get("criteria"), dict) else {}
    criteria: dict[str, dict[str, Any]] = {}
    for name, value in criteria_raw.items():
        if hasattr(value, "model_dump"):
            criteria[str(name)] = value.model_dump(mode="json")
        elif isinstance(value, dict):
            criteria[str(name)] = dict(value)
    failed = list(summary.get("failed_criteria") or [k for k, v in criteria.items() if not v.get("passed", True)])
    passed = bool(summary.get("passed")) if "passed" in summary else len(failed) == 0
    return {
        "evaluation_id": data.get("evaluation_id"),
        "evaluator_model": data.get("evaluator_model"),
        "passed": passed,
        "score": summary.get("score"),
        "failed_criteria": failed,
        "criteria": criteria,
    }


def _build_verification_correction_lines(eval_result: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    criteria = eval_result.get("criteria") or {}
    for name in eval_result.get("failed_criteria") or []:
        judgment = criteria.get(name) if isinstance(criteria, dict) else None
        detail_parts: list[str] = []
        if isinstance(judgment, dict):
            evidence = judgment.get("evidence")
            if isinstance(evidence, list) and evidence:
                detail_parts.append("; ".join(str(item).strip() for item in evidence[:2] if str(item).strip()))
            rationale = str(judgment.get("rationale") or "").strip()
            observed = str(judgment.get("observed") or "").strip()
            if rationale:
                detail_parts.append(rationale)
            elif observed:
                detail_parts.append(observed)
        detail = " — ".join(part for part in detail_parts if part)
        if len(detail) > 180:
            detail = detail[:177].rstrip() + "..."
        lines.append(f"- {name}: {detail}" if detail else f"- {name}: failed verification")
    return lines


def _combine_prompt_with_correction(
    base_prompt: str,
    correction_lines: list[str],
    *,
    max_prompt_chars: int | None = None,
) -> str:
    if not correction_lines:
        return base_prompt
    header = (
        "TARGETED VERIFICATION CORRECTIONS (fix these exact defects while preserving "
        "all authored constraints and canonical identity/geometry):"
    )
    suffix = header + "\n" + "\n".join(correction_lines)
    if len(suffix) > 700:
        suffix = suffix[:697].rstrip() + "..."
    combined = f"{base_prompt.rstrip()}\n\n{suffix}"
    if max_prompt_chars is not None and len(combined) > max_prompt_chars:
        budget = max_prompt_chars - len(base_prompt.rstrip()) - 2
        if budget <= len(header) + 10:
            return base_prompt
        trimmed = suffix[: max(0, budget - 3)].rstrip() + "..."
        return f"{base_prompt.rstrip()}\n\n{trimmed}"
    return combined


def _invoke_animator_generate(
    animator,
    package: EpisodePackage,
    shot,
    *,
    role: str,
    prompt_override: str | None = None,
    extra_references: list[dict[str, str]] | None = None,
):
    """Call animator.generate without mutating authored Shot prompts on disk."""
    generate_fn = animator.generate
    try:
        params = inspect.signature(generate_fn).parameters
    except (TypeError, ValueError):
        params = {}
    supports_override = "prompt_override" in params
    supports_extra_refs = "extra_references" in params

    if prompt_override is None and not extra_references:
        return generate_fn(package, shot.shot_id, role=role)

    if supports_override and (supports_extra_refs or not extra_references):
        kwargs: dict[str, Any] = {"role": role}
        if prompt_override is not None:
            kwargs["prompt_override"] = prompt_override
        if extra_references and supports_extra_refs:
            kwargs["extra_references"] = extra_references
        return generate_fn(package, shot.shot_id, **kwargs)

    # Compatibility fallback for minimal test doubles without prompt_override kwargs.
    prompt_attr = "start_frame_prompt" if role == "start_frame" else "end_frame_prompt"
    original_prompt = getattr(shot, prompt_attr)
    try:
        if prompt_override is not None:
            setattr(shot, prompt_attr, prompt_override)
        return generate_fn(package, shot.shot_id, role=role)
    finally:
        setattr(shot, prompt_attr, original_prompt)


def _latest_boundary_id(shot, role: str) -> str | None:
    if role == 'start_frame':
        return shot.approved_start_frame_asset_id or (shot.start_frame_asset_ids[-1] if shot.start_frame_asset_ids else None)
    if role == 'end_frame':
        return shot.approved_end_frame_asset_id or (shot.end_frame_asset_ids[-1] if shot.end_frame_asset_ids else None)
    raise ValueError(role)


def _localize_existing(package: EpisodePackage, animator, shot, role: str) -> None:
    localize = getattr(getattr(animator, 'provider', None), 'localize', None)
    if not localize:
        return
    ids = shot.start_frame_asset_ids if role == 'start_frame' else shot.end_frame_asset_ids
    for asset_index, asset_id in enumerate(ids):
        asset = package.find_asset(asset_id)
        if asset.uri.startswith(('http://', 'https://')):
            asset.uri, remote_uri = localize(
                asset.uri,
                MediaRequest(kind='image', shot_id=shot.shot_id, role=role, prompt=''),
                asset_index,
            )
            if remote_uri:
                asset.metadata.setdefault('remote_uri', remote_uri)


def _candidate_pair_context(package: EpisodePackage, shot, start_id: str):
    """Temporarily make a candidate start usable while creating an optional end."""
    class _Context:
        def __enter__(self_inner):
            self_inner.original_start = shot.approved_start_frame_asset_id
            self_inner.original_plan_start = shot.frame_plan.start_asset_id
            self_inner.previous = None
            self_inner.original_previous_end = None
            shot.approved_start_frame_asset_id = start_id
            shot.frame_plan.start_asset_id = start_id
            if shot.frame_plan.chain_from_shot_id:
                self_inner.previous = predecessor_for(package, shot)
                self_inner.original_previous_end = self_inner.previous.approved_end_frame_asset_id
                self_inner.previous.approved_end_frame_asset_id = start_id
            return self_inner

        def __exit__(self_inner, exc_type, exc, tb):
            shot.approved_start_frame_asset_id = self_inner.original_start
            shot.frame_plan.start_asset_id = self_inner.original_plan_start
            if self_inner.previous is not None:
                self_inner.previous.approved_end_frame_asset_id = self_inner.original_previous_end
            return False

    return _Context()


def _matches_requested_model(
    package: EpisodePackage, shot, asset_id: str | None, *,
    model: str, role: str, references: list[str],
) -> bool:
    """Reuse only a local candidate for the same model, prompt and ordered inputs.

    This is an interruption/resume check, not an approval or semantic image
    judgment. Never treat a missing local file as successful prior generation.
    """
    if not asset_id:
        return False
    try:
        asset = package.find_asset(asset_id)
    except KeyError:
        return False
    if asset.status != 'candidate' or asset.model != model or asset.kind != role:
        return False
    if not Path(asset.uri).is_file():
        return False
    generation = asset.metadata.get('generation')
    if not isinstance(generation, dict):
        return False
    authored = shot.start_frame_prompt if role == 'start_frame' else shot.end_frame_prompt
    return (
        generation.get('prompt') == authored
        and generation.get('reference_asset_ids') == references
        and generation.get('role') == role
    )


def generate_boundary_candidates(
    package: EpisodePackage,
    animator,
    *,
    skip_existing: bool = True,
    refresh_model: str | None = None,
    on_frame_complete=None,
    progress: Callable[[str], None] | None = None,
    verify: bool = False,
    max_retries: int = 1,
    vision_model: str | None = None,
    evaluator=None,
    site_state_continuity: bool = True,
    verification_report: dict[str, Any] | None = None,
):
    """Generate the actual frame candidates requested by each production shot.

    `start_only` generates only the visual start anchor. `start_and_end` additionally
    generates the authored destination frame. The current Forge Born workflow uses
    independent start-only shots; endpoint chaining remains a future/optional mode.
    """
    if max_retries < 0:
        raise ValueError("max_retries must be non-negative")

    generated = []
    shots = [shot for shot in package.shots if shot.shot_type != "finished_clip"]
    if not shots:
        return generated
    total = len(shots)
    if refresh_model:
        # Fail for the entire batch before dispatching *any* paid request.
        # Previously approved frames remain authoritative and must not be
        # quietly superseded with unreviewed candidates.
        protected = [
            shot.shot_id for shot in shots
            if shot.approved_start_frame_asset_id or shot.approved_end_frame_asset_id
        ]
        if protected:
            raise ValueError(
                'Model refresh refuses human-approved boundary frames: '
                + ', '.join(protected)
                + '. Review/unapprove those frames explicitly before refreshing.'
            )

    active_evaluator = evaluator
    owns_evaluator = False
    if verify and active_evaluator is None:
        active_evaluator = create_rendered_evaluator(vision_model=vision_model)
        owns_evaluator = True

    site_view_frames: dict[tuple[str, str], tuple[str, str, str | None]] = {}
    site_frames: dict[str, tuple[str, str, str | None]] = {}
    _, max_prompt_chars = _provider_image_limits(animator)

    def _record_site_frame(shot, asset_id: str | None) -> None:
        if not asset_id or not _is_usable_asset_uri(package, asset_id):
            return
        view_key = _shot_site_view_key(package, shot)
        after_sig = _shot_site_state_signature(package, shot.shot_id, shot.site_id, "after")
        if view_key is not None:
            site_view_frames[(shot.site_id, view_key)] = (shot.shot_id, asset_id, after_sig)
        else:
            site_frames[shot.site_id] = (shot.shot_id, asset_id, after_sig)

    def _generate_with_verify(shot, role: str, *, extra_refs: list[dict[str, str]] | None = None):
        authored_prompt = shot.start_frame_prompt if role == 'start_frame' else (shot.end_frame_prompt or '')
        base_prompt = authored_prompt
        if extra_refs:
            ref_index = len(shot.reference_asset_ids) + 1
            base_prompt = _append_site_continuity_note(
                authored_prompt,
                ref_index=ref_index,
                source_shot_id=extra_refs[0]["source_shot_id"],
                max_prompt_chars=max_prompt_chars,
            )

        effective_prompt: str | None = base_prompt if base_prompt != authored_prompt else None
        total_attempts = (1 + max_retries) if verify else 1
        correction_lines: list[str] = []
        history: list[dict[str, Any]] = []
        last_assets = []
        last_eval: dict[str, Any] | None = None

        for attempt_idx in range(total_attempts):
            attempt_num = attempt_idx + 1
            assets = _invoke_animator_generate(
                animator,
                package,
                shot,
                role=role,
                prompt_override=effective_prompt,
                extra_references=extra_refs,
            )
            generated.extend(assets)
            last_assets = assets
            latest_asset = assets[-1]

            if verify and active_evaluator is not None:
                ref_paths = _local_reference_paths(package, shot)
                raw_eval = active_evaluator.evaluate_frame(
                    image_path=latest_asset.uri,
                    shot=shot,
                    frame_role=role,
                    reference_image_paths=ref_paths or None,
                )
                last_eval = _normalize_eval_result(raw_eval)
                verification_meta = {
                    'passed': last_eval['passed'],
                    'score': last_eval['score'],
                    'failed_criteria': list(last_eval['failed_criteria']),
                    'attempt': attempt_num,
                    'max_attempts': total_attempts,
                    'evaluator_model': last_eval.get('evaluator_model'),
                    'evaluation_id': last_eval.get('evaluation_id'),
                }
                latest_asset.metadata['verification'] = verification_meta
                history.append({'asset_id': latest_asset.asset_id, **verification_meta})

                if not isinstance(package.trace, dict):
                    package.trace = {}
                sb_verify = package.trace.setdefault('storyboard_verification', {})
                if not isinstance(sb_verify, dict):
                    sb_verify = {}
                    package.trace['storyboard_verification'] = sb_verify
                shot_summary = {
                    'passed': last_eval['passed'],
                    'attempts': len(history),
                    'max_attempts': total_attempts,
                    'final_asset_id': latest_asset.asset_id,
                    'failed_criteria': list(last_eval['failed_criteria']),
                    'score': last_eval['score'],
                    'evaluator_model': last_eval.get('evaluator_model'),
                    'history': list(history),
                }
                sb_verify.setdefault(shot.shot_id, {})[role] = shot_summary
                if verification_report is not None:
                    verification_report.setdefault(shot.shot_id, {})[role] = shot_summary

                if on_frame_complete:
                    on_frame_complete(package, shot, role, assets)

                if last_eval['passed']:
                    if progress:
                        progress(f'[verify] {shot.shot_id} {role}: PASS (attempt {attempt_num}/{total_attempts})')
                    break

                failed_str = ', '.join(last_eval['failed_criteria']) or 'unknown'
                if attempt_idx < max_retries:
                    for line in _build_verification_correction_lines(last_eval):
                        if line not in correction_lines:
                            correction_lines.append(line)
                    effective_prompt = _combine_prompt_with_correction(
                        base_prompt,
                        correction_lines,
                        max_prompt_chars=max_prompt_chars,
                    )
                    if progress:
                        progress(
                            f'[verify] {shot.shot_id} {role}: FAIL ({failed_str}) '
                            f'on attempt {attempt_num}/{total_attempts}; retrying'
                        )
                else:
                    if progress:
                        progress(
                            f'[verify] {shot.shot_id} {role}: FAIL ({failed_str}) '
                            f'after {attempt_num} attempt(s)'
                        )
            else:
                if on_frame_complete:
                    on_frame_complete(package, shot, role, assets)



        return last_assets

    try:
        for index, shot in enumerate(shots, 1):
            if shot.render_strategy != 'generated_video':
                raise ValueError(
                    f'Shot {shot.shot_id!r} is {shot.render_strategy!r}; this production path expects generated_video.'
                )
            if shot.frame_plan.mode not in {'start_only', 'start_and_end'}:
                raise ValueError(
                    f'Shot {shot.shot_id!r} uses unsupported frame plan {shot.frame_plan.mode!r} for frame candidate generation.'
                )

            if progress:
                progress(f'[frames] {index}/{total} {shot.shot_id}: preparing {shot.frame_plan.mode}')

            if shot.frame_plan.chain_from_shot_id:
                previous = predecessor_for(package, shot)
                start_id = _latest_boundary_id(previous, 'end_frame')
                if not start_id:
                    raise ValueError(
                        f'Shot {shot.shot_id!r} inherits {previous.shot_id!r} end frame, but that predecessor has no end-frame candidate yet.'
                    )
                if start_id not in shot.start_frame_asset_ids:
                    shot.start_frame_asset_ids.append(start_id)
                if progress:
                    progress(f'[frames] {shot.shot_id}: reusing {previous.shot_id} end candidate as exact start')
            else:
                start_id = _latest_boundary_id(shot, 'start_frame')
                reusable = bool(
                    skip_existing and start_id
                    and (not refresh_model or _matches_requested_model(
                        package, shot, start_id, model=refresh_model,
                        role='start_frame', references=list(shot.reference_asset_ids),
                    ))
                )
                if not reusable:
                    extra_refs: list[dict[str, str]] | None = None
                    if site_state_continuity:
                        continuity_ref = _select_site_state_continuity_ref(
                            package,
                            shot,
                            site_view_frames=site_view_frames,
                            site_frames=site_frames,
                            animator=animator,
                        )
                        if continuity_ref is not None:
                            extra_refs = [continuity_ref]
                            if progress:
                                progress(
                                    f"[frames] {shot.shot_id}: passing site-state continuity ref "
                                    f"{continuity_ref['asset_id']} from {continuity_ref['source_shot_id']}"
                                )
                    assets = _generate_with_verify(shot, 'start_frame', extra_refs=extra_refs)
                    start_id = assets[-1].asset_id
                    if progress:
                        progress(f'[frames] {shot.shot_id}: generated start candidate {start_id}')
                else:
                    _localize_existing(package, animator, shot, 'start_frame')

            if not start_id:
                raise ValueError(f'Shot {shot.shot_id!r} has no start-frame candidate.')

            _record_site_frame(shot, start_id)

            if shot.frame_plan.mode == 'start_and_end':
                end_id = _latest_boundary_id(shot, 'end_frame')
                expected_references = list(shot.reference_asset_ids)
                if start_id not in expected_references:
                    expected_references.append(start_id)
                reusable_end = bool(
                    skip_existing and end_id
                    and (not refresh_model or _matches_requested_model(
                        package, shot, end_id, model=refresh_model,
                        role='end_frame', references=expected_references,
                    ))
                )
                if not reusable_end:
                    with _candidate_pair_context(package, shot, start_id):
                        assets = _generate_with_verify(shot, 'end_frame')
                    end_id = assets[-1].asset_id
                    if progress:
                        progress(f'[frames] {shot.shot_id}: generated optional end candidate {end_id}')
                else:
                    _localize_existing(package, animator, shot, 'end_frame')

            if progress:
                label = 'start ready' if shot.frame_plan.mode == 'start_only' else 'start/end pair ready'
                progress(f'[frames] {index}/{total} {shot.shot_id}: {label} for human review')
    finally:
        if owns_evaluator and active_evaluator is not None and hasattr(active_evaluator, 'close'):
            active_evaluator.close()

    return generated


def _asset_id_for_frame(shot, role: str) -> str | None:
    if role == 'start_frame':
        return shot.approved_start_frame_asset_id or (shot.start_frame_asset_ids[-1] if shot.start_frame_asset_ids else None)
    if role == 'end_frame':
        return shot.approved_end_frame_asset_id or (shot.end_frame_asset_ids[-1] if shot.end_frame_asset_ids else None)
    raise ValueError(role)


def _asset_image(package: EpisodePackage, asset_id: str | None, *, alt: str, css_class: str = '') -> str:
    if not asset_id:
        return '<div class="missing">Not generated yet</div>'
    try:
        asset = package.find_asset(asset_id)
    except KeyError:
        return f'<div class="missing">Missing asset {html.escape(asset_id)}</div>'
    classes = f' class="{html.escape(css_class)}"' if css_class else ''
    return f'<img{classes} src="{html.escape(asset.uri)}" alt="{html.escape(alt)}">'


def _verification_badge(package: EpisodePackage, shot, role: str, asset_id: str | None) -> str:
    meta: dict[str, Any] | None = None
    if asset_id:
        try:
            asset = package.find_asset(asset_id)
            if isinstance(asset.metadata, dict) and isinstance(asset.metadata.get('verification'), dict):
                meta = asset.metadata['verification']
        except KeyError:
            pass
    if meta is None and isinstance(package.trace, dict):
        sb_verify = package.trace.get('storyboard_verification')
        if isinstance(sb_verify, dict) and isinstance(sb_verify.get(shot.shot_id), dict):
            role_meta = sb_verify[shot.shot_id].get(role)
            if isinstance(role_meta, dict):
                meta = role_meta
    if not meta:
        return ''
    passed = bool(meta.get('passed'))
    attempts = meta.get('attempt') or meta.get('attempts')
    max_attempts = meta.get('max_attempts')
    attempt_str = f' · {attempts}/{max_attempts}' if attempts and max_attempts else (f' · attempt {attempts}' if attempts else '')
    if passed:
        return f'<span class="verify-badge verify-pass">Verified PASS{html.escape(attempt_str)}</span>'
    failed = meta.get('failed_criteria') or []
    failed_text = ', '.join(str(c) for c in failed) if failed else 'failed'
    return f'<span class="verify-badge verify-fail">Verified FAIL ({html.escape(failed_text)}){html.escape(attempt_str)}</span>'


def _frame_panel(package: EpisodePackage, shot, role: str, prompt: str | None) -> str:
    asset_id = _asset_id_for_frame(shot, role)
    label = 'START FRAME' if role == 'start_frame' else 'END FRAME'
    inherited = ''
    if role == 'start_frame' and shot.frame_plan.chain_from_shot_id:
        inherited = f'<div class="handoff">↳ inherited from {html.escape(shot.frame_plan.chain_from_shot_id)} end frame</div>'
    badge = _verification_badge(package, shot, role, asset_id)
    asset_label = f'<code>{html.escape(asset_id)}</code>' if asset_id else '<span class="muted">pending</span>'
    return f"""<section class="frame-panel">
<div class="frame-heading"><b>{label}</b>{inherited}{badge}</div>
{_asset_image(package, asset_id, alt=f'{shot.shot_id} {label}')}
<div class="asset-id">{asset_label}</div>
<pre>{html.escape(prompt or '(no frame prompt)')}</pre>
</section>"""


def _storyboard_styles() -> str:
    return """
body{font:16px system-ui;max-width:1280px;margin:2rem auto;padding:0 1rem;background:#f7f7f5;color:#161616}
a{color:inherit}article{background:white;border:1px solid #bbb;border-radius:14px;padding:1rem;margin:1.2rem 0;box-shadow:0 2px 8px #0000000a}
.frame-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(360px,1fr));gap:1rem}.frame-panel{min-width:0}.frame-heading{display:flex;gap:.7rem;align-items:center;margin:.2rem 0 .5rem;flex-wrap:wrap}.handoff{font-size:.82rem;color:#5d5d5d}
.verify-badge{font-size:.75rem;padding:.15rem .45rem;border-radius:999px;font-weight:600}.verify-pass{background:#e7f6ec;color:#146c2e;border:1px solid #b7e4c7}.verify-fail{background:#fdecea;color:#a61d24;border:1px solid #f5c2c7}
img{display:block;width:100%;max-height:500px;object-fit:contain;background:#eee;border-radius:8px}.missing{height:260px;display:grid;place-items:center;border:2px dashed #bbb;border-radius:8px;color:#777;background:#fafafa}
pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f4f4f4;border-radius:8px;padding:.75rem;font:13px ui-monospace,SFMono-Regular,Menlo,monospace}.video-prompt{background:#111;color:#f5f5f5}
.asset-id{font-size:.78rem;color:#666;margin-top:.4rem}.muted{color:#888}.explain{padding:.9rem 1rem;border-left:4px solid #777;background:white}.planning-note{font-size:.9rem;color:#555}
"""


def build_storyboard(package: EpisodePackage, path: str | Path) -> Path:
    """Render the human production storyboard from the actual requested frame anchors."""
    out = Path(path)
    guide_path = out.with_name(f'{out.stem}.image-guide{out.suffix or ".html"}')
    cards = []
    for shot in package.shots:
        if shot.shot_type == "finished_clip":
            clip = package.find_asset(shot.approved_clip_asset_id)
            source = html.escape(clip.uri, quote=True)
            cards.append(f'<article><h3>{html.escape(shot.shot_id)} · {shot.duration_seconds:g}s · Finished clip</h3>'
                         f'<video controls preload="none" src="{source}"></video></article>')
            continue
        panels = [_frame_panel(package, shot, 'start_frame', shot.start_frame_prompt)]
        if shot.frame_plan.mode == 'start_and_end':
            panels.append(_frame_panel(package, shot, 'end_frame', shot.end_frame_prompt))
        visual = '<div class="frame-grid">' + ''.join(panels) + '</div>'
        motion = f'<h4>VIDEO MOTION / PERFORMANCE PROMPT</h4><pre class="video-prompt">{html.escape(shot.video_prompt or "(no video prompt)")}</pre>'
        cards.append(f"""<article>
<h3>{html.escape(shot.shot_id)} · {shot.duration_seconds:g}s · {html.escape(shot.frame_plan.mode)}</h3>
{visual}
{motion}
<p class="planning-note"><b>Shot:</b> {html.escape(shot.shot_id)} · <b>Site:</b> {html.escape(shot.site_id)} · <b>Status:</b> {html.escape(shot.status)}</p>
</article>""")
    doc = f"""<!doctype html><meta charset="utf-8"><title>{html.escape(package.title)} production storyboard</title>
<style>{_storyboard_styles()}</style>
<h1>{html.escape(package.title)} — Production Storyboard</h1>
<p>{html.escape(package.premise)}</p>
<div class="explain"><b>This is the final human pre-video review artifact.</b> Every unit shows its actual START anchor, including an inherited predecessor endpoint when explicitly chained, plus the complete video prompt. An END frame appears only for a unit explicitly authored as start_and_end. <a href="{html.escape(guide_path.name)}">Open the image-generation guide →</a></div>
{''.join(cards)}"""
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(doc)
    build_image_guide(package, guide_path, storyboard_name=out.name)
    return out


def _generation_prompt(asset, fallback: str | None = None) -> str:
    generation = asset.metadata.get('generation') if isinstance(asset.metadata, dict) else None
    if isinstance(generation, dict) and isinstance(generation.get('prompt'), str):
        return generation['prompt']
    return fallback or '(generation prompt unavailable)'


def _generation_refs(asset) -> list[str]:
    generation = asset.metadata.get('generation') if isinstance(asset.metadata, dict) else None
    refs = generation.get('reference_asset_ids') if isinstance(generation, dict) else None
    if isinstance(refs, list):
        return [str(value) for value in refs]
    return list(asset.source_asset_ids)


def _guide_role_assets(shot) -> list[tuple[str, str, str | None]]:
    result: list[tuple[str, str, str | None]] = []
    for role, ids, fallback in (
        ('start frame', shot.start_frame_asset_ids, shot.start_frame_prompt),
        ('end frame', shot.end_frame_asset_ids, shot.end_frame_prompt),
    ):
        for asset_id in ids:
            result.append((role, asset_id, fallback))
    return result


def _guide_card(package: EpisodePackage, *, title: str, asset_id: str, fallback: str | None = None) -> str:
    try:
        asset = package.find_asset(asset_id)
    except KeyError:
        return ''
    refs = _generation_refs(asset)
    inputs = []
    for index, ref_id in enumerate(refs, 1):
        try:
            ref = package.find_asset(ref_id)
            thumb = f'<img src="{html.escape(ref.uri)}" alt="input image {index}">'
        except KeyError:
            thumb = '<div class="missing">missing input</div>'
        inputs.append(f'<div class="input"><b>INPUT {index}</b><code>{html.escape(ref_id)}</code>{thumb}</div>')
    reusable = ' · reusable reference' if asset.kind == 'reference_image' or asset.metadata.get('reusable_reference') else ''
    return f"""<article>
<h2>{html.escape(title)}</h2>
<div class="equation"><b>{' + '.join(f'INPUT {index}' for index in range(1, len(inputs)+1)) if inputs else 'TEXT-ONLY INPUT'} + PROMPT → OUTPUT</b></div>
<h3>Input images, in provider order</h3>
<div class="inputs">{''.join(inputs) if inputs else '<span class="muted">No input images</span>'}</div>
<h3>Exact prompt</h3>
<pre>{html.escape(_generation_prompt(asset, fallback))}</pre>
<div class="output"><b>OUTPUT</b>{_asset_image(package, asset_id, alt=title)}</div>
<p><b>Asset:</b> <code>{html.escape(asset_id)}</code> · <b>Status:</b> {html.escape(asset.status)}{html.escape(reusable)} · <b>Provider/model:</b> {html.escape(asset.provider or 'unknown')} / {html.escape(asset.model or 'unknown')}</p>
</article>"""


def build_image_guide(package: EpisodePackage, path: str | Path, *, storyboard_name: str | None = None) -> Path:
    """Show how each generated frame/reference image was made: inputs + prompt -> output."""
    cards = []
    seen: set[str] = set()
    for shot in package.shots:
        for role, asset_id, fallback in _guide_role_assets(shot):
            if asset_id in seen:
                continue
            seen.add(asset_id)
            card = _guide_card(package, title=f'{shot.shot_id} — {role}', asset_id=asset_id, fallback=fallback)
            if card:
                cards.append(card)
    for asset in package.assets:
        if asset.asset_id in seen:
            continue
        if asset.kind == 'reference_image' and asset.authority == 'generated':
            card = _guide_card(package, title=f'reusable reference — {asset.asset_id}', asset_id=asset.asset_id)
            if card:
                cards.append(card)
                seen.add(asset.asset_id)
    back = f'<p><a href="{html.escape(storyboard_name)}">← Production storyboard</a></p>' if storyboard_name else ''
    doc = f"""<!doctype html><meta charset="utf-8"><title>{html.escape(package.title)} image guide</title>
<style>{_storyboard_styles()}.inputs{{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:.7rem}}.input{{background:#fff;border:1px solid #ccc;border-radius:8px;padding:.5rem}}.input code{{display:block;font-size:.72rem;color:#666;margin:.2rem 0}}.input img{{height:180px;object-fit:contain}}.output{{max-width:850px;margin-top:1rem}}.equation{{padding:.6rem;background:#eef;border-radius:6px;margin:.4rem 0}}</style>
<h1>{html.escape(package.title)} — Image Generation Guide</h1>
<div class="explain">For every generated start frame, optional end frame, or reusable reference image, this page shows the ordered image inputs, exact provider prompt, and resulting output.</div>
{back}{''.join(cards) if cards else '<p>No generated frame/reference images are recorded yet.</p>'}"""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(doc)
    return out
