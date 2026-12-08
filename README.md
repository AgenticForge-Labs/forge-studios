# Forge Studios

## Current production priorities and company boundary (2026-11-04)

Forge Studios is the **deterministic media-production executor** for the
current shots-only `EpisodePackage` compiled by Forge Worlds. Director,
Animator and Filmmaker work on approved creative intent; they do not
invent story canon, run the company Executive or act as a general agent
scheduler. Existing provider-transport/evidence integrations with Platform
do not move semantic ownership to Platform.

The nearest independently testable milestone is a complete, reviewed Forge
Born episode/storyboard sequence with source-linked assets, candidate
history, exact approvals, trace/cost evidence, reproducible export and
explicit release. [Studios PR #31](https://github.com/AgenticForge-Labs/forge-studios/pull/31)
contains a large storyboard review/export/paid-smoke branch: validate there
with real approved assets and guarded paid-generation settings before
merging. Older shots-only PR #29 was intentionally closed because current
`main` already carries the newer package contract. No historical
`scenes[]` or `beats[]` authority is to be restored.

Company ContextForge/Business Engine, Shopify and social campaign execution
remain **Platform/Business Engine** work. Creative may receive a reviewed
campaign brief, but neither publication nor paid advertising is implicitly
authorized by generating media. Physical shoots use Puppeteer's semantic
performance boundary and device SDK safety rules.

See [organization activation roadmap](https://github.com/AgenticForge-Labs/agenticforge-platform/blob/main/docs/company-activation-roadmap-2026-11.md)
and [authority model](https://github.com/AgenticForge-Labs/agenticforge-platform/blob/main/docs/company-control-and-delegation.md).
This is a documentation reconciliation, not acceptance of any live provider,
released episode or physical stage.

Forge Studios is the deterministic media-execution runtime for AgenticForge. It consumes
one current, unversioned `EpisodePackage` from Forge Worlds (or an equivalent
hand-authored producer) and executes its ordered generated-video shots without rewriting
story intent.

## Current package boundary

```text
EpisodePackage
├── shots[]
└── assets[]
```

The package marker is:

```text
package_version = "episode_package"
```

There is no supported `scenes[]` package hierarchy and no compatibility path for
numbered EpisodePackage generations. Old generated packages should be regenerated
upstream.

Director uses `package.shots` as the master narrative/production order. Storyboard
HTML, work plans, timelines, and edit plans are derived projections, not alternate
sources of truth.

## Components

- **Director** determines what execution work is needed next.
- **Animator** creates start/end frame candidates and generated video using provider
  adapters.
- **Filmmaker** assembles approved media deterministically.
- **Telemetry** records attempts, provenance, review decisions, latency, and cost when
  available.

Forge Studios does not choose an LLM, invent canon, add story events, or repair creative
intent.

## Shared evidence and research lineage

Studios always writes its complete local JSONL telemetry. If
`PLATFORM_DATABASE_URL` (an `evidence_writer` login) and `PLATFORM_ORGANIZATION_ID` are
configured, it also mirrors those authoritative production events directly into
AgenticForge Platform Postgres. Central events retain production/episode/
shot/attempt/asset lineage but replace repeated prompt bodies with SHA-256-addressed
evidence references.

fal image/video calls and episode-finishing Sonilo calls carry the same production trace
through AI Runtime. Runtime therefore records provider execution facts while Studios
continues to own the deterministic media request and production outcome.

Evidence mirroring is best-effort and is not a production gate. Default Platform rights
permit internal research while training/redistribution/resale remain review-required
until explicitly approved.

## Install

```bash
python -m pip install -e '.[dev]'
python -m pip install -e '.[timeline,dev]'
python -m pip install -e '.[full,dev]'
```

## Validate and inspect

Forge Studios accepts ordinary frame prose and the Forge Worlds
`REFERENCE AND GENERATION INSTRUCTIONS` / `SHOT SPECIFICATION (JSON)` /
`IMAGE PROMPT` envelope. It rejects malformed structured data and invalid
nested pose/staging field types, but **does not** interpret English action
words, quoted text, or start/end prompt similarity as hard failures. Those
semantic concerns belong to Forge Worlds evaluation and human media review.
All original prompt text is sent unchanged to the image provider.


```bash
forge-studios validate episode-package.json
forge-studios plan --package episode-package.json
forge-studios show-shot --package episode-package.json --shot-id <shot_id>
```

The public shot contains the authored production intent: shot/site IDs, references,
reference-use instructions, frame policy, static boundary prompt(s), video prompt,
visual constraints, and media lifecycle bindings.

## Storyboard and media generation

Generate boundary candidates and a review page:

```bash
forge-studios storyboard   --package episode-package.json   --out storyboard.html   --generate   --provider fal   --mode cheap
```

The current default Worlds workflow is `start_only`: one static start frame grounds
the shot and the video prompt carries the full audiovisual performance. A shot may use
`start_and_end` when an explicit destination frame is useful. Incoming continuity is
separate: `inherits_start_from_shot_id` reuses the immediate predecessor's exact approved
end frame as this shot's start. The inheriting shot may still be `start_only` when its
own destination should remain unconstrained.

Shots may also carry upstream `cinematic_choices` vocabulary selections for human review
and provenance. Studios does not reinterpret those semantic choices; it executes their
compiled frame-plan and prompts.

Generate and approve production assets before expensive video. Generated media goes directly under the sibling `forge-assets/forge-born/episodes/<episode-id>/<run-id>/candidates/` when the package is stored in Forge Born; `--asset-root` or `--output-dir` can select another local destination. Final renders default to that run's `masters/` directory, and `--out` can override it:

```bash
forge-studios generate --package episode-package.json --shot-id <shot> --role start_frame --provider fal
forge-studios approve --package episode-package.json --shot-id <shot> --kind start_frame --asset-id <asset>
forge-studios generate --package episode-package.json --shot-id <shot> --role video --provider fal
```

For `start_and_end`, generate/approve the end frame before video as well.

Regeneration appends new attempts/assets; it does not erase candidate history during
active work. Storyboard HTML/review projections and unapproved candidate frames/clips are
draft review evidence, not accepted production. They may be kept locally while useful
and are not required for private R2 backup. Once a frame/clip is explicitly approved
into the production package, it becomes accepted production media and is backup-required.

## Portable storyboard ZIP review

After generating frame candidates, use `forge-studios storyboard-export` to
create a self-contained ZIP with the current package review projection, full
resolution images, canonical references, offline HTML, labeled contact sheet,
per-shot prompts, checksums, available provenance, and missing-image diagnostics.
The export does not generate or approve media. See
[`docs/STORYBOARD_REVIEW_EXPORT.md`](docs/STORYBOARD_REVIEW_EXPORT.md) for
the one-frame smoke test, safeguarded foreground batch runner, and `~/Downloads`
handoff.

### Production storyboard GPT Image 2 refresh

The **global normal** mode now uses GPT Image 2 through Fal for both
text-to-image (`openai/gpt-image-2`) and reference-conditioned image
generation (`openai/gpt-image-2/edit`). Each requests one high-quality image.
The normal profile targets 1920×1080; Fal's text-only size constraint rounds
that endpoint to 2048×1152, while reference editing retains the validated
1920×1080 request. Use explicit `cheap` mode for the older FLUX Flash
models. Per-model overrides remain available; video model defaults are unchanged.

The `scripts/run_storyboard_review.sh` foreground runner keeps its
explicit `openai/gpt-image-2/edit` Fal model selection for reproducible
Episode 1 registered still-image generation. Its `full --confirm-paid` mode
invokes the ordinary Studios Animator, refreshes any mismatched prior
candidates, registers new per-shot assets/attempts in the **original
EpisodePackage**, checkpoints after each successful image, and resumes
without repeating matching local GPT results. There is no automatic approval,
video generation, or rewrite of Forge Worlds' authored prompts. See
`docs/STORYBOARD_REVIEW_EXPORT.md`.

### Fal-only model comparisons

Before approving the first storyboard image, run
`scripts/run_image_model_comparison.sh` to compare the same EpisodePackage
prompt and canonical references against Fal-hosted OpenAI GPT Image 2,
Google Nano Banana 2, FLUX.2 Klein 4B, and Qwen Image Edit 2511.
The existing Platform AI Runtime owns provider credentials, and the
comparison's development-runtime guard verifies isolation before sending
metered requests. Comparison results are portable review ZIPs only; nothing
is auto-approved or registered in the production package. See
`docs/STORYBOARD_REVIEW_EXPORT.md`.

## Offline Godot and Unreal animation

`forge-studios animation-export` turns approved episode art and an authored
motion sheet into portable Godot and Unreal Engine projects. Both play the same
2D layers and keyframes. `forge-studios animation-encode` combines a native
capture with an optional reused soundtrack to produce a draft review MP4.
`forge-studios render-import` splits an offline episode render (Blender,
Godot or Unreal) into per-shot clip candidates for the normal approval and
Filmmaker path. See [the engine animation guide](docs/ENGINE_ANIMATION.md).

## Reference semantics

Forge Worlds resolves world/view IDs to stable reference assets before handoff.
`reference_uses` tells Studios how each input should be interpreted. For example, a
supporting site view may be evidence for a distant landmark and must not replace the
primary scene composition.

Studios preserves these instructions when compiling provider requests. It does not infer
a new world view or reinterpret the selected site.

## Progressive autonomy

Manual and agentic execution call the same primitives. Director defaults to conservative
review gates; automated generation and automated approval are separate permissions.
Paid video remains explicitly gated.

```bash
forge-studios auto --package episode-package.json --provider fal
```

### Opt-in Puppeteer behavior-pack execution

`forge_studios.puppeteer_bridge.dispatch_behavior_pack` can hand one resolved
shot to an installed Forge Puppeteer `MCPClient`. This is an explicit Python
API; it is not selected by shot prose or the normal Studios CLI. The caller
must supply the operator-authored MCP server configuration, behavior-pack
manifest path, pack ID, exact `sha256:` pack revision, server name, and take ID.
Puppeteer compiles and revision-checks the pack, then performs its ordinary
capability, readiness, authority, ownership, and catalog preflight. Studios
records the result as a candidate physical-take asset. Install the compatible
`forge-puppeteer[mcp]` package in the same Python environment to enable this
route. If only the base `forge-puppeteer` package is present, dispatch reports
the missing extra and the install command. The repeatable fake-stdio integration
test is `tests/current/test_puppeteer_bridge.py::test_installed_puppeteer_wheel_stdio_handoff_and_stale_pin`;
it requires the installed `forge-puppeteer[mcp]` wheel and its
`forge-puppeteer-mcp` console script on `PATH`, and does not use a Puppeteer
source checkout.
The server command and arguments are passed as structured configuration to
Puppeteer's MCP client; request data cannot supply executable text or a tool.
Use mock-only server profiles for integration checks. Physical execution still
requires the operator's active motion authority and broker approval.

## Provider configuration

Forge Studios uses the shared AgenticForge AI Runtime as its default provider transport.
Start Platform first:

```bash
cd ../agenticforge-platform
make restart
```

Studios defaults to `AI_RUNTIME_URL=http://127.0.0.1:8090` and
`AI_RUNTIME_TOKEN=local-development-token`. The Platform Runtime owns the fal.ai
credential. Studios owns exact provider-field construction, model/profile selection,
prompt fidelity, reference ordering, boundary-media binding, result localization, and
production provenance.

Local approved references and picture-lock videos are sent to Runtime as explicit local
asset inputs; Runtime uploads them to fal.ai and substitutes only those transport
references. Runtime must not rewrite prompts or infer production intent.

`FalProvider` reads `FORGE_STUDIOS_MODE` for the selected generation
profile; its default `normal` profile now uses GPT Image 2 for **both**
text-to-image and reference-conditioned image generation. The single-shot
`generate` and `storyboard` CLI commands do not support `--mode`. The Episode 1 paid storyboard runner uses the explicit
**normal** profile and verifies the running isolated Platform development
runtime/token before generating. The offline export remains free. See
`docs/STORYBOARD_REVIEW_EXPORT.md` for the signed-off one-frame workflow,
failed-auth recovery, and remaining local validation gates.

Never commit Runtime tokens, provider keys, credentials, or local secret files.

## Filmmaker

```bash
forge-studios edit-plan --package episode-package.json --out edit-plan.json
forge-studios render --package episode-package.json --out episode.mp4
forge-studios timeline --package episode-package.json --out episode.otio --require-media
```

`render` preserves `package.shots` order and plays every selected video through to
its end, preserving generated clip audio. Package shot durations do not trim or extend
videos. Edit plans and media-bound timelines use probed video durations as well;
still-image fallbacks retain the package duration as their hold time. Selected media
must be available locally, with FFmpeg and FFprobe installed.

The default `--resolution auto` uses the first selected video's resolution (or the
first image when the edit contains only stills). Mixed sizes are fitted to that
canvas with aspect-preserving padding. End cards use the same canvas. Odd source
dimensions round up to even pixels for H.264. Set an explicit even `WIDTHxHEIGHT`
to upscale or downscale; encoding remains 30 fps H.264 with stereo AAC:

```bash
forge-studios render --package episode-package.json --out episode.mp4 --music-mode none
forge-studios render --package episode-package.json --out episode-1080p.mp4 --resolution 1920x1080 --music-mode none
```

When it can
auto-discover a show-owned `show/finishing.yaml`, it also renders that profile's branded
end card, saves an unscored `episode-picture-lock.mp4`, generates a Sonilo music stem
through fal, and creates the final deterministic audio mix. A show can therefore keep its
logos, score prompt, and mix defaults outside the generic Studios runtime.

The music profile default is normally `style`: send the complete picture-locked video
plus the show's constant style prompt. The same picture lock can be rerun without changing
the edit:

```bash
# Let Sonilo infer the music from the video with no text prompt.
forge-studios score-music --package episode-package.json \
  --video episode-picture-lock.mp4 --out episode-video-only.mp4 --music-mode video

# Reuse the show style and add light episode-level semantic direction.
forge-studios score-music --package episode-package.json \
  --video episode-picture-lock.mp4 --out episode-directed.mp4 --music-mode style \
  --music-direction "The red dragon approaches the rune stone mysteriously; placing the stone becomes wondrous and larger."

# Replace the show style with an exact manual prompt.
forge-studios score-music --package episode-package.json \
  --video episode-picture-lock.mp4 --out episode-custom.mp4 --music-mode custom \
  --music-prompt "..."
```

Use `--music-mode none` on `render` to stop at picture lock without making a paid music
request. Sonilo returns a music stem; Studios, not the provider, remains authoritative for
the final dialogue/ambience + music mix. Timeline/edit outputs remain reproducible
projections of the package and selected approved assets.

For voiceover, approve measured WAV takes with `forge-studios narrate`, then
render with optional finished WAV music, caption sidecars, and a package-level
loudness target. See [Narration and final audio](docs/NARRATION.md).

## Cloudflare storage

Forge Born Git holds the final package and checksummed `media-manifest.json`. Studios
writes frames, clips, and default final renders to the sibling `forge-assets/` tree.
After the final capture, back up every inventoried item marked
`backup_required: true` to private R2. Draft storyboard/candidate media are retained in
the manifest for provenance but skipped:

```bash
forge-studios backup-r2 \
  --manifest ../forge-born/productions/forge-born/EPISODE/RUN/media-manifest.json \
  --asset-root ../forge-assets \
  --receipt ../forge-born/productions/forge-born/EPISODE/RUN/media-backup.json
```

The R2 commands require `pip install 'forge-studios[r2]'` and locally configured
`ASSET_R2_ENDPOINT_URL`, `ASSET_R2_ACCESS_KEY_ID`, and
`ASSET_R2_SECRET_ACCESS_KEY`. Use bucket-scoped credentials; do not commit them.
The backup receipt records both verified uploaded objects and draft items intentionally
skipped because `backup_required` is false. The backup command never deletes or
silently replaces an existing R2 object.

After Worlds creates a reviewed `release.json`, publish only its named website
files and keep the resulting receipt in Forge Born Git:

```bash
forge-studios publish-r2 \
  --release ../forge-born/productions/forge-born/EPISODE/RUN/release.json \
  --asset-root ../forge-assets \
  --receipt ../forge-born/productions/forge-born/EPISODE/RUN/publication.json
```

Public overwrites require the exact key in the release's publication approval.

## Repository boundary

Forge Studios executes approved media packages authored by [Forge Worlds](https://github.com/AgenticForge-Labs/forge-worlds) and works with [Forge Puppeteer](https://github.com/AgenticForge-Labs/forge-puppeteer) for physical-stage performance. Studios owns deterministic media production; Worlds owns story and canon, while Puppeteer and device SDKs own physical execution safety.

See `docs/ARCHITECTURE.md` and `AGENTS.md` for the current rules.

## License

AgenticForge Labs-authored code is licensed under the [Apache License 2.0](LICENSE). Third-party dependencies, datasets, recordings, and other externally sourced materials retain their respective licenses and attribution requirements.
