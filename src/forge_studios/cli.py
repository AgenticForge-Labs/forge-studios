from __future__ import annotations
import argparse,getpass,json,webbrowser
from tempfile import TemporaryDirectory
from pathlib import Path
from .animator import AnimatorService, assert_generation_preflight
from .asset_resolution import bind_missing_references,discover_asset_sources
from .clip_qa import DEFAULT_CLIP_QA_MODEL,evaluate_generated_clip,qa_package_clips,record_clip_qa_result
from .continuity import extract_boundary_frames
from .director import AutonomyPolicy,DirectorService,plan_work
from .animation_audit import audit_animation_capture
from .engine_animation import encode_animation_capture,export_animation_projects
from .render_import import import_render
from .filmmaker import parse_resolution,render,write_edit_plan
from .finishing import FinishingProfile,discover_finishing_profile,finish_episode,finishing_profile_from_package,load_finishing_profile,score_video
from .frame_plan import validate_frame_plans
from .io import load_package,save_json
from .mlt_backend import render_timeline
from .narration import acquire_take,review_take
from .package_ops import add_reference,approve_asset,bind_inherited_start_frame,register_asset,reject_asset,remove_reference,set_frame_plan,set_prompt
from .providers import FalProvider,MockProvider
from .local_config import LocalSecretStore
from .storyboard import build_storyboard,generate_boundary_candidates
from .storyboard_export import export_storyboard_review
from .telemetry import TelemetrySink
from .timeline import save_timeline
from .timeline_adapter import timeline_from_episode_package
from .shorts import render_short,write_short_edit_plan
from .storage import backup_media,publish_release

def _provider(name,output_dir,*,progress=None,client_timeout_seconds=None,poll_interval_seconds=None,image_edit_model=None):
    if name=='mock': return MockProvider(output_dir)
    if name=='fal': return FalProvider(output_dir=output_dir,progress=progress,client_timeout_seconds=client_timeout_seconds,poll_interval_seconds=poll_interval_seconds,image_edit_model=image_edit_model)
    raise ValueError(name)

def _media_output_dir(args,p):
    if getattr(args,'output_dir',None):
        return args.output_dir
    asset_root=getattr(args,'asset_root',None) or discover_asset_sources(args.package)[1]
    if not asset_root:
        raise ValueError('cannot find forge-assets; pass --asset-root or --output-dir')
    package_path=Path(args.package).resolve()
    run_id=package_path.parent.name if package_path.parent.parent.name==p.episode_id else p.production_id
    for label,value in (('episode_id',p.episode_id),('run_id',run_id)):
        if not value or value in {'.','..'} or '/' in value or '\\' in value:
            raise ValueError(f'unsafe {label}: {value!r}')
    return Path(asset_root)/'forge-born'/'episodes'/p.episode_id/run_id/'candidates'

def _scores(values):
    result={}
    for item in values or []:
        if '=' not in item: raise ValueError(f'score must be name=value, got {item!r}')
        name,value=item.split('=',1); result[name]=float(value)
    return result

def _run_with_failure_checkpoint(package_path,p,operation):
    """Persist in-memory attempt diagnostics before re-raising a failed command."""
    try:
        return operation()
    except Exception as exc:
        try:
            save_json(package_path,p)
        except Exception as checkpoint_exc:
            exc.add_note(f'Forge Studios could not checkpoint the failed package state: {checkpoint_exc}')
        raise

def _keys(args):
    s=LocalSecretStore()
    if args.action=='set':
        value=args.value or getpass.getpass(f'{args.name}: '); print(f'stored {args.name} in {s.set(args.name,value)}')
    else:
        for name in s.list_names(): print(name)

def _package(args):
    p=load_package(args.path); issues=validate_frame_plans(p)
    if issues:
        print(json.dumps({'valid':False,'frame_plan_issues':[issue.as_dict() for issue in issues]},indent=2)); return 1
    print(f'valid {p.package_version}: {p.episode_id}; {len(p.shots)} shots')

def _storyboard(args):
    p=load_package(args.package)
    if args.generate: assert_generation_preflight(p)
    if args.refresh_model_candidates:
        if not args.generate or args.provider != 'fal' or not args.image_edit_model:
            raise ValueError('--refresh-model-candidates requires --generate --provider fal and --image-edit-model')
        if args.auto_approve:
            raise ValueError('--refresh-model-candidates cannot auto-approve new images')
        without_refs = [
            shot.shot_id for shot in p.shots
            if shot.shot_type != "finished_clip" and not shot.frame_plan.chain_from_shot_id and not shot.reference_asset_ids
        ]
        if without_refs:
            raise ValueError(
                'Selected image edit model requires canonical references for all '
                'non-inherited shots: ' + ', '.join(without_refs)
            )
    if args.image_edit_model and args.provider != 'fal':
        raise ValueError('--image-edit-model requires --provider fal')
    sink=TelemetrySink(args.telemetry)
    manifest=args.asset_manifest; asset_root=args.asset_root
    if args.generate and not manifest and not asset_root:
        manifest,asset_root=discover_asset_sources(args.package)
    if args.generate and manifest and asset_root:
        bound=bind_missing_references(p,manifest_path=manifest,asset_root=asset_root)
        if bound:
            save_json(args.package,p)
            print(f'bound {len(bound)} missing reference asset(s)')
    if args.max_retries < 0:
        raise ValueError('--max-retries must be non-negative')
    if args.generate:
        animator=AnimatorService(_provider(args.provider,_media_output_dir(args,p),progress=print,client_timeout_seconds=args.provider_timeout,poll_interval_seconds=args.provider_poll_interval,image_edit_model=args.image_edit_model),sink)
        verification_report={} if args.verify else None
        generated=_run_with_failure_checkpoint(
            args.package,p,
            lambda: generate_boundary_candidates(
                p,animator,
                refresh_model=animator.provider.image_edit_model if args.refresh_model_candidates else None,
                on_frame_complete=lambda package,shot,role,assets: save_json(args.package,package),
                progress=print,
                verify=args.verify,
                max_retries=args.max_retries,
                vision_model=args.vision_model,
                verification_report=verification_report,
            ),
        )
        print(f'generated {len(generated)} boundary-frame candidate(s)')
        if args.verify and verification_report:
            outcomes=[entry for roles in verification_report.values() for entry in roles.values()]
            passed=sum(1 for entry in outcomes if entry.get('passed'))
            print(f'verified {passed}/{len(outcomes)} boundary frame(s)')
    if args.auto_approve:
        approved=0
        for shot in p.shots:
            if shot.shot_type == "finished_clip":
                continue
            if not shot.frame_plan.chain_from_shot_id and not shot.approved_start_frame_asset_id and shot.start_frame_asset_ids:
                approve_asset(p,shot.shot_id,'start_frame',shot.start_frame_asset_ids[-1],sink,note='Batch boundary-frame auto-approval')
                approved += 1
            if not shot.approved_end_frame_asset_id and shot.end_frame_asset_ids:
                approve_asset(p,shot.shot_id,'end_frame',shot.end_frame_asset_ids[-1],sink,note='Batch boundary-frame auto-approval')
                approved += 1
        save_json(args.package,p)
        print(f'approved {approved} boundary frame(s)')
    elif args.generate:
        save_json(args.package,p)
    out=build_storyboard(p,args.out)
    print(out)
    if args.open and not webbrowser.open(out.resolve().as_uri()):
        print(f'could not request a browser open; open {out} manually')
def _export_storyboard(args):
    import subprocess
    p = load_package(args.package)
    refs = {}
    for item in args.git_sha or []:
        if '=' not in item:
            raise ValueError('--git-sha must be repository=commit_sha')
        name, sha = item.split('=', 1)
        if not name or not sha or not all(c in '0123456789abcdef' for c in sha.lower()) or len(sha) != 40:
            raise ValueError('--git-sha must contain a repository label and full 40-character hex SHA')
        refs[name] = sha
    if args.out:
        out = Path(args.out).expanduser()
    else:
        safe_id = ''.join(c if c.isalnum() or c in '-_' else '-' for c in p.episode_id)
        out = Path.home() / 'Downloads' / f'{safe_id}-storyboard-review.zip'
    root = args.asset_root
    manifest = args.asset_manifest
    if not root or not manifest:
        found_manifest, found_root = discover_asset_sources(args.package)
        root = root or found_root
        manifest = manifest or found_manifest
    result = export_storyboard_review(
        p, package_path=args.package, output_path=out,
        asset_root=root, asset_manifest=manifest, telemetry_path=args.telemetry, log_path=args.log, git_shas=refs,
    )
    print(json.dumps(result, indent=2))
    if args.open_dir:
        try:
            subprocess.Popen(['xdg-open', str(out.parent.resolve())],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            print(f'Open output directory manually: {out.parent}')

def _animation_export(args):
    width, height = parse_resolution(args.resolution) or (960, 540)
    print(export_animation_projects(
        args.package, out=args.out, asset_root=args.asset_root, asset_manifest=args.asset_manifest,
        engines=tuple(args.engine or ("godot", "unreal")), motion_path=args.motion,
        art_manifest=args.art_manifest, width=width, height=height, fps=args.fps,
        approved_clip_audio=args.approved_clip_audio, preserve_authored_timing=args.preserve_authored_timing,
        telemetry=TelemetrySink(args.telemetry),
    ))

def _animation_encode(args):
    print(encode_animation_capture(args.project, args.frames or args.movie, args.out, telemetry=TelemetrySink(args.telemetry)))

def _animation_audit(args):
    print(audit_animation_capture(args.project, args.video, args.out, reference_video=args.reference_video))


def _render_import(args):
    p=load_package(args.package)
    out=args.output_dir or _media_output_dir(args,p)
    assets=import_render(p,render_manifest=args.render_manifest,video=args.video,output_dir=out,
                         asset_root=args.asset_root or discover_asset_sources(args.package)[1],
                         shot_ids=args.shot_id,crf=args.crf,telemetry=TelemetrySink(args.telemetry))
    save_json(args.package,p)
    for asset in assets: print(f'{asset.shot_id}\t{asset.asset_id}\t{asset.uri}')


def _generate(args):
    p=load_package(args.package); assert_generation_preflight(p)
    manifest, root = args.asset_manifest, args.asset_root
    if not manifest or not root:
        discovered_manifest, discovered_root = discover_asset_sources(args.package)
        manifest = manifest or discovered_manifest
        root = root or discovered_root
    if manifest and root:
        bound = bind_missing_references(p, manifest_path=manifest, asset_root=root)
        if bound:
            save_json(args.package, p)
            print(f'bound {len(bound)} reference asset(s) to local canonical media')
    shot = p.find_shot(args.shot_id)
    for asset_id in shot.reference_asset_ids:
        uri = p.find_asset(asset_id).uri
        if uri.startswith('asset://') or (not uri.startswith(('https://', 'http://', 'data:')) and not Path(uri).is_file()):
            raise ValueError(
                f'Cannot generate {shot.shot_id!r}: reference {asset_id!r} has no readable local media '
                f'({uri!r}). Supply --asset-manifest and --asset-root.'
            )
    service=AnimatorService(_provider(args.provider,_media_output_dir(args,p),progress=print,client_timeout_seconds=args.provider_timeout,poll_interval_seconds=args.provider_poll_interval),TelemetrySink(args.telemetry))
    assets=_run_with_failure_checkpoint(args.package,p,lambda: service.generate(p,args.shot_id,role=args.role))
    if getattr(args,'qa',False) and args.role=='video' and assets:
        qa_model=getattr(args,'qa_model',None) or DEFAULT_CLIP_QA_MODEL
        max_retries=max(0,int(getattr(args,'qa_max_retries',0) or 0))
        qa_result=None
        for attempt in range(max_retries+1):
            clip_asset=assets[-1]
            qa_result=evaluate_generated_clip(p,shot,clip_asset.uri,model=qa_model)
            record_clip_qa_result(p,args.shot_id,clip_asset.asset_id,qa_result)
            if not qa_result['flagged'] or attempt>=max_retries:
                break
            assets=_run_with_failure_checkpoint(args.package,p,lambda: service.generate(p,args.shot_id,role='video'))
        save_json(args.package,p)
        print(json.dumps({
            'assets':[a.model_dump(mode='json') for a in assets],
            'clip_qa':{
                'asset_id':assets[-1].asset_id,
                'passed':qa_result['passed'],
                'flagged':qa_result['flagged'],
                'flagged_criteria':qa_result['flagged_criteria'],
                'summary':qa_result['summary'],
                'evaluator_model':qa_result['evaluator_model'],
            },
        },indent=2))
        return
    save_json(args.package,p); print(json.dumps([a.model_dump(mode='json') for a in assets],indent=2))
def _approve(args):
    p=load_package(args.package); approve_asset(p,args.shot_id,args.kind,args.asset_id,TelemetrySink(args.telemetry),note=args.note,tags=args.tag,scores=_scores(args.score)); save_json(args.package,p); print(args.asset_id)
def _reject(args):
    p=load_package(args.package); reject_asset(p,args.shot_id,args.asset_id,TelemetrySink(args.telemetry),reason=args.reason,tags=args.tag,scores=_scores(args.score)); save_json(args.package,p); print(args.asset_id)
def _plan(args): print(json.dumps([w.__dict__ for w in plan_work(load_package(args.package))],indent=2))
def _qa_clips(args):
    p=load_package(args.package)
    report=qa_package_clips(p,shot_ids=args.shot_id,model=args.model,record_in_package=args.write_package)
    if args.write_package:
        save_json(args.package,p)
    if args.out:
        out_path=Path(args.out)
        out_path.parent.mkdir(parents=True,exist_ok=True)
        out_path.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2))
def _auto(args):
    p=load_package(args.package); assert_generation_preflight(p); sink=TelemetrySink(args.telemetry); animator=AnimatorService(_provider(args.provider,_media_output_dir(args,p)),sink)
    director=DirectorService(animator,telemetry=sink)
    policy=AutonomyPolicy(auto_approve_frames=args.auto_approve_frames,auto_approve_clips=args.auto_approve_clips,allow_generated_video=args.allow_video,max_actions=args.max_actions,qa_clips=getattr(args,'qa',False),qa_strict=getattr(args,'qa_strict',False),qa_model=getattr(args,'qa_model',None),qa_max_retries=getattr(args,'qa_max_retries',0))
    result=_run_with_failure_checkpoint(args.package,p,lambda: director.run_until_blocked(p,policy)); save_json(args.package,p); print(json.dumps({'status':result.status,'actions_completed':result.actions_completed,'next_work':result.next_work.__dict__ if result.next_work else None},indent=2))
def _edit_plan(args): print(write_edit_plan(load_package(args.package),args.out))
def _load_finishing(args, package=None):
    path=args.finishing_profile or discover_finishing_profile(args.package)
    if path:
        return load_finishing_profile(path)
    return finishing_profile_from_package(package, args.package) if package is not None else None
def _music_args(parser):
    parser.add_argument('--finishing-profile',help='show-owned finishing YAML; auto-discovered as show/finishing.yaml when omitted')
    parser.add_argument('--music-mode',choices=['video','style','custom','none'],default=None,help='music strategy; profile default is used when omitted')
    parser.add_argument('--music-prompt',help='exact prompt for --music-mode custom')
    parser.add_argument('--music-direction',help='optional episode direction appended to the show style prompt')
    parser.add_argument('--prompt-influence',type=float,default=None,help='Sonilo prompt influence override')
    parser.add_argument('--music-level',type=float,default=None,help='music gain before deterministic mix')
    parser.add_argument('--music-out',help='path for the generated music stem')
    parser.add_argument('--provider-timeout',type=float,default=None,help='maximum seconds to wait for the Sonilo request')
    parser.add_argument('--provider-poll-interval',type=float,default=5.0,help='seconds between Sonilo status updates')
def _narrate(args):
    from fcntl import LOCK_EX, flock

    path = Path(args.package).resolve()
    with path.with_name(f".{path.name}.narration.lock").open("a") as lock:
        flock(lock, LOCK_EX)
        package = load_package(path)
        sink = TelemetrySink(args.telemetry)
        with TemporaryDirectory(prefix=".narration-", dir=path.parent) as temp:
            checkpoint = Path(temp) / path.name

            def save():
                save_json(checkpoint, package)
                checkpoint.chmod(path.stat().st_mode & 0o777)
                checkpoint.replace(path)

            if args.approve or args.reject:
                asset = review_take(package, args.approve or args.reject, approve=bool(args.approve), package_path=path)
                save()
                sink.emit(
                    "narration.take_reviewed", production_id=package.production_id,
                    episode_id=package.episode_id, show_id=package.show_id,
                    asset_id=asset.asset_id, line_id=asset.metadata["line_id"], status=asset.status,
                )
                print(json.dumps({"asset_id": asset.asset_id, "status": asset.status}))
                return
            lines = [line for line in package.narration if not args.line_id or line.line_id == args.line_id]
            if not lines:
                raise ValueError(f"no narration lines found in {path}")
            if args.sample_wav and len(lines) != 1:
                raise ValueError("--sample-wav requires a single narration line; select it with --line-id")
            sample = Path(args.sample_wav) if args.sample_wav else None
            for line in lines:
                asset, reused = acquire_take(
                    package, line, package_path=path,
                    output_dir=Path(args.output_dir) if args.output_dir else path.parent / "narration",
                    provider=args.provider, confirm_paid=args.confirm_paid, sample_wav=sample, telemetry=sink,
                )
                if not reused:
                    save()
                print(json.dumps({
                    "line_id": line.line_id, "asset_id": asset.asset_id, "status": asset.status,
                    "duration_seconds": asset.metadata["duration_seconds"], "uri": asset.uri, "reused": reused,
                }))


def _render(args):
    p=load_package(args.package); out=args.out or _media_output_dir(args,p).parent/'masters'/'episode.mp4'; sink=TelemetrySink(args.telemetry)
    profile=_load_finishing(args, p)
    if profile is None:
        if args.music_mode not in (None,'none') or args.music_prompt or args.music_direction:
            raise ValueError('music finishing requires --finishing-profile or a discoverable show/finishing.yaml')
        if not (p.narration or p.audio_master or args.music_wav):
            print(render(p,out,ffmpeg=args.ffmpeg,telemetry=sink,resolution=args.resolution,normalize_audio=not args.no_normalize_audio)); return
        profile = FinishingProfile(Path(args.package), "package", None, None)
    if args.music_wav and (args.music_mode not in (None, "none") or args.music_prompt or args.music_direction):
        raise ValueError("--music-wav supplies the score and cannot be combined with music generation")
    print(finish_episode(
        p,package_path=args.package,output=out,profile=profile,manifest_path=args.asset_manifest,asset_root=args.asset_root,
        music_wav=Path(args.music_wav).expanduser().resolve() if args.music_wav else None,
        ffmpeg=args.ffmpeg,telemetry=sink,music_mode=args.music_mode,music_prompt=args.music_prompt,
        music_direction=args.music_direction,prompt_influence=args.prompt_influence,music_level=args.music_level,
        resolution=args.resolution,picture_lock_output=args.picture_lock_out,music_output=args.music_out,progress=print,
        client_timeout_seconds=args.provider_timeout,poll_interval_seconds=args.provider_poll_interval,
        normalize_audio=not args.no_normalize_audio,
    ))
def _score_music(args):
    p=load_package(args.package)
    profile=_load_finishing(args, p)
    if profile is None:
        raise ValueError('score-music requires --finishing-profile or a discoverable show/finishing.yaml')
    print(score_video(
        args.video,args.out,profile=profile,music_mode=args.music_mode,music_prompt=args.music_prompt,
        music_direction=args.music_direction,prompt_influence=args.prompt_influence,music_level=args.music_level,
        music_output=args.music_out,ffmpeg=args.ffmpeg,telemetry=TelemetrySink(args.telemetry),progress=print,
        client_timeout_seconds=args.provider_timeout,poll_interval_seconds=args.provider_poll_interval,
    ))
def _short_plan(args): print(write_short_edit_plan(load_package(args.package),args.short_id,args.out))
def _render_short(args):
    p=load_package(args.package); out=args.out or _media_output_dir(args,p).parent/'masters'/f'{args.short_id}.mp4'
    print(render_short(p,args.short_id,out,ffmpeg=args.ffmpeg,width=args.width,height=args.height,fps=args.fps,telemetry=TelemetrySink(args.telemetry)))
def _boundaries(args):
    p=load_package(args.package); first,last=extract_boundary_frames(p,args.shot_id,args.asset_id,output_dir=args.out_dir,ffmpeg=args.ffmpeg,telemetry=TelemetrySink(args.telemetry)); save_json(args.package,p); print(json.dumps({'first':first.asset_id,'last':last.asset_id},indent=2))
def _timeline(args):
    timeline=timeline_from_episode_package(load_package(args.package),rate=args.rate,require_approved_media=args.require_media); print(save_timeline(timeline,args.out))
def _render_mlt(args):
    timeline=timeline_from_episode_package(load_package(args.package),rate=args.rate,require_approved_media=True); print(render_timeline(timeline,args.out,profile_name=args.profile))
def _backup_r2(args):
    print(json.dumps(backup_media(args.manifest,args.asset_root,args.receipt),indent=2))
def _publish_r2(args):
    print(json.dumps(publish_release(args.release,args.asset_root,args.receipt),indent=2))
def _show_shot(args): print(load_package(args.package).find_shot(args.shot_id).model_dump_json(indent=2))
def _set_prompt(args):
    p=load_package(args.package); set_prompt(p,args.shot_id,args.role,args.text); save_json(args.package,p); print(args.shot_id)
def _set_frame(args):
    p=load_package(args.package); set_frame_plan(p,args.shot_id,args.mode,chain_from_shot_id=args.chain_from,start_asset_id=args.start_asset_id,end_asset_id=args.end_asset_id); save_json(args.package,p); print(args.shot_id)
def _inherit_start(args):
    p=load_package(args.package); asset_id=bind_inherited_start_frame(p,args.shot_id); save_json(args.package,p); print(asset_id)
def _asset_add(args):
    p=load_package(args.package); asset=register_asset(p,asset_id=args.asset_id,uri=args.uri,kind=args.kind,status=args.status,authority=args.authority); save_json(args.package,p); print(asset.asset_id)
def _asset_list(args):
    p=load_package(args.package); print(json.dumps([a.model_dump(mode='json') for a in p.assets],indent=2))
def _reference(args):
    p=load_package(args.package); (add_reference if args.action=='add' else remove_reference)(p,args.shot_id,args.asset_id); save_json(args.package,p); print(args.shot_id)
def _review_args(parser,*,rejection=False):
    parser.add_argument('--tag',action='append'); parser.add_argument('--score',action='append'); parser.add_argument('--reason' if rejection else '--note')

def _resolution_arg(value):
    try:
        parse_resolution(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc
    return value

def build_parser():
    p=argparse.ArgumentParser(prog='forge-studios'); sub=p.add_subparsers(dest='cmd',required=True)
    k=sub.add_parser('keys'); ks=k.add_subparsers(dest='action',required=True); st=ks.add_parser('set'); st.add_argument('name'); st.add_argument('value',nargs='?'); ks.add_parser('list'); k.set_defaults(func=_keys)
    v=sub.add_parser('validate'); v.add_argument('path'); v.set_defaults(func=_package)
    sb=sub.add_parser('storyboard'); sb.add_argument('--package',required=True); sb.add_argument('--out',required=True); sb.add_argument('--generate',action='store_true',help='generate missing start/end boundary-frame candidate pairs before assembling HTML'); sb.add_argument('--auto-approve',action='store_true',help='approve generated boundary frames after the pair is created (off by default for human review)'); sb.add_argument('--asset-manifest',help='asset manifest used to bind missing canonical/reusable references'); sb.add_argument('--asset-root',help='root directory for manifest storage keys'); sb.add_argument('--provider',choices=['mock','fal'],default='mock'); sb.add_argument('--image-edit-model',help='explicit Fal image editing model, without changing other profiles'); sb.add_argument('--refresh-model-candidates',action='store_true',help='regenerate existing mismatched-model boundary candidates; resume by reusing matching local candidates'); sb.add_argument('--output-dir'); sb.add_argument('--telemetry',default='.agenticforge/telemetry.jsonl'); sb.add_argument('--provider-timeout',type=float,default=None,help='maximum seconds to wait for one provider request (default: 300 or FAL_CLIENT_TIMEOUT_SECONDS)'); sb.add_argument('--provider-poll-interval',type=float,default=None,help='seconds between provider status updates (default: 5 or FAL_POLL_INTERVAL_SECONDS)'); sb.add_argument('--verify',action='store_true',help='evaluate newly generated boundary frames with the VLM evaluator and retry failures'); sb.add_argument('--max-retries',type=int,default=1,help='maximum retry regenerations per frame when --verify fails (default: 1)'); sb.add_argument('--vision-model',default=None,help='optional VLM model override for --verify'); sb.add_argument('--open',action='store_true',help='open the generated boundary-frame storyboard HTML in the system browser'); sb.set_defaults(func=_storyboard)
    review=sub.add_parser('storyboard-export',help='package existing storyboard images, references, metadata and diagnostics for offline review (no generation)')
    review.add_argument('--package',required=True)
    review.add_argument('--out',help='output ZIP; defaults to ~/Downloads/<episode>-storyboard-review.zip')
    review.add_argument('--asset-root',help='local root of canonical media storage keys')
    review.add_argument('--asset-manifest',help='authoritative manifest for reference storage keys')
    review.add_argument('--telemetry',default='.agenticforge/telemetry.jsonl')
    review.add_argument('--log',help='optional foreground execution log (redacted in archive)')
    review.add_argument('--git-sha',action='append',help='repository=full_commit_sha (repeatable)')
    review.add_argument('--open-dir',action='store_true',help='open ZIP directory in the desktop file browser')
    review.set_defaults(func=_export_storyboard)
    animation = sub.add_parser("animation-export", help="bundle approved episode art into portable Godot and Unreal projects")
    animation.add_argument("--package", required=True)
    animation.add_argument("--asset-manifest", required=True)
    animation.add_argument("--asset-root", required=True)
    animation.add_argument("--out", required=True)
    animation.add_argument("--engine", choices=["godot", "unreal"], action="append", help="repeatable, default is both engines")
    animation.add_argument("--motion", help="authored JSON motion sheet")
    animation.add_argument("--art-manifest", help="asset manifest for additional animation layers")
    animation.add_argument("--resolution", default="960x540", type=_resolution_arg)
    animation.add_argument("--fps", type=int, default=24)
    animation.add_argument("--approved-clip-audio", action="store_true", help="use the audio and timing of each approved clip")
    animation.add_argument("--preserve-authored-timing", action="store_true",
                           help="keep package shot durations and fit approved clip audio to each shot")
    animation.add_argument("--telemetry", default=".agenticforge/telemetry.jsonl")
    animation.set_defaults(func=_animation_export)
    encode = sub.add_parser("animation-encode", help="encode an engine capture with the bundle's optional soundtrack")
    encode.add_argument("--project", required=True)
    capture = encode.add_mutually_exclusive_group(required=True)
    capture.add_argument("--frames", help="directory containing frame00000000.png onward")
    capture.add_argument("--movie", help="native Godot Movie Maker AVI capture")
    encode.add_argument("--out", required=True)
    encode.add_argument("--telemetry", default=".agenticforge/telemetry.jsonl")
    encode.set_defaults(func=_animation_encode)
    audit = sub.add_parser("animation-audit", help="check native capture timing and compare sampled shot frames")
    audit.add_argument("--project", required=True)
    audit.add_argument("--video", required=True)
    audit.add_argument("--reference-video", help="optional capture of the same animation from another engine")
    audit.add_argument("--out", required=True)
    audit.set_defaults(func=_animation_audit)
    ri = sub.add_parser("render-import", help="split an offline episode render into per-shot clip candidates")
    ri.add_argument("--package", required=True)
    ri.add_argument("--render-manifest", required=True, help="Blender <name>.render.json or engine animation.json")
    ri.add_argument("--video", required=True, help="encoded whole-episode render matching the manifest")
    ri.add_argument("--asset-root", help="forge-assets root; candidates go under its episode candidates directory")
    ri.add_argument("--output-dir", help="explicit candidate directory")
    ri.add_argument("--shot-id", action="append", help="repeatable; default imports every rendered shot")
    ri.add_argument("--crf", type=int, default=16)
    ri.add_argument("--telemetry", default=".agenticforge/telemetry.jsonl")
    ri.set_defaults(func=_render_import)
    g=sub.add_parser('generate'); g.add_argument('--package',required=True); g.add_argument('--shot-id',required=True); g.add_argument('--role',choices=['start_frame','end_frame','video'],default='start_frame'); g.add_argument('--provider',choices=['mock','fal'],default='mock'); g.add_argument('--output-dir'); g.add_argument('--asset-manifest'); g.add_argument('--asset-root'); g.add_argument('--telemetry',default='.agenticforge/telemetry.jsonl'); g.add_argument('--provider-timeout',type=float,default=None); g.add_argument('--provider-poll-interval',type=float,default=None); g.add_argument('--qa',action='store_true',help='run optional multimodal clip QA when role=video'); g.add_argument('--qa-model',default=None,help='explicit clip QA model override'); g.add_argument('--qa-max-retries',type=int,default=0,help='retry clip generation up to N times when QA flags a clip'); g.set_defaults(func=_generate)
    a=sub.add_parser('approve'); a.add_argument('--package',required=True); a.add_argument('--shot-id',required=True); a.add_argument('--kind',choices=['start_frame','end_frame','clip'],required=True); a.add_argument('--asset-id',required=True); a.add_argument('--telemetry',default='.agenticforge/telemetry.jsonl'); _review_args(a); a.set_defaults(func=_approve)
    rj=sub.add_parser('reject'); rj.add_argument('--package',required=True); rj.add_argument('--shot-id',required=True); rj.add_argument('--asset-id',required=True); rj.add_argument('--telemetry',default='.agenticforge/telemetry.jsonl'); _review_args(rj,rejection=True); rj.set_defaults(func=_reject)
    d=sub.add_parser('plan'); d.add_argument('--package',required=True); d.set_defaults(func=_plan)
    au=sub.add_parser('auto'); au.add_argument('--package',required=True); au.add_argument('--provider',choices=['mock','fal'],default='mock'); au.add_argument('--output-dir'); au.add_argument('--asset-root'); au.add_argument('--telemetry',default='.agenticforge/telemetry.jsonl'); au.add_argument('--auto-approve-frames',action='store_true'); au.add_argument('--auto-approve-clips',action='store_true'); au.add_argument('--allow-video',action='store_true'); au.add_argument('--max-actions',type=int,default=100); au.add_argument('--qa',action='store_true',help='run optional inline clip QA after video generation'); au.add_argument('--qa-strict',action='store_true',help='hold QA-flagged clips at review_clip instead of auto-approving'); au.add_argument('--qa-model',default=None,help='explicit clip QA model override'); au.add_argument('--qa-max-retries',type=int,default=0,help='retry clip generation up to N times when QA flags a clip'); au.set_defaults(func=_auto)
    qc=sub.add_parser('qa-clips'); qc.add_argument('--package',required=True); qc.add_argument('--shot-id',action='append',help='optional shot ID filter (repeatable)'); qc.add_argument('--model',default=DEFAULT_CLIP_QA_MODEL,help=f'multimodal clip QA model (default: {DEFAULT_CLIP_QA_MODEL})'); qc.add_argument('--out',help='optional JSON report output path'); qc.add_argument('--write-package',action='store_true',help='persist clip_qa flags back into package.json'); qc.set_defaults(func=_qa_clips)
    ep=sub.add_parser('edit-plan'); ep.add_argument('--package',required=True); ep.add_argument('--out',required=True); ep.set_defaults(func=_edit_plan)
    nn = sub.add_parser("narrate", help="generate or review measured narration WAV takes")
    nn.add_argument("--package", required=True)
    nn.add_argument("--line-id")
    nn.add_argument("--provider", choices=["mock", "runtime", "sample"], default="mock")
    nn.add_argument("--sample-wav")
    nn.add_argument("--confirm-paid", action="store_true")
    nn.add_argument("--output-dir")
    nn.add_argument("--telemetry", default=".agenticforge/telemetry.jsonl")
    review_take_args = nn.add_mutually_exclusive_group()
    review_take_args.add_argument("--approve", metavar="ASSET_ID")
    review_take_args.add_argument("--reject", metavar="ASSET_ID")
    nn.set_defaults(func=_narrate)
    rr=sub.add_parser('render'); rr.add_argument('--package',required=True); rr.add_argument('--asset-manifest'); rr.add_argument('--asset-root'); rr.add_argument('--out'); rr.add_argument('--picture-lock-out'); rr.add_argument('--resolution',default='auto',type=_resolution_arg,help='auto: first video resolution; or WIDTHxHEIGHT to upscale/downscale with aspect-preserving padding'); rr.add_argument('--ffmpeg',default='ffmpeg'); rr.add_argument('--telemetry',default='.agenticforge/telemetry.jsonl'); rr.add_argument('--no-normalize-audio',action='store_true',help='keep raw per-clip audio loudness without EBU R128 normalization'); _music_args(rr); rr.add_argument('--music-wav',help='finished local WAV score'); rr.set_defaults(func=_render)
    sm=sub.add_parser('score-music'); sm.add_argument('--package',required=True); sm.add_argument('--video',required=True); sm.add_argument('--out',required=True); sm.add_argument('--ffmpeg',default='ffmpeg'); sm.add_argument('--telemetry',default='.agenticforge/telemetry.jsonl'); _music_args(sm); sm.set_defaults(func=_score_music)
    sep=sub.add_parser('short-edit-plan'); sep.add_argument('--package',required=True); sep.add_argument('--short-id',required=True); sep.add_argument('--out',required=True); sep.set_defaults(func=_short_plan)
    rs=sub.add_parser('render-short'); rs.add_argument('--package',required=True); rs.add_argument('--asset-root'); rs.add_argument('--short-id',required=True); rs.add_argument('--out'); rs.add_argument('--ffmpeg',default='ffmpeg'); rs.add_argument('--width',type=int,default=1080); rs.add_argument('--height',type=int,default=1920); rs.add_argument('--fps',type=int,default=30); rs.add_argument('--telemetry',default='.agenticforge/telemetry.jsonl'); rs.set_defaults(func=_render_short)
    bd=sub.add_parser('extract-boundaries'); bd.add_argument('--package',required=True); bd.add_argument('--shot-id',required=True); bd.add_argument('--asset-id',required=True); bd.add_argument('--out-dir',required=True); bd.add_argument('--ffmpeg',default='ffmpeg'); bd.add_argument('--telemetry',default='.agenticforge/telemetry.jsonl'); bd.set_defaults(func=_boundaries)
    tl=sub.add_parser('timeline'); tl.add_argument('--package',required=True); tl.add_argument('--out',required=True); tl.add_argument('--rate',type=float,default=30); tl.add_argument('--require-media',action='store_true'); tl.set_defaults(func=_timeline)
    rm=sub.add_parser('render-mlt'); rm.add_argument('--package',required=True); rm.add_argument('--out',required=True); rm.add_argument('--rate',type=float,default=30); rm.add_argument('--profile',default='atsc_1080p_30'); rm.set_defaults(func=_render_mlt)
    backup=sub.add_parser('backup-r2'); backup.add_argument('--manifest',required=True); backup.add_argument('--asset-root',required=True); backup.add_argument('--receipt',required=True); backup.set_defaults(func=_backup_r2)
    publish=sub.add_parser('publish-r2'); publish.add_argument('--release',required=True); publish.add_argument('--asset-root',required=True); publish.add_argument('--receipt',required=True); publish.set_defaults(func=_publish_r2)
    ss=sub.add_parser('show-shot'); ss.add_argument('--package',required=True); ss.add_argument('--shot-id',required=True); ss.set_defaults(func=_show_shot)
    sp=sub.add_parser('set-prompt'); sp.add_argument('--package',required=True); sp.add_argument('--shot-id',required=True); sp.add_argument('--role',choices=['start_frame','end_frame','video'],required=True); sp.add_argument('--text',required=True); sp.set_defaults(func=_set_prompt)
    sf=sub.add_parser('set-frame-plan'); sf.add_argument('--package',required=True); sf.add_argument('--shot-id',required=True); sf.add_argument('--mode',choices=['start_only','start_and_end'],required=True); sf.add_argument('--chain-from'); sf.add_argument('--start-asset-id'); sf.add_argument('--end-asset-id'); sf.set_defaults(func=_set_frame)
    inherit=sub.add_parser('inherit-start'); inherit.add_argument('--package',required=True); inherit.add_argument('--shot-id',required=True); inherit.set_defaults(func=_inherit_start)
    aa=sub.add_parser('asset-add'); aa.add_argument('--package',required=True); aa.add_argument('--asset-id',required=True); aa.add_argument('--uri',required=True); aa.add_argument('--kind',default='reference_image'); aa.add_argument('--status',default='canon'); aa.add_argument('--authority',default='locked'); aa.set_defaults(func=_asset_add)
    al=sub.add_parser('asset-list'); al.add_argument('--package',required=True); al.set_defaults(func=_asset_list)
    rf=sub.add_parser('reference'); rf.add_argument('action',choices=['add','remove']); rf.add_argument('--package',required=True); rf.add_argument('--shot-id',required=True); rf.add_argument('--asset-id',required=True); rf.set_defaults(func=_reference)
    return p

def main(argv=None):
    args=build_parser().parse_args(argv); return args.func(args) or 0
if __name__=='__main__': raise SystemExit(main())
