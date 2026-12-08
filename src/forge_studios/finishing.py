from __future__ import annotations

import shutil
import subprocess
import time
from dataclasses import dataclass
import re
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse
from urllib.request import urlretrieve

from .ai_runtime import AIRuntimeMediaClient, runtime_asset, studios_trace
from .asset_resolution import discover_asset_sources
from .audio_master import mix_program_audio
from .contracts import AudioMaster, EpisodePackage
from .filmmaker import EndCardRenderSpec, probe_media, render
from .local_config import LocalSecretStore
from .narration import PlacedLine, place_narration, write_captions
from .telemetry import TelemetrySink


MusicMode = Literal['video', 'style', 'custom', 'none']
EndCardLayout = Literal['centered_stack', 'corner_brand']


@dataclass(frozen=True)
class EndCardProfile:
    enabled: bool
    main_logo_asset_id: str
    secondary_logo_asset_id: str | None = None
    layout: EndCardLayout = 'centered_stack'
    duration_seconds: float = 3.0
    fade_seconds: float = 0.35
    main_width_fraction: float = 0.54
    main_max_height_fraction: float = 0.30
    secondary_width_fraction: float = 0.28
    secondary_max_height_fraction: float = 0.185
    margin_fraction: float = 0.04
    zoom_start: float = 0.96
    zoom_end: float = 1.06
    background: str = 'black'
    show_episode_info: bool = True
    urls: tuple[str, ...] = ()
    website_text: str | None = None
    url_separator: str = '   |   '
    copyright_text: str | None = None
    copyright_holder: str | None = None
    copyright_year: int | None = None


@dataclass(frozen=True)
class MusicProfile:
    enabled: bool
    provider: str = 'fal'
    model: str = 'sonilo/v1.1/video-to-music'
    default_mode: MusicMode = 'style'
    prompt_library: str | None = None
    prompt_id: str | None = None
    inline_prompt: str | None = None
    prompt_influence: float = 0.5
    mix_level: float = 0.18
    fade_in_seconds: float = 0.4
    fade_out_seconds: float = 0.8


@dataclass(frozen=True)
class FinishingProfile:
    path: Path
    profile_id: str
    end_card: EndCardProfile | None
    music: MusicProfile | None


def _load_yaml(path: Path) -> dict[str, Any]:
    try:
        import yaml
    except ImportError as exc:
        raise RuntimeError('Install Forge Studios with YAML support') from exc
    value=yaml.safe_load(path.read_text())
    if not isinstance(value,dict):
        raise ValueError(f'expected YAML mapping: {path}')
    return value


def _coerce_urls(raw: Any) -> tuple[str, ...]:
    if isinstance(raw, str):
        text = raw.strip()
        return (text,) if text else ()
    if isinstance(raw, (list, tuple)):
        return tuple(str(item).strip() for item in raw if str(item).strip())
    return ()


def _end_card_profile_from_mapping(end_raw: Any) -> EndCardProfile | None:
    if not isinstance(end_raw, dict) or not bool(end_raw.get('enabled', True)):
        return None
    main_raw = end_raw.get('main_logo_asset_id')
    if not main_raw:
        raise ValueError('end_card requires main_logo_asset_id when enabled')
    secondary_raw = end_raw.get('secondary_logo_asset_id')
    layout = str(end_raw.get('layout') or 'centered_stack')
    if layout not in {'centered_stack', 'corner_brand'}:
        raise ValueError(f'unsupported end_card layout: {layout!r}')
    return EndCardProfile(
        enabled=True,
        main_logo_asset_id=str(main_raw).strip(),
        secondary_logo_asset_id=str(secondary_raw).strip() if secondary_raw else None,
        layout=layout,  # type: ignore[arg-type]
        duration_seconds=float(end_raw.get('duration_seconds', 3.0)),
        fade_seconds=float(end_raw.get('fade_seconds', 0.35)),
        main_width_fraction=float(end_raw.get('main_width_fraction', 0.54)),
        main_max_height_fraction=float(end_raw.get('main_max_height_fraction', 0.30)),
        secondary_width_fraction=float(end_raw.get('secondary_width_fraction', 0.28)),
        secondary_max_height_fraction=float(end_raw.get('secondary_max_height_fraction', 0.185)),
        margin_fraction=float(end_raw.get('margin_fraction', 0.04)),
        zoom_start=float(end_raw.get('zoom_start', 0.96)),
        zoom_end=float(end_raw.get('zoom_end', 1.06)),
        background=str(end_raw.get('background', 'black')),
        show_episode_info=bool(end_raw.get('show_episode_info', True)),
        urls=_coerce_urls(end_raw.get('urls')),
        website_text=str(end_raw['website_text']).strip() if end_raw.get('website_text') else None,
        url_separator=str(end_raw.get('url_separator') or '   |   '),
        copyright_text=str(end_raw['copyright_text']) if end_raw.get('copyright_text') else None,
        copyright_holder=str(end_raw['copyright_holder']) if end_raw.get('copyright_holder') else None,
        copyright_year=int(end_raw['copyright_year']) if end_raw.get('copyright_year') is not None else None,
    )


def discover_finishing_profile(package_path: str|Path) -> Path | None:
    """Find a production override or show-owned finishing profile above a package."""
    package=Path(package_path).expanduser().resolve()
    candidates=[package.parent/'finishing.yaml']
    for parent in package.parents:
        candidates.append(parent/'show'/'finishing.yaml')
    seen:set[Path]=set()
    for candidate in candidates:
        if candidate in seen:
            continue
        seen.add(candidate)
        if candidate.is_file():
            return candidate
    return None


def load_finishing_profile(path: str|Path) -> FinishingProfile:
    profile_path=Path(path).expanduser().resolve(); raw=_load_yaml(profile_path)
    if raw.get('kind')!='finishing_profile':
        raise ValueError(f'finishing profile must have kind=finishing_profile: {profile_path}')
    end_card=_end_card_profile_from_mapping(raw.get('end_card'))
    music_raw=raw.get('music')
    music=None
    if isinstance(music_raw,dict) and bool(music_raw.get('enabled',True)):
        mode=str(music_raw.get('default_mode','style'))
        if mode not in {'video','style','custom','none'}:
            raise ValueError(f'unsupported default music mode: {mode!r}')
        music=MusicProfile(
            enabled=True,
            provider=str(music_raw.get('provider','fal')),
            model=str(music_raw.get('model','sonilo/v1.1/video-to-music')),
            default_mode=mode,  # type: ignore[arg-type]
            prompt_library=str(music_raw['prompt_library']) if music_raw.get('prompt_library') else None,
            prompt_id=str(music_raw['prompt_id']) if music_raw.get('prompt_id') else None,
            prompt_influence=float(music_raw.get('prompt_influence',0.5)),
            mix_level=float(music_raw.get('mix_level',0.18)),
            fade_in_seconds=float(music_raw.get('fade_in_seconds',0.4)),
            fade_out_seconds=float(music_raw.get('fade_out_seconds',0.8)),
        )
    return FinishingProfile(path=profile_path,profile_id=str(raw.get('id') or profile_path.stem),end_card=end_card,music=music)


def _manifest_records(manifest_path: Path) -> dict[str, dict[str, Any]]:
    raw=_load_yaml(manifest_path)
    if raw.get('kind')!='asset_manifest':
        raise ValueError(f'asset manifest must have kind=asset_manifest: {manifest_path}')
    return {
        str(item['asset_id']):item
        for item in raw.get('assets',[])
        if isinstance(item,dict) and item.get('asset_id')
    }


def resolve_manifest_asset(asset_id: str, *, manifest_path: str|Path, asset_root: str|Path) -> Path:
    manifest=Path(manifest_path).expanduser().resolve(); root=Path(asset_root).expanduser().resolve()
    record=_manifest_records(manifest).get(asset_id)
    if record is None:
        raise KeyError(f'asset {asset_id!r} is not present in {manifest}')
    storage_key=record.get('storage_key')
    if not isinstance(storage_key,str) or not storage_key:
        raise ValueError(f'asset {asset_id!r} has no storage_key')
    key=Path(storage_key)
    if key.is_absolute() or '..' in key.parts:
        raise ValueError(f'unsafe asset storage_key for {asset_id!r}: {storage_key!r}')
    path=root/key
    if not path.is_file():
        raise FileNotFoundError(f'asset {asset_id!r} resolves to missing file: {path}')
    return path


def _resolve_end_card_asset(
    asset_id: str,
    *,
    package: EpisodePackage | None,
    manifest_path: str|Path|None,
    asset_root: str|Path|None,
) -> Path:
    if package is not None:
        for asset in package.assets:
            if asset.asset_id != asset_id:
                continue
            uri = asset.uri
            if uri and not uri.startswith(('http://', 'https://', 'asset://')):
                candidate = Path(uri).expanduser()
                if candidate.is_file():
                    return candidate.resolve()
    if not manifest_path or not asset_root:
        raise ValueError(
            f'end card asset {asset_id!r} is not bound locally on package and no '
            '--asset-manifest/--asset-root or discoverable asset sources were found'
        )
    return resolve_manifest_asset(asset_id, manifest_path=manifest_path, asset_root=asset_root)


def _episode_label_from_package(package: EpisodePackage | None) -> str | None:
    if package is None:
        return None
    trace = package.trace if isinstance(package.trace, dict) else {}
    for key in ('episode_plan', 'episode_seed'):
        block = trace.get(key)
        if isinstance(block, dict):
            season = block.get('season_number') or block.get('season')
            ep = block.get('episode_number')
            if season is not None and ep is not None:
                return f'SEASON {int(season)} · EPISODE {int(ep)}'
    match = re.match(r'^s(\d+)e(\d+)', package.episode_id.strip(), re.IGNORECASE)
    if match:
        return f'SEASON {int(match.group(1))} · EPISODE {int(match.group(2))}'
    if isinstance(trace.get('episode_seed'), dict) and trace['episode_seed'].get('episode_number') is not None:
        return f"EPISODE {int(trace['episode_seed']['episode_number'])}"
    return None


def _resolve_copyright_text(spec: EndCardProfile) -> str | None:
    if spec.copyright_text and spec.copyright_text.strip():
        return spec.copyright_text.strip()
    if spec.copyright_holder and spec.copyright_holder.strip():
        year_part = f'{spec.copyright_year} ' if spec.copyright_year else ''
        return f'© {year_part}{spec.copyright_holder.strip()}. All rights reserved.'
    return None


def resolve_end_card(
    profile: FinishingProfile,
    *,
    manifest_path: str|Path|None = None,
    asset_root: str|Path|None = None,
    package: EpisodePackage | None = None,
) -> EndCardRenderSpec | None:
    spec=profile.end_card
    if not spec or not spec.enabled:
        return None
    episode_label = _episode_label_from_package(package) if spec.show_episode_info else None
    episode_title = package.title.strip() if (spec.show_episode_info and package and package.title) else None
    main_logo = _resolve_end_card_asset(
        spec.main_logo_asset_id,
        package=package,
        manifest_path=manifest_path,
        asset_root=asset_root,
    )
    secondary_logo = (
        _resolve_end_card_asset(
            spec.secondary_logo_asset_id,
            package=package,
            manifest_path=manifest_path,
            asset_root=asset_root,
        )
        if spec.secondary_logo_asset_id
        else None
    )
    return EndCardRenderSpec(
        main_logo=main_logo,
        secondary_logo=secondary_logo,
        layout=spec.layout,
        duration_seconds=spec.duration_seconds,
        fade_seconds=spec.fade_seconds,
        main_width_fraction=spec.main_width_fraction,
        main_max_height_fraction=spec.main_max_height_fraction,
        secondary_width_fraction=spec.secondary_width_fraction,
        secondary_max_height_fraction=spec.secondary_max_height_fraction,
        margin_fraction=spec.margin_fraction,
        zoom_start=spec.zoom_start,
        zoom_end=spec.zoom_end,
        background=spec.background,
        episode_label=episode_label,
        episode_title=episode_title,
        website_text=spec.website_text,
        urls=spec.urls,
        url_separator=spec.url_separator,
        copyright_text=_resolve_copyright_text(spec),
    )


def finishing_profile_from_package(package: EpisodePackage, package_path: str|Path='episode-package.json') -> FinishingProfile | None:
    """Build a FinishingProfile from EpisodePackage.finishing (end_card and/or music) when present."""
    finishing = package.finishing if isinstance(package.finishing, dict) else {}
    end_card = _end_card_profile_from_mapping(finishing.get('end_card'))

    music: MusicProfile | None = None
    raw = finishing.get('music')
    if isinstance(raw, dict) and bool(raw.get('enabled', True)):
        desc=raw.get('description') or raw.get('prompt') or raw.get('template')
        inline=str(desc).strip() if isinstance(desc, str) and desc.strip() else None
        mode=str(raw.get('mode') or raw.get('default_mode') or 'style')
        if mode not in {'video','style','custom','none'}:
            raise ValueError(f'unsupported default music mode: {mode!r}')
        if mode != 'style' or inline:
            music=MusicProfile(
                enabled=True,
                provider=str(raw.get('provider','fal')),
                model=str(raw.get('model','sonilo/v1.1/video-to-music')),
                default_mode=mode,  # type: ignore[arg-type]
                inline_prompt=inline,
                prompt_influence=float(raw.get('prompt_influence',0.5)),
                mix_level=float(raw.get('mix_level',0.18)),
                fade_in_seconds=float(raw.get('fade_in_seconds',0.4)),
                fade_out_seconds=float(raw.get('fade_out_seconds',0.8)),
            )

    if end_card is None and music is None:
        return None
    return FinishingProfile(
        path=Path(package_path).expanduser().resolve(),
        profile_id=f'{package.show_id}_package_finishing',
        end_card=end_card,
        music=music,
    )


def load_profile_music_prompt(profile: FinishingProfile) -> str:
    music=profile.music
    if music and music.inline_prompt and music.inline_prompt.strip():
        return music.inline_prompt.strip()
    if not music or not music.prompt_library or not music.prompt_id:
        raise ValueError(f'finishing profile {profile.profile_id!r} does not define a style prompt')
    library=(profile.path.parent/music.prompt_library).resolve()
    raw=_load_yaml(library)
    for item in raw.get('prompts',[]):
        if isinstance(item,dict) and str(item.get('id'))==music.prompt_id:
            text=str(item.get('template') or '').strip()
            if not text:
                raise ValueError(f'music prompt {music.prompt_id!r} has an empty template')
            return text
    raise KeyError(f'music prompt {music.prompt_id!r} not found in {library}')


def compose_music_prompt(
    profile: FinishingProfile,
    mode: MusicMode,
    *,
    custom_prompt: str|None=None,
    direction: str|None=None,
) -> str | None:
    if mode=='none':
        return None
    if mode=='video':
        if custom_prompt or direction:
            raise ValueError('video music mode does not accept prompt text')
        return None
    if mode=='custom':
        text=(custom_prompt or '').strip()
        if not text:
            raise ValueError('custom music mode requires --music-prompt')
        return text
    prompt=load_profile_music_prompt(profile)
    if custom_prompt:
        raise ValueError('style music mode uses the show prompt; use --music-direction to add episode direction or custom mode to replace it')
    if direction and direction.strip():
        prompt=f'{prompt}\n\nEPISODE DIRECTION\n{direction.strip()}'
    return prompt


def _sonilo_payload(video_url: str, *, prompt: str|None, prompt_influence: float) -> dict[str, Any]:
    payload:dict[str,Any]={'video_url':video_url,'num_samples':1}
    if prompt is not None:
        payload['prompt']=prompt
        payload['prompt_influence']=prompt_influence
    return payload


def generate_sonilo_music(
    video: str|Path,
    output: str|Path,
    *,
    model: str='sonilo/v1.1/video-to-music',
    prompt: str|None=None,
    prompt_influence: float=0.5,
    local_config: LocalSecretStore|None=None,
    telemetry: TelemetrySink|None=None,
    progress=print,
    client_timeout_seconds: float|None=None,
    poll_interval_seconds: float=5.0,
    runtime_client: AIRuntimeMediaClient|None=None,
    production_id: str|None=None,
    episode_id: str|None=None,
    show_id: str|None=None,
) -> Path:
    src=Path(video).expanduser().resolve(); out=Path(output).expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(src)
    out.parent.mkdir(parents=True,exist_ok=True)
    runtime_assets:dict[str,dict[str,str]]={}
    video_url=runtime_asset(str(src),assets=runtime_assets,asset_id='picture_lock')
    if not video_url:
        raise RuntimeError('could not prepare picture lock for AI Runtime')
    payload=_sonilo_payload(video_url,prompt=prompt,prompt_influence=prompt_influence)
    sink=telemetry or TelemetrySink(); started=time.monotonic()
    sink.emit(
        'music_generation.started',provider='fal',transport='agenticforge-ai-runtime',
        model=model,video=str(src),prompt=prompt,prompt_influence=prompt_influence,
        production_id=production_id,episode_id=episode_id,show_id=show_id,
    )
    if progress:
        progress(f'[ai-runtime/fal] music: submitting {model}')
    runtime=runtime_client or AIRuntimeMediaClient(
        timeout_seconds=max((client_timeout_seconds or 600)+30,60),
    )
    owns_runtime=runtime_client is None
    try:
        envelope=runtime.generate(
            model=model,
            arguments=payload,
            assets=runtime_assets,
            metadata={'caller':'forge-studios','role':'music'},
            trace=studios_trace(
                production_id=production_id,
                episode_id=episode_id,
                show_id=show_id,
                role='music',
                purpose='music_generation',
            ),
            client_timeout_seconds=client_timeout_seconds,
            poll_interval_seconds=poll_interval_seconds,
        )
    except Exception as exc:
        sink.emit(
            'music_generation.failed',provider='fal',transport='agenticforge-ai-runtime',
            model=model,error=str(exc),production_id=production_id,
            episode_id=episode_id,show_id=show_id,
        )
        raise
    finally:
        if owns_runtime:
            runtime.close()
    raw=envelope['result']; request_id=envelope.get('request_id')
    audio=raw.get('audio') if isinstance(raw,dict) else None
    if not isinstance(audio,dict) or not isinstance(audio.get('url'),str):
        audios=raw.get('audios') if isinstance(raw,dict) else None
        audio=audios[0] if isinstance(audios,list) and audios and isinstance(audios[0],dict) else None
    if not isinstance(audio,dict) or not isinstance(audio.get('url'),str):
        raise RuntimeError('Sonilo returned no recognizable audio URL')
    remote=audio['url']; parsed=urlparse(remote)
    if parsed.scheme not in {'http','https'}:
        raise RuntimeError(f'Sonilo returned unsupported audio URI: {remote}')
    urlretrieve(remote,out)
    sink.emit(
        'music_generation.completed',provider='fal',transport='agenticforge-ai-runtime',
        model=str(envelope.get('model') or model),request_id=request_id,
        uri=str(out),remote_uri=remote,prompt=prompt,prompt_influence=prompt_influence,
        production_id=production_id,episode_id=episode_id,show_id=show_id,
        latency_ms=round((time.monotonic()-started)*1000,1),
    )
    return out

def _ffprobe_for(ffmpeg: str) -> str:
    path=Path(ffmpeg)
    return str(path.with_name('ffprobe')) if path.name!='ffprobe' else str(path)


def _probe_duration(path: Path, *, ffprobe: str) -> float:
    result=subprocess.run(
        [ffprobe,'-v','error','-show_entries','format=duration','-of','default=noprint_wrappers=1:nokey=1',str(path)],
        check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,
    )
    return float(result.stdout.strip())


def _mix_music_command(
    *,
    ffmpeg: str,
    video: Path,
    music: Path,
    output: Path,
    level: float,
    duration_seconds: float,
    fade_in_seconds: float,
    fade_out_seconds: float,
    fade_out_start_seconds: float | None = None,
) -> list[str]:
    if level < 0:
        raise ValueError('music level cannot be negative')
    fade_in=max(0.0,min(fade_in_seconds,duration_seconds))
    if fade_out_start_seconds is not None:
        fade_out_start=max(0.0,min(fade_out_start_seconds,duration_seconds))
        fade_out=max(0.0,min(fade_out_seconds,duration_seconds-fade_out_start))
    else:
        fade_out=max(0.0,min(fade_out_seconds,duration_seconds))
        fade_out_start=max(0.0,duration_seconds-fade_out)
    filters=(
        f'[1:a]volume={level:g},afade=t=in:st=0:d={fade_in:g},'
        f'afade=t=out:st={fade_out_start:g}:d={fade_out:g}[music];'
        '[0:a][music]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,'
        'alimiter=limit=0.98[a]'
    )
    return [
        ffmpeg,'-y','-i',str(video),'-i',str(music),
        '-filter_complex',filters,
        '-map','0:v:0','-map','[a]','-c:v','copy','-c:a','aac','-ar','48000','-ac','2','-shortest',str(output),
    ]


def mix_music(
    video: str|Path,
    music: str|Path,
    output: str|Path,
    *,
    ffmpeg: str='ffmpeg',
    level: float=0.18,
    fade_in_seconds: float=0.4,
    fade_out_seconds: float=0.8,
    fade_out_before_end_seconds: float=0.0,
    telemetry: TelemetrySink|None=None,
    production_id: str|None=None,
    episode_id: str|None=None,
    show_id: str|None=None,
) -> Path:
    video_path=Path(video).expanduser().resolve(); music_path=Path(music).expanduser().resolve(); out=Path(output).expanduser().resolve()
    if not video_path.is_file(): raise FileNotFoundError(video_path)
    if not music_path.is_file(): raise FileNotFoundError(music_path)
    out.parent.mkdir(parents=True,exist_ok=True)
    duration=_probe_duration(video_path,ffprobe=_ffprobe_for(ffmpeg))
    fade_out_start = (
        max(0.0, duration - fade_out_before_end_seconds)
        if fade_out_before_end_seconds > 0 and duration > fade_out_before_end_seconds
        else None
    )
    cmd=_mix_music_command(
        ffmpeg=ffmpeg,video=video_path,music=music_path,output=out,level=level,duration_seconds=duration,
        fade_in_seconds=fade_in_seconds,fade_out_seconds=fade_out_seconds,
        fade_out_start_seconds=fade_out_start,
    )
    subprocess.run(cmd,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    (telemetry or TelemetrySink()).emit(
        'final_mix.completed',video=str(video_path),music=str(music_path),
        uri=str(out),music_level=level,production_id=production_id,
        episode_id=episode_id,show_id=show_id,
    )
    return out


def score_video(
    video: str|Path,
    output: str|Path,
    *,
    profile: FinishingProfile,
    music_mode: MusicMode|None=None,
    music_prompt: str|None=None,
    music_direction: str|None=None,
    prompt_influence: float|None=None,
    music_level: float|None=None,
    music_output: str|Path|None=None,
    ffmpeg: str='ffmpeg',
    telemetry: TelemetrySink|None=None,
    progress=print,
    client_timeout_seconds: float|None=None,
    poll_interval_seconds: float=5.0,
    production_id: str|None=None,
    episode_id: str|None=None,
    show_id: str|None=None,
    lines: list[PlacedLine] | None = None,
    master: AudioMaster | None = None,
    music_wav: Path | None = None,
) -> Path:
    """Generate a fresh music stem for an existing picture lock and mix it deterministically."""
    source=Path(video).expanduser().resolve(); out=Path(output).expanduser().resolve(); sink=telemetry or TelemetrySink()
    if source==out:
        raise ValueError('music scoring output must differ from the input picture lock')
    music=profile.music
    mode=music_mode or (music.default_mode if music else 'none')
    program_mix = bool(lines or master or music_wav)
    music_path = music_wav
    level = 1.0 if music_level is None else music_level
    fade_in = fade_out = lead_before_end = 0.0

    if music_wav is None and mode != 'none' and music and music.enabled:
        if music.provider != 'fal':
            raise ValueError(f'unsupported music provider: {music.provider!r}')
        prompt = compose_music_prompt(profile, mode, custom_prompt=music_prompt, direction=music_direction)
        influence = music.prompt_influence if prompt_influence is None else prompt_influence
        level = music.mix_level if music_level is None else music_level
        music_path = Path(music_output).expanduser().resolve() if music_output else out.with_name(f'{out.stem}-music.m4a')
        generate_sonilo_music(
            source, music_path, model=music.model, prompt=prompt, prompt_influence=influence,
            telemetry=sink, progress=progress, client_timeout_seconds=client_timeout_seconds,
            poll_interval_seconds=poll_interval_seconds, production_id=production_id,
            episode_id=episode_id, show_id=show_id,
        )
        fade_in = music.fade_in_seconds
        fade_out = music.fade_out_seconds
        if profile.end_card and profile.end_card.enabled:
            lead_before_end = max(5.0, profile.end_card.duration_seconds + profile.end_card.fade_seconds)
            fade_out = max(fade_out, lead_before_end - profile.end_card.duration_seconds + fade_out)
    if program_mix:
        duration = probe_media(str(source), ffprobe=_ffprobe_for(ffmpeg))["duration_seconds"]
        metrics = mix_program_audio(
            source, out, duration=duration, lines=lines or [], music=music_path, music_level=level,
            master=master, ffmpeg=ffmpeg, fade_in=fade_in, fade_out=fade_out,
            fade_out_start=duration - lead_before_end if 0 < lead_before_end < duration else None,
        )
        sink.emit(
            'final_mix.completed', video=str(source), music=str(music_path) if music_path else None,
            uri=str(out), production_id=production_id, episode_id=episode_id, show_id=show_id,
            narration_lines=len(lines or []), **metrics,
        )
        return out
    if music_path is None:
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, out)
        return out
    return mix_music(
        source,music_path,out,ffmpeg=ffmpeg,level=level,fade_in_seconds=fade_in,
        fade_out_seconds=fade_out,fade_out_before_end_seconds=lead_before_end,
        telemetry=sink,production_id=production_id,episode_id=episode_id,show_id=show_id,
    )


def finish_episode(
    package: EpisodePackage,
    *,
    package_path: str|Path,
    output: str|Path,
    profile: FinishingProfile,
    music_wav: Path | None = None,
    manifest_path: str|Path|None=None,
    asset_root: str|Path|None=None,
    ffmpeg: str='ffmpeg',
    resolution: str='auto',
    telemetry: TelemetrySink|None=None,
    music_mode: MusicMode|None=None,
    music_prompt: str|None=None,
    music_direction: str|None=None,
    prompt_influence: float|None=None,
    music_level: float|None=None,
    picture_lock_output: str|Path|None=None,
    music_output: str|Path|None=None,
    progress=print,
    client_timeout_seconds: float|None=None,
    poll_interval_seconds: float=5.0,
    normalize_audio: bool=True,
) -> Path:
    """Create picture lock, then finish it with the configured music and narration."""
    out=Path(output).expanduser().resolve(); out.parent.mkdir(parents=True,exist_ok=True); sink=telemetry or TelemetrySink()
    discovered_manifest,discovered_root=discover_asset_sources(package_path)
    manifest=Path(manifest_path).expanduser().resolve() if manifest_path else discovered_manifest
    root=Path(asset_root).expanduser().resolve() if asset_root else discovered_root
    end_card=None
    if profile.end_card:
        end_card=resolve_end_card(profile,manifest_path=manifest,asset_root=root,package=package)
    picture=Path(picture_lock_output).expanduser().resolve() if picture_lock_output else out.with_name(f'{out.stem}-picture-lock{out.suffix}')
    if picture == out:
        raise ValueError("picture lock output must differ from the final output")
    if music_wav is not None:
        if music_wav.suffix.lower() != ".wav" or not music_wav.is_file():
            raise ValueError(f"finished music must be a local WAV file: {music_wav}")
        if music_wav.resolve() in {out, picture}:
            raise ValueError("finished music must differ from both render outputs")
    program_mix = bool(package.narration or package.audio_master or music_wav)
    shot_starts = {} if any(line.shot_id for line in package.narration) else None
    render(
        package, picture, ffmpeg=ffmpeg, telemetry=sink, end_card=end_card, resolution=resolution,
        normalize_audio=normalize_audio and not program_mix, shot_starts=shot_starts,
    )
    lines = []
    if package.narration:
        duration = probe_media(str(picture), ffprobe=_ffprobe_for(ffmpeg))["duration_seconds"]
        lines = place_narration(
            package, package_path=Path(package_path).resolve(), shot_starts=shot_starts or {}, duration=duration,
        )
    result = score_video(
        picture,out,profile=profile,music_mode=music_mode,music_prompt=music_prompt,music_direction=music_direction,
        prompt_influence=prompt_influence,music_level=music_level,music_output=music_output,ffmpeg=ffmpeg,
        telemetry=sink,progress=progress,client_timeout_seconds=client_timeout_seconds,
        poll_interval_seconds=poll_interval_seconds,production_id=package.production_id,
        episode_id=package.episode_id,show_id=package.show_id,
        lines=lines, master=package.audio_master, music_wav=music_wav,
    )
    if lines:
        write_captions(lines, result)
    return result
