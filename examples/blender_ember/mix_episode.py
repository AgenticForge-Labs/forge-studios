"""Make the Awakening review soundtrack with local speech and designed ambience.

Besides the WAV, this writes a lip-sync cue sheet measured from the exact speech
samples that were mixed. ``build_episode.py`` drives Ember's mouth from it, so
mouth timing always matches the audio instead of hand-guessed windows.
"""

import argparse
import hashlib
import json
import math
import random
import subprocess
import tempfile
import wave
from array import array
from itertools import pairwise
from pathlib import Path

RATE = 24000
# Lip-sync channels are stored at a fixed analysis rate and resampled by the
# renderer, so the cue sheet is independent of the video frame rate.
CUE_RATE = 100
# Animated mouths read best when shapes lead the sound slightly.
VISUAL_LEAD_SECONDS = 0.06
LINES = (
    ("awakening", 3.60, "Where am I?"),
    ("awakening", 5.22, "What am I?"),
    ("forge_exploration", 5.10, "What are these shapes?"),
    ("path_question", 1.12, "Where does this path go?"),
    ("final_reaction", 5.50, "What's happening?"),
)
FOOTSTEPS = {
    "jump_down": (1.00, 1.45, 1.90, 2.24, 4.64, 4.80, 5.13),
    "return_to_stones": (.35, .68, .94, 1.24, 1.56, 1.84, 2.12, 2.43, 3.52, 3.80,
                         4.35, 4.71, 4.97, 5.35, 5.61, 5.96, 6.27, 6.58, 6.90, 7.20),
    "forge_exploration": (.26, .70, 1.02, 1.39, 1.67, 1.97, 2.25, 2.59, 2.86, 3.11, 3.39),
    "path_question": (3.45, 3.75, 4.00, 4.24, 4.50, 4.80, 5.06, 5.30, 5.53, 5.78, 6.06, 6.33, 6.66),
    "rune_stone_investigation": (1.5, 1.8, 2.05, 2.30, 2.52, 2.77, 2.98, 3.25, 3.49, 3.68, 3.94, 4.23),
    "final_reaction": (5.61, 5.81, 6.04),
}


def sample_count(seconds):
    return round(seconds * RATE)


def speech(line, scratch):
    text = scratch / "line.txt"
    text.write_text(line, encoding="utf-8")
    pcm = subprocess.check_output([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"flite=textfile={text}:voice=slt",
        "-af", "highpass=f=135,lowpass=f=4800,atempo=1.12", "-ar", str(RATE), "-ac", "1", "-f", "s16le", "-",
    ])
    return array("h", pcm)


def smoothstep(lo, hi, value):
    p = max(0.0, min(1.0, (value - lo) / (hi - lo)))
    return p * p * (3 - 2 * p)


def lipsync_channels(samples):
    """Measure mouth opening and shape from synthesized speech.

    ``open`` follows the loudness envelope with a fast attack and slower
    release. Spectral brightness (first-difference energy relative to signal
    energy, i.e. an effective frequency) separates spread vowels and sibilants
    (``wide``) from dark rounded vowels (``round``). ``accent`` marks stressed
    onsets for small head nods.
    """
    hop = RATE // CUE_RATE
    window = hop * 2
    lead = round(VISUAL_LEAD_SECONDS * CUE_RATE)
    frames = math.ceil(len(samples) / hop) + 1
    energy, effective_hz = [], []
    for i in range(frames):
        chunk = samples[max(0, i * hop - hop // 2): i * hop - hop // 2 + window]
        if len(chunk) < 2:
            energy.append(0.0)
            effective_hz.append(0.0)
            continue
        power = sum(v * v for v in chunk) / len(chunk)
        slope = sum((b - a) ** 2 for a, b in pairwise(chunk)) / (len(chunk) - 1)
        energy.append(math.sqrt(power))
        # For a sinusoid, rms(diff) / rms = 2 sin(pi f / RATE).
        ratio = min(1.999, math.sqrt(slope / power)) if power else 0
        effective_hz.append(RATE / math.pi * math.asin(ratio / 2))
    peak = max(energy) or 1
    reach = CUE_RATE // 8
    opened, wide, rounded, accent = [], [], [], []
    state = previous = 0.0
    for i, (level, hz) in enumerate(zip(energy, effective_hz)):
        # Local contrast closes the mouth between syllables even when the
        # synthesized voice keeps a nearly constant loudness.
        local = level / (max(energy[max(0, i - reach): i + reach + 1]) or 1)
        absolute = max(0.0, (level / peak - 0.06) / 0.94)
        target = absolute ** 1.3 * (0.35 + 0.65 * local ** 2)
        state += (target - state) * (0.7 if target > state else 0.38)
        sibilance = smoothstep(1900, 3400, hz) * smoothstep(0.004, 0.03, level / peak)
        brightness = smoothstep(math.log(230), math.log(720), math.log(max(hz, 1)))
        presence = smoothstep(0.03, 0.35, state)
        opened.append(state * (1 - 0.6 * sibilance))
        wide.append(max(presence * brightness, 0.8 * sibilance))
        rounded.append(presence * (1 - brightness) * (1 - sibilance))
        accent.append(max(0.0, min(1.0, (state - previous) * 6)))
        previous = state
    pad = [0.0] * lead
    # Shift earlier by the visual lead and close the mouth at the end.
    return {name: [round(v, 3) for v in (values[lead:] + pad)]
            for name, values in (("open", opened), ("wide", wide), ("round", rounded), ("accent", accent))}


def add(track, samples, delay, strength=1):
    first = sample_count(delay)
    for i, value in enumerate(samples):
        if first + i >= len(track):
            break
        track[first + i] += value * strength


def wood_track(count, rng):
    track = array("f", [0]) * count
    low = slow = previous = 0.0
    for i in range(count):
        t = i / RATE
        noise = rng.uniform(-1, 1)
        slow = .998 * slow + .002 * noise
        low = .95 * low + .05 * noise
        breeze = .71 + .18 * math.sin(t * .27) + .11 * math.sin(t * 1.13)
        rustle = (.5 + .5 * math.sin(t * .61)) ** 4
        track[i] = 0.32 * breeze * slow + .064 * low + .0028 * rustle * (noise - previous)
        previous = noise
    return track


def bird(rng):
    length = rng.uniform(.13, .24)
    hz = rng.uniform(1710, 2960)
    curve = rng.uniform(-600, 790)
    return (math.sin(math.tau * (hz * i / RATE + curve * (i / RATE) ** 2))
            * math.sin(math.pi * i / sample_count(length)) ** 2 * .011
            for i in range(sample_count(length)))


def footstep(rng, stone, accent):
    low = 0
    for i in range(sample_count(.23 if stone else .15)):
        t = i / RATE
        noise = rng.uniform(-1, 1)
        low = .86 * low + .14 * noise
        contact = (low * .045 + noise * .009 + .021 * math.sin(math.tau * (72 * t - 41 * t * t)))
        contact *= min(1, t * 650) * math.exp(-t * (31 if stone else 42))
        yield contact * accent


def hum(span):
    for i in range(sample_count(span)):
        t = i / RATE
        fade = min(1, t / 1.3, (span - t) / 1.5)
        contour = fade * fade * (.75 + .25 * math.sin(t * 1.1))
        yield contour * (.021 * math.sin(math.tau * 62 * t) + .011 * math.sin(math.tau * 124 * t))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--package", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--lipsync", type=Path, help="cue sheet output, default <out>.lipsync.json")
    args = parser.parse_args()
    cues_path = args.lipsync or args.out.with_suffix(".lipsync.json")
    for path in (args.out, cues_path):
        if path.exists():
            raise FileExistsError(path)
    raw = args.package.read_bytes()
    package = json.loads(raw)
    offsets = {}
    prompts = {}
    lengths = {}
    duration = 0
    for shot in package["shots"]:
        offsets[shot["shot_id"]] = duration
        prompts[shot["shot_id"]] = shot["video_prompt"]
        lengths[shot["shot_id"]] = shot["duration_seconds"]
        duration += shot["duration_seconds"]

    rng = random.Random(21131)
    track = wood_track(sample_count(duration), rng)
    for i in range(29):
        start = 1.1 + i * 2.51 + rng.uniform(-.60, .63)
        add(track, bird(rng), start)
        if i % 3 == 0:
            add(track, bird(rng), start + .31)
    for shot, times in FOOTSTEPS.items():
        for t in times:
            landing = shot == "jump_down" and 4.55 < t < 4.85
            add(track, footstep(rng, stone=offsets[shot] < 35, accent=2.3 if landing else .84),
                offsets[shot] + t)
    add(track, hum(13.8), offsets["forge_reactivation"] + 1.08)
    cues = []
    with tempfile.TemporaryDirectory(prefix="awakening-voice-") as tmp:
        for shot, t, line in LINES:
            if f"'{line}'" not in prompts[shot]:
                raise ValueError(f"Dialogue differs from package in {shot}")
            voice = speech(line, Path(tmp))
            spoken = len(voice) / RATE
            if t + spoken > lengths[shot]:
                raise ValueError(f"{line!r} runs past the end of {shot}")
            if cues and cues[-1]["shot_id"] == shot and t < cues[-1]["start_seconds"] + cues[-1]["duration_seconds"]:
                raise ValueError(f"{line!r} overlaps the previous line in {shot}")
            add(track, voice, offsets[shot] + t, .65 / 32768)
            cues.append({"shot_id": shot, "text": line, "start_seconds": t,
                         "duration_seconds": round(spoken, 4), **lipsync_channels(voice)})

    output = array("h")
    for i, value in enumerate(track):
        fade = min(1, i / (RATE * .35), (len(track) - i) / (RATE * 1.15))
        output.append(round(max(-1, min(1, value * fade)) * 32767))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(args.out), "wb") as writer:
        writer.setparams((1, 2, RATE, len(track), "NONE", "not compressed"))
        writer.writeframes(output.tobytes())
    cues_path.parent.mkdir(parents=True, exist_ok=True)
    cues_path.write_text(json.dumps({
        "kind": "forge_studios_lipsync",
        "episode_id": package["episode_id"],
        "source_package_sha256": hashlib.sha256(raw).hexdigest(),
        "soundtrack_sha256": hashlib.sha256(args.out.read_bytes()).hexdigest(),
        "rate_hz": CUE_RATE,
        "visual_lead_seconds": VISUAL_LEAD_SECONDS,
        "lines": cues,
    }, indent=1) + "\n")


if __name__ == "__main__":
    main()
