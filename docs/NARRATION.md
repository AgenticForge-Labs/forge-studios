# Narration and final audio in Forge Studios

Add `narration` to an EpisodePackage and provide the exact words to speak. Each line
uses either an absolute `start_seconds` or a `shot_id` with an optional
`offset_seconds`. The offset starts from the rendered shot boundary, using the
selected clip's actual timing. `gain_db` defaults to 0. Supply `caption` when the
readable spelling differs from the spoken input.

```json
{
  "narration": [
    {
      "line_id": "intro",
      "words": "Meet M C P today.",
      "caption": "Meet MCP today.",
      "shot_id": "opening",
      "offset_seconds": 0.4,
      "gain_db": -1
    }
  ],
  "audio_master": {
    "integrated_lufs": -14,
    "true_peak_dbtp": -1
  }
}
```

The default `model` is `heygen/heygen-voice-1-turbo` and the default `voice`
is `lucian`. OpenRouter's [speech catalog](https://openrouter.ai/api/v1/models?output_modalities=speech)
also lists `lucian` for `heygen/heygen-voice-1`. Studios requests 44.1 kHz mono
PCM for those models and stores it in a WAV container. Other models must support
the Runtime's PCM WAV response format. An optional `speed` is sent at synthesis time
if authored. Render plays the approved take at its recorded speed.

## Acquire and review takes

```bash
forge-studios narrate --package package.json --provider mock
forge-studios narrate --package package.json --approve NARRATION_ASSET_ID
forge-studios narrate --package package.json --reject NARRATION_ASSET_ID
```

`narrate` defaults to the offline mock, which produces a timed tone for edit
tests. It emits one JSON record per line with the asset ID, URI, measured
duration, review status, and whether it reused an existing take. WAVs default
to `narration/` next to the package. Use `--output-dir` to choose another path.
A sample can be registered for one line via
`--line-id intro --provider sample --sample-wav speech.wav`. Samples must be
well-formed PCM WAV files.

For real speech, use `--provider runtime --confirm-paid` with an authorized
AI Runtime connection. Use `--line-id` to request a single line. The Runtime
gets the authored input plus the production, episode, shot when present, take,
and narration line IDs. Studios records the generation ID if Runtime returns it.
The speech response currently omits cost, so Runtime take records use a null cost.

Each take is an asset with its speech settings, text hash, WAV checksum, sample
frames, rate, duration, and review status. Re-running the same request reuses an
unchanged approved or pending take with a valid WAV. Text, model, voice, speed,
source, and any supplied sample hash determine reuse. You can adjust placement,
caption spelling, and mix gain without new synthesis. Approval selects one take
per line and retains the earlier take in the package with status `superseded`.
Reject a pending take to generate another candidate.

## Render and measure

```bash
forge-studios render --package package.json --out ad.mp4 --music-mode none
forge-studios render --package package.json --out ad-scored.mp4 \
  --music-mode none --music-wav score.wav
```

Render reads approved takes from disk, verifies their contents and measured
lengths, and checks for overlap and overruns before mixing. It writes `ad.srt`
and `ad.vtt` beside the MP4, using the approved line's measured start and end.
It uses the selected clip audio as the dialogue and ambience bed.

`--music-wav` supplies a finished score placed at the start of the video, with
unity gain by default. Use `--music-level` to change that gain. Narration lowers
the score by up to 12 dB with a 120 ms lead-in and 300 ms recovery across the
whole picture lock. Set `audio_master.duck_music` to `false` to keep the score
gain independent of narration. This also uses fixed program gain and a short
peak limiter so loudness normalization preserves the music level through gaps
in speech. For a show configured to generate a score, the regular
music settings still apply when a finished WAV is absent. `--music-mode none`
disables score generation.

When you specify narration, a finished WAV, or `audio_master`, Studios uses a
program mix without per-clip normalization. This keeps the finished score
continuous across picture cuts. An `audio_master` target is optional. When set,
Studios normalizes the full mix, measures the encoded delivery track, and
requires loudness within 0.5 LUFS of the target and true peak at or below the
specified ceiling. A silent mix cannot meet an integrated loudness target.
Packages without these options use the existing picture lock and music path.
