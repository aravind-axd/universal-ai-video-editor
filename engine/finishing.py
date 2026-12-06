"""Audio mix levels and colour correction / grading (the "finishing" pass).

  py engine/finishing.py questions [--style fast_reel]   # what to ask the user before an edit
  py engine/finishing.py show                             # mix + colour settings of the timeline
  py engine/finishing.py looks                            # colour looks and mix presets
  py engine/finishing.py set --mix voice_first --look cinematic --intensity 0.7
  py engine/finishing.py set --music-level -20 --sfx-level -4 --voice-level 2 --color-correct auto
  py engine/finishing.py measure                          # loudness of every source + the gain applied
  py engine/finishing.py voice-check [files...]           # speaker check: too quiet, noisy, uneven, clipped
  py engine/finishing.py preview-color [--looks warm,cinematic] [--source raw_footage/a.mp4 --time 4.2]

AUDIO (timeline "project.mix")
  Every source is measured (EBU R128 LUFS) and gain-staged before mixing, so levels no longer
  depend on how loud each file was recorded or mastered. Levels are faders in dB:
    voice_db  dialogue bus (clip audio + voiceover) vs the -16 LUFS reference   (0 = reference)
    music_db  music bed level UNDER SPEECH, relative to the reference           (-16 = 16 dB below)
    sfx_db    sound effects relative to the reference                            (-6 = clearly audible)
    duck_db   how much the music dips while someone speaks (it rises again in pauses); 0 = no ducking
    sfx_duck_db  how much SFX dip while someone speaks (default 4; full punch between words)
  When there is no dialogue at all the music is the lead and sits at the reference level.
  Voice enhance "auto" (default) checks every speaker source first and fixes what it finds:
    too quiet -> boosted to the voice level (up to +36 dB); background noise -> FFT noise reduction
    (latency-compensated, lip sync kept); uneven sentences -> speech leveller; always a gentle high-pass
    + compressor with measured make-up gain. Clipping is reported (it cannot be repaired).
  After rendering, QC compares the speaker with music+SFX while speaking ("voice clarity").
  In mix mode a track's "volume" is ignored except 0 (= mute); use "gain_db" for per-track trims.
  The master then goes through loudnorm (project.loudness_target) and a limiter as before.

COLOUR (timeline "project.color", per-clip "color" overrides, "color": false = untouched)
  correct   "auto" = per-source exposure, black/white levels and white balance (measured, gentle);
            "none" = leave as shot.
  look      a grade on top (see `looks`); intensity 0..1 scales it.
  manual    brightness (-0.3..0.3), contrast, saturation, gamma (multipliers, 1 = unchanged),
            temperature (Kelvin, lower = warmer; null = none), vibrance, sharpen, vignette, grain,
            lut (a .cube file, e.g. assets/luts/teal.cube).
  Clips whose source is inside assets/ (motion graphics, logos, pre-graded pieces) are skipped
  unless "skip_assets" is false or the clip has its own "color" block.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import re
import sys
from pathlib import Path

from common import (DIRS, PROJECT_FILES, PROJECT_ROOT, EngineError, find_tool, get_logger, is_inside,
                    load_json, measure_loudness, probe_media, rel, resolve_path, run, save_json)

log = get_logger("finishing")

REF_LUFS = -16.0                         # dialogue reference level inside the mix
LOUDNESS_CACHE = PROJECT_FILES / "loudness_cache.json"
COLOR_CACHE = PROJECT_FILES / "color_cache.json"
VOICE_TYPES = ("voiceover", "dialogue")

# --------------------------------------------------------------------------- presets

DEFAULT_MIX = {"normalize": True, "voice_db": 0.0, "music_db": -16.0, "sfx_db": -6.0,
               "duck": True, "duck_db": 6.0, "sfx_duck_db": 4.0,
               "voice_enhance": "auto"}

MIX_PRESETS = {
    "voice_first":   {"music_db": -22.0, "sfx_db": -8.0, "duck_db": 8.0,
                      "about": "speech always on top; music a quiet bed (tutorials, interviews, podcasts)"},
    "balanced":      {"music_db": -16.0, "sfx_db": -6.0, "duck_db": 6.0,
                      "about": "clear voice, music present, SFX audible (default for most edits)"},
    "music_forward": {"music_db": -11.0, "sfx_db": -5.0, "duck_db": 6.0,
                      "about": "energetic reels/vlogs; music drives, voice still intelligible"},
    "punchy_sfx":    {"music_db": -15.0, "sfx_db": -2.0, "duck_db": 6.0,
                      "about": "hard-hitting whooshes, booms and punches (fast reels, ads)"},
}

DEFAULT_COLOR = {"correct": "auto", "look": "none", "intensity": 1.0,
                 "brightness": 0.0, "contrast": 1.0, "saturation": 1.0, "gamma": 1.0,
                 "temperature": None, "vibrance": 0.0, "sharpen": 0.0, "vignette": 0.0,
                 "grain": 0.0, "lut": None, "skip_assets": True}

# shadows / highlights: (r, g, b) colour-balance shifts, -1..1 (small values!)
LOOKS: dict[str, dict] = {
    "none":        {"about": "no grade (correction only)"},
    "natural":     {"about": "slightly richer and crisper, still true to life",
                    "contrast": 1.05, "saturation": 1.06, "vibrance": 0.12, "sharpen": 0.3},
    "clean_bright": {"about": "bright, clean, airy (talking heads, products, tutorials)",
                     "gamma": 1.07, "contrast": 1.03, "saturation": 1.05, "vibrance": 0.1, "sharpen": 0.35},
    "warm":        {"about": "golden, friendly, sunny",
                    "temperature": 5400, "contrast": 1.04, "saturation": 1.04},
    "cool":        {"about": "blue, clean, tech / corporate",
                    "temperature": 8200, "contrast": 1.05, "saturation": 0.96},
    "cinematic":   {"about": "teal shadows, warm skin highlights, contrast, soft vignette",
                    "contrast": 1.1, "saturation": 0.92, "shadows": (-0.07, 0.0, 0.08),
                    "highlights": (0.07, 0.02, -0.06), "vignette": 0.35},
    "vibrant":     {"about": "punchy colour for social reels",
                    "contrast": 1.08, "saturation": 1.15, "vibrance": 0.3, "sharpen": 0.4},
    "moody":       {"about": "darker, desaturated, cool shadows",
                    "contrast": 1.14, "gamma": 0.94, "saturation": 0.78,
                    "shadows": (-0.02, 0.0, 0.06), "vignette": 0.5},
    "film":        {"about": "warm filmic tone, soft contrast curve, fine grain",
                    "temperature": 5900, "contrast": 1.04, "saturation": 0.9, "curves": "medium_contrast",
                    "grain": 5, "vignette": 0.25},
    "vintage":     {"about": "faded retro colour with grain",
                    "curves": "vintage", "saturation": 0.85, "grain": 8, "vignette": 0.4},
    "bw":          {"about": "black and white with strong contrast",
                    "saturation": 0.0, "contrast": 1.18},
}

NEUTRAL = {"contrast": 1.0, "saturation": 1.0, "gamma": 1.0, "brightness": 0.0, "vibrance": 0.0,
           "sharpen": 0.0, "vignette": 0.0, "grain": 0.0, "temperature": 6500}

# --------------------------------------------------------------------------- caches


def _cache_key(path: Path) -> str:
    st = path.stat()
    return f"{rel(path)}|{st.st_size}|{int(st.st_mtime)}"


def _load_cache(path: Path) -> dict:
    try:
        return load_json(path) if path.is_file() else {}
    except Exception:  # noqa: BLE001 - a broken cache is simply rebuilt
        return {}


def source_lufs(src: str | Path) -> dict:
    """Integrated loudness of a source (cached). Falls back to peak-based estimate for tiny SFX."""
    p = resolve_path(src)
    cache = _load_cache(LOUDNESS_CACHE)
    key = _cache_key(p)
    if key in cache:
        return cache[key]
    m = measure_loudness(p, log) or {}
    lufs, peak = m.get("integrated_lufs"), m.get("true_peak_dbtp")
    estimated = lufs is None or lufs < -70
    if estimated:
        lufs = (peak - 12.0) if peak is not None and peak > -90 else None
    cache[key] = {"lufs": lufs, "true_peak": peak, "estimated": estimated}
    save_json(cache, LOUDNESS_CACHE)
    return cache[key]


# --------------------------------------------------------------------------- audio mix


def resolve_mix(project: dict) -> dict | None:
    """Merged mix settings, or None for legacy timelines (raw volume multipliers)."""
    mix = project.get("mix")
    if not isinstance(mix, dict) or not mix.get("normalize", True):
        return None
    out = dict(DEFAULT_MIX)
    preset = MIX_PRESETS.get(mix.get("preset") or "")
    if preset:
        out.update({k: v for k, v in preset.items() if k != "about"})
    out.update({k: v for k, v in mix.items() if v is not None})
    return out


def has_dialogue(tl: dict) -> bool:
    for t in tl.get("audio_tracks", []):
        if t.get("type") in VOICE_TYPES and float(t.get("volume", 1.0)) > 0:
            return True
    for c in tl.get("clips", []):
        if c.get("keep_audio", True) and float(c.get("volume", 1.0)) > 0:
            try:
                if probe_media(resolve_path(c["source"]), log)["has_audio"]:
                    return True
            except EngineError:
                pass
    return False


def gain_for(kind: str, src: str | Path, mix: dict, dialogue: bool, trim_db: float = 0.0,
             ducked: bool | None = None) -> dict:
    """Gain (dB) that puts a source at its bus level. kind: voice | music | sfx.
    A ducked music track is set duck_db louder so that, dipped under speech, it sits at music_db."""
    m = source_lufs(src)
    if m["lufs"] is None:
        return {"gain_db": trim_db, "source_lufs": None, "target_lufs": None, "estimated": True}
    if ducked is None:
        ducked = music_ducked(mix)
    if kind == "voice":
        target = REF_LUFS + float(mix["voice_db"])
    elif kind == "music":
        target = REF_LUFS + (float(mix["music_db"]) if dialogue else 0.0)
        if dialogue and ducked:
            target += float(mix["duck_db"])   # the duck takes it back down under speech
    else:
        target = REF_LUFS + float(mix["sfx_db"])
    gain = max(-40.0, min(36.0 if kind == "voice" else 24.0, target - m["lufs"])) + trim_db
    return {"gain_db": round(gain, 2), "source_lufs": m["lufs"], "target_lufs": round(target + trim_db, 2),
            "estimated": m["estimated"]}


def music_ducked(mix: dict) -> bool:
    return bool(mix.get("duck")) and float(mix.get("duck_db") or 0) > 0.5


def duck_params(duck_db: float) -> dict:
    """sidechaincompress settings giving roughly duck_db of reduction under speech at the reference
    level. Measured on real narration: speech drives the detector ~15 dB over the -36 dBFS threshold,
    so reduction = 15 * (1 - 1/ratio)."""
    d = max(0.5, min(13.0, float(duck_db)))
    ratio = min(20.0, 15.0 / (15.0 - d))
    return {"threshold": 0.0158, "ratio": round(ratio, 3), "attack": 20, "release": 350}


VOICE_ENHANCE = "highpass=f=80,acompressor=threshold=-18dB:ratio=2:attack=10:release=180"


def db_to_lin(db: float) -> float:
    return 10 ** (db / 20.0)


VOICE_CACHE = PROJECT_FILES / "voice_cache.json"
# thresholds for the automatic voice check
QUIET_LUFS = -24.0        # integrated loudness below this = "recorded too quietly"
NOISY_SNR = 25.0          # speech vs background-noise distance (dB) below this = audible hiss/room noise
UNEVEN_LRA = 10.0         # loudness range (LU) above this = some sentences much quieter than others
AFFTDN_DELAY = 0.025      # seconds of latency added by FFmpeg's afftdn noise reduction
CLIP_PEAK = -0.3          # sample peak (dBFS) at/above this with many peak samples = clipped recording


def _momentary(p: Path) -> tuple[list[float], float | None, float]:
    """RMS level of every 50 ms window (dBFS; digital silence dropped), sample peak and peak count."""
    proc = run([find_tool("ffmpeg"), "-hide_banner", "-nostats", "-i", p, "-vn", "-af",
                "aresample=48000,astats=measure_perchannel=none:measure_overall=Peak_level+Peak_count,"
                "aformat=channel_layouts=mono,asetnsamples=n=2400,"
                "astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=RMS_level,"
                "ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-",
                "-f", "null", "-"], log)
    vals = [float(x) for x in re.findall(r"lavfi\.astats\.Overall\.RMS_level=(-?[\d.]+|-inf)", proc.stdout or "")
            if x != "-inf"]
    peak = re.search(r"Peak level dB:\s*(-?[\d.]+|-inf)", proc.stderr or "")
    count = re.search(r"Peak count:\s*([\d.]+)", proc.stderr or "")
    return vals, (float(peak.group(1)) if peak and peak.group(1) != "-inf" else None), \
        (float(count.group(1)) if count else 0.0)


def analyze_voice(src: str | Path) -> dict | None:
    """Automatic speaker check (cached): level, background noise, evenness and clipping, plus the
    enhancement it calls for. None when the source has no audio."""
    p = resolve_path(src)
    if not probe_media(p, log)["has_audio"]:
        return None
    cache = _load_cache(VOICE_CACHE)
    key = _cache_key(p)
    if key in cache:
        return cache[key]
    loud = measure_loudness(p, log) or {}
    m, peak, peak_count = _momentary(p)
    m = sorted(x for x in m if x > -100)
    if len(m) < 20:
        return None
    pct = lambda q: m[min(len(m) - 1, int(q * len(m)))]  # noqa: E731
    speech, floor = pct(0.90), pct(0.05)   # loud speech windows vs the quietest gaps between words
    lufs, lra = loud.get("integrated_lufs"), loud.get("lra") or 0.0
    snr = speech - floor
    issues, fix = [], {"denoise": None, "level": None}
    gain = (REF_LUFS - lufs) if lufs is not None else 0.0
    if lufs is not None and lufs < QUIET_LUFS:
        issues.append(f"speaker is quiet ({lufs:.1f} LUFS): boosted {gain:+.1f} dB to the voice level")
    # noise that will be audible after the boost: low SNR, or a floor pushed above -55 LUFS by the gain
    boosted_floor = floor + max(0.0, gain)
    if snr < NOISY_SNR or boosted_floor > -58:
        nr = 20 if snr < 15 else 14 if snr < 20 else 10
        fix["denoise"] = {"nr": nr, "nf": round(max(-80.0, min(-25.0, floor - 3)), 1)}
        issues.append(f"background noise only {snr:.0f} dB under the speech (noise floor {floor:.0f} dBFS"
                      f"{f', {boosted_floor:.0f} after boost' if gain > 0 else ''}): noise reduction {nr} dB")
    if lra > UNEVEN_LRA:
        fix["level"] = {"maxgain": 8 if lra > 16 else 5}
        issues.append(f"uneven speech level (loudness range {lra:.1f} LU): quiet sentences lifted "
                      f"(up to {20 * math.log10(fix['level']['maxgain']):.0f} dB)")
    clipped = peak is not None and peak >= CLIP_PEAK and peak_count > 20
    if clipped:
        issues.append(f"recording is clipped (peak {peak:.1f} dBFS, {int(peak_count)} peak samples): distortion "
                      "cannot be removed; re-record or use a backup take if possible")
    res = {"lufs": lufs, "lra": round(lra, 1), "speech_rms": round(speech, 1), "noise_floor": round(floor, 1),
           "snr_db": round(snr, 1), "peak_dbfs": peak, "clipped": clipped, "fix": fix, "issues": issues,
           "status": "OK" if not issues else ("WARN" if clipped or snr < 12 else "FIXED")}
    cache[key] = res
    save_json(cache, VOICE_CACHE)
    return res


CLARITY_PASS_DB = 8.0     # voice at least this far above music+SFX while speaking = clearly audible
CLARITY_FAIL_DB = 0.0     # background as loud as the voice = the speaker is drowned


def _window_rms(p: Path, window: float = 0.4) -> list[float | None]:
    n = int(48000 * window)
    proc = run([find_tool("ffmpeg"), "-hide_banner", "-nostats", "-i", p, "-af",
                f"aresample=48000,aformat=channel_layouts=mono,asetnsamples=n={n}:p=1,"
                "astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=RMS_level,"
                "ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-", "-f", "null", "-"], log)
    return [None if x == "-inf" else float(x)
            for x in re.findall(r"lavfi\.astats\.Overall\.RMS_level=(-?[\d.]+|-inf)", proc.stdout or "")]


def voice_clarity(voice_stem: str | Path, bg_stem: str | Path, voice_target: float | None = None) -> dict:
    """Compare the rendered dialogue stem with the music+SFX stem in 400 ms windows while someone speaks."""
    v, b = _window_rms(resolve_path(voice_stem)), _window_rms(resolve_path(bg_stem))
    n = min(len(v), len(b))
    loud = sorted(x for x in v[:n] if x is not None and x > -70)
    if not loud:
        return {"status": "WARN", "detail": "no speech found in the dialogue stem"}
    gate = max(loud[int(0.9 * (len(loud) - 1))] - 20.0, -55.0)   # windows with real speech
    diffs = sorted(v[i] - (b[i] if b[i] is not None else -120.0) for i in range(n)
                   if v[i] is not None and v[i] > gate)
    med = diffs[len(diffs) // 2]
    worst = diffs[int(0.1 * (len(diffs) - 1))]                    # 10 % of speech is at least this clear
    masked = sum(d < 3.0 for d in diffs) / len(diffs)
    out = {"median_db": round(med, 1), "p10_db": round(worst, 1), "masked_share": round(masked, 3),
           "speech_windows": len(diffs)}
    if voice_target is not None:
        out["voice_lufs"] = (measure_loudness(resolve_path(voice_stem), log) or {}).get("integrated_lufs")
    status = "PASS" if med >= CLARITY_PASS_DB and masked < 0.1 else "FAIL" if med < CLARITY_FAIL_DB else "WARN"
    detail = (f"voice {med:+.1f} dB above music+SFX while speaking (worst 10%: {worst:+.1f} dB, "
              f"{masked:.0%} of speech within 3 dB of the background)")
    if out.get("voice_lufs") is not None:
        off = out["voice_lufs"] - voice_target
        detail += f"; dialogue bus {out['voice_lufs']:.1f} LUFS (target {voice_target:.1f})"
        if abs(off) > 3 and status == "PASS":
            status = "WARN"
    if status != "PASS":
        detail += " - raise the voice (--voice-level 3) or lower the music (--music-level) / SFX (--sfx-level)"
    return {**out, "status": status, "detail": detail}


def voice_sources(tl: dict) -> list[str]:
    """Every source that feeds the dialogue bus (camera audio that is kept + voiceover tracks)."""
    out = []
    for c in tl.get("clips", []):
        if c.get("keep_audio", True) and float(c.get("volume", 1.0)) > 0 and c["source"] not in out:
            if probe_media(resolve_path(c["source"]), log)["has_audio"]:
                out.append(c["source"])
    for t in tl.get("audio_tracks", []):
        if t.get("type") in VOICE_TYPES and float(t.get("volume", 1.0)) > 0 and t["source"] not in out:
            out.append(t["source"])
    return out


def voice_check_lines(src: str, check: dict | None) -> list[str]:
    if not check:
        return [f"{src}: no audio"]
    head = (f"{src}: {check['status']}  level {check['lufs']:.1f} LUFS, noise {check['snr_db']:.0f} dB below speech, "
            f"range {check['lra']:.1f} LU" if check.get("lufs") is not None else f"{src}: {check['status']}")
    return [head] + [f"  - {i}" for i in check["issues"]] + ([] if check["issues"] else ["  - clean, only gain staging needed"])


def _enhance_mode(mix: dict) -> str:
    v = mix.get("voice_enhance", "auto")
    return "off" if v in (False, "off") else "basic" if v == "basic" else "auto"


def voice_filters(src: str | Path, mix: dict, trim_db: float = 0.0) -> tuple[str, dict]:
    """Filters putting one voice source at the dialogue level.
    auto (default): high-pass, plus noise reduction and a speech leveller when the voice check finds
    noise or uneven levels, then gentle compression; the result is measured and given exact make-up
    gain, so the enhanced voice still lands on its target loudness. basic: high-pass + compressor."""
    g = gain_for("voice", src, mix, True, trim_db)
    mode = _enhance_mode(mix)
    if mode == "off" or g["source_lufs"] is None:
        return f"volume={db_to_lin(g['gain_db']):.6f}", g
    pre = g["gain_db"] - trim_db                     # into the compressor at the reference level
    head, mid = ["highpass=f=80"], []
    check = analyze_voice(src) if mode == "auto" else None
    if check:
        g = {**g, "voice_check": check}
        if check["fix"]["denoise"]:
            d = check["fix"]["denoise"]
            # afftdn delays audio by exactly 25 ms (measured, any rate/strength): pad + trim keeps lip sync
            head.append(f"apad=pad_dur={AFFTDN_DELAY},afftdn=nr={d['nr']}:nf={d['nf']}:tn=1,"
                        f"atrim=start={AFFTDN_DELAY},asetpts=PTS-STARTPTS")
        if check["fix"]["level"]:
            # leveller after the gain: frames of 250 ms, threshold keeps pauses from being pumped up
            mid.append(f"dynaudnorm=f=250:g=15:p=0.7:m={check['fix']['level']['maxgain']}:t=0.003")
    comp = VOICE_ENHANCE.split(",", 1)[1]            # the compressor part
    chain = ",".join(head + [f"volume={db_to_lin(pre):.6f}"] + mid + [comp])
    p = resolve_path(src)
    cache = _load_cache(LOUDNESS_CACHE)
    key = f"{_cache_key(p)}|enhance|{chain}"
    if key not in cache:
        proc = run([find_tool("ffmpeg"), "-hide_banner", "-nostats", "-i", p, "-vn", "-af",
                    f"{chain},loudnorm=print_format=json", "-f", "null", "-"], log)
        m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", proc.stderr or "", re.S)
        try:
            cache[key] = float(json.loads(m.group(0))["input_i"]) if m else None
        except ValueError:
            cache[key] = None
        save_json(cache, LOUDNESS_CACHE)
    after = cache[key]
    post = 0.0 if after is None else max(-12.0, min(18.0, (REF_LUFS + float(mix["voice_db"])) - after))
    g = {**g, "enhance_makeup_db": round(post, 2), "enhance_chain": chain}
    return f"{chain},volume={db_to_lin(post + trim_db):.6f}", g


# --------------------------------------------------------------------------- colour


def resolve_color(project: dict, clip: dict | None = None) -> dict | None:
    """Merged colour settings for a clip, or None when the clip must be left untouched."""
    base = project.get("color")
    per = (clip or {}).get("color")
    if per is False or (base is None and not per):
        return None
    out = dict(DEFAULT_COLOR)
    out.update({k: v for k, v in (base or {}).items() if v is not None})
    if isinstance(per, dict):
        out.update({k: v for k, v in per.items() if v is not None})
    elif clip and out.get("skip_assets", True) and is_inside(resolve_path(clip["source"]), DIRS["assets"]):
        return None
    if out["correct"] == "none" and out["look"] == "none" and not _has_manual(out):
        return None
    return out


def _has_manual(c: dict) -> bool:
    return any(c.get(k) not in (None, NEUTRAL.get(k)) for k in
               ("brightness", "contrast", "saturation", "gamma", "vibrance", "sharpen", "vignette", "grain")) \
        or c.get("temperature") is not None or bool(c.get("lut"))


def analyze_color(src: str | Path, samples: int = 16) -> dict | None:
    """Average luma levels and colour cast of a source (cached), from evenly spaced frames."""
    p = resolve_path(src)
    cache = _load_cache(COLOR_CACHE)
    key = _cache_key(p)
    if key in cache:
        return cache[key]
    meta = probe_media(p, log)
    if not meta["has_video"]:
        return None
    dur = meta["duration"] or 1.0
    rate = max(samples / dur, 0.05)
    proc = run([find_tool("ffmpeg"), "-hide_banner", "-nostats", "-i", p, "-an", "-vf",
                f"fps={rate:.5f},scale=320:-2,signalstats,metadata=print:file=-", "-f", "null", "-"], log)
    vals: dict[str, list[float]] = {}
    for k, v in re.findall(r"lavfi\.signalstats\.(YAVG|YLOW|YHIGH|UAVG|VAVG|YMIN|YMAX)=([\d.]+)", proc.stdout or ""):
        vals.setdefault(k, []).append(float(v))
    if not vals.get("YAVG"):
        return None
    med = {k: sorted(v)[len(v) // 2] for k, v in vals.items()}
    full = (meta.get("video") or {}).get("pix_fmt", "").startswith("yuvj")
    lo, span = (0.0, 255.0) if full else (16.0, 219.0)
    n = lambda y: max(0.0, min(1.0, (y - lo) / span))  # noqa: E731
    y, du, dv = med["YAVG"], med["UAVG"] - 128, med["VAVG"] - 128
    rgb = (y + 1.402 * dv, y - 0.344 * du - 0.714 * dv, y + 1.772 * du)
    stats = {"y_avg": round(n(y), 4), "y_low": round(n(med["YLOW"]), 4), "y_high": round(n(med["YHIGH"]), 4),
             "rgb_avg": [round(c, 2) for c in rgb], "frames": len(vals["YAVG"])}
    cache[key] = stats
    save_json(cache, COLOR_CACHE)
    return stats


def correction_values(stats: dict) -> dict:
    """Gentle automatic correction: partial grey-world white balance, black/white levels, mid exposure."""
    out = {"wb": None, "levels": None, "gamma": 1.0}
    r, g, b = stats["rgb_avg"]
    grey = (r + g + b) / 3
    if grey > 8:
        gains = [1 + 0.5 * (grey / max(c, 1) - 1) for c in (r, g, b)]
        gains = [max(0.9, min(1.1, x)) for x in gains]
        if max(abs(x - 1) for x in gains) > 0.015:
            out["wb"] = [round(x, 4) for x in gains]
    lo, hi, avg = stats["y_low"], stats["y_high"], stats["y_avg"]
    black = round(min(0.07, (lo - 0.10) * 0.6), 4) if lo > 0.15 else 0.0
    white = round(max(0.85, hi + 0.15), 4) if hi < 0.72 else 1.0
    if black or white < 1.0:
        out["levels"] = [black, white]
        avg = (avg - black) / (white - black)
    avg = max(0.02, min(0.98, avg))
    if abs(avg - 0.45) > 0.07:
        target = avg + 0.6 * (0.45 - avg)
        out["gamma"] = round(max(0.8, min(1.4, math.log(avg) / math.log(target))), 4)
    return out


def _lerp(key: str, val, intensity: float):
    neutral = NEUTRAL.get(key, 0.0)
    return neutral + (val - neutral) * intensity


def color_filters(color: dict, src: str | Path) -> tuple[list[str], dict]:
    """FFmpeg filters for one clip plus a description for the edit report."""
    info: dict = {"look": color["look"], "intensity": color["intensity"], "correct": color["correct"]}
    rgb, eq = [], {"contrast": 1.0, "saturation": 1.0, "gamma": 1.0, "brightness": 0.0}
    tail = []
    if color["correct"] == "auto":
        stats = analyze_color(src)
        if stats:
            corr = correction_values(stats)
            info["measured"], info["correction"] = stats, corr
            if corr["wb"]:
                rr, gg, bb = corr["wb"]
                rgb.append(f"colorchannelmixer=rr={rr}:gg={gg}:bb={bb}")
            if corr["levels"]:
                b, w = corr["levels"]
                rgb.append(f"colorlevels=rimin={b}:gimin={b}:bimin={b}:rimax={w}:gimax={w}:bimax={w}")
            eq["gamma"] *= corr["gamma"]
    look = LOOKS.get(color["look"])
    if look is None:
        raise EngineError(f"Unknown colour look '{color['look']}'. Available: {', '.join(LOOKS)}")
    k = max(0.0, min(1.0, float(color.get("intensity", 1.0))))
    temp = look.get("temperature")
    if color.get("temperature") is not None:
        temp = float(color["temperature"])
    elif temp is not None:
        temp = _lerp("temperature", temp, k)
    if temp is not None and abs(temp - 6500) > 50:
        rgb.append(f"colortemperature=temperature={round(temp)}:pl=1")
    sh, hl = look.get("shadows"), look.get("highlights")
    if sh or hl:
        sh, hl = [x * k for x in (sh or (0, 0, 0))], [x * k for x in (hl or (0, 0, 0))]
        rgb.append("colorbalance=rs={:.3f}:gs={:.3f}:bs={:.3f}:rh={:.3f}:gh={:.3f}:bh={:.3f}".format(*sh, *hl))
    if look.get("curves"):
        rgb.append(f"curves=preset={look['curves']}")
    if color.get("lut"):
        lut = resolve_path(color["lut"])
        if not lut.is_file():
            raise EngineError(f"LUT not found: {color['lut']}")
        rgb.append(f"lut3d=file='{rel(lut)}'")     # relative: ffmpeg runs from the project root
    vib = _lerp("vibrance", look.get("vibrance", 0.0), k) + float(color.get("vibrance") or 0)
    if abs(vib) > 0.005:
        rgb.append(f"vibrance=intensity={vib:.3f}")
    for key in ("contrast", "saturation", "gamma"):
        eq[key] *= _lerp(key, look.get(key, 1.0), k) * float(color.get(key, 1.0))
    eq["brightness"] += _lerp("brightness", look.get("brightness", 0.0), k) + float(color.get("brightness") or 0)
    sharpen = _lerp("sharpen", look.get("sharpen", 0.0), k) + float(color.get("sharpen") or 0)
    vignette = max(_lerp("vignette", look.get("vignette", 0.0), k), float(color.get("vignette") or 0))
    grain = max(_lerp("grain", look.get("grain", 0.0), k), float(color.get("grain") or 0))
    if sharpen > 0.02:
        tail.append(f"unsharp=5:5:{min(sharpen, 1.5):.3f}:5:5:0")
    if vignette > 0.02:
        tail.append(f"vignette=angle={0.2 + 0.5 * min(vignette, 1.0):.3f}")
    if grain >= 1:
        tail.append(f"noise=alls={round(min(grain, 30))}:allf=t")

    filters = []
    if rgb:
        filters += ["format=gbrpf32"] + rgb + ["format=gbrp"]   # float: no highlight wrap-around
    if any(abs(eq[x] - NEUTRAL[x]) > 0.002 for x in eq):
        filters.append("eq=contrast={contrast:.4f}:brightness={brightness:.4f}:saturation={saturation:.4f}:"
                       "gamma={gamma:.4f}".format(**eq))
    filters += tail
    info["filters"] = filters
    return filters, info


# --------------------------------------------------------------------------- settings builders


def build_mix(overrides: dict, style: dict | None = None, cfg: dict | None = None) -> dict:
    """project.mix from typed options > style.audio > config.mix > defaults."""
    sa = (style or {}).get("audio") or {}
    cm = (cfg or {}).get("mix") or {}
    mix: dict = {"normalize": True}
    preset = overrides.get("preset") or sa.get("mix_preset") or cm.get("preset") or "balanced"
    if preset not in MIX_PRESETS:
        raise EngineError(f"Unknown mix preset '{preset}'. Available: {', '.join(MIX_PRESETS)}")
    mix["preset"] = preset
    for key in ("voice_db", "music_db", "sfx_db", "duck_db", "sfx_duck_db", "duck", "voice_enhance"):
        val = overrides.get(key)
        if val is None and not overrides.get("preset"):
            val = sa.get(key, cm.get(key))
        if val is not None:
            mix[key] = val
    if overrides.get("normalize") is False:
        mix["normalize"] = False
    return mix


def build_color(overrides: dict, style: dict | None = None, cfg: dict | None = None) -> dict:
    sc = (style or {}).get("color") or {}
    cc = (cfg or {}).get("color") or {}
    color = {}
    for key in DEFAULT_COLOR:
        val = overrides.get(key)
        if val is None:
            val = sc.get(key, cc.get(key))
        if val is not None:
            color[key] = val
    color.setdefault("correct", DEFAULT_COLOR["correct"])
    color.setdefault("look", DEFAULT_COLOR["look"])
    return color


def validate_finishing(tl: dict) -> tuple[list[str], list[str]]:
    errors, warnings = [], []
    p = tl.get("project", {})
    mix = p.get("mix")
    if mix is not None:
        if not isinstance(mix, dict):
            errors.append("project.mix must be an object")
        else:
            if mix.get("voice_enhance") not in (None, True, False, "auto", "basic", "off"):
                errors.append("project.mix.voice_enhance must be auto, basic or off")
            if mix.get("preset") not in (None, *MIX_PRESETS):
                errors.append(f"project.mix.preset must be one of {list(MIX_PRESETS)}")
            for key, lo, hi in (("voice_db", -20, 20), ("music_db", -40, 10), ("sfx_db", -40, 15), ("duck_db", 0, 13),
                                ("sfx_duck_db", 0, 13)):
                v = mix.get(key)
                if v is not None and not (isinstance(v, (int, float)) and lo <= v <= hi):
                    errors.append(f"project.mix.{key} must be a number between {lo} and {hi} (dB)")
            if mix.get("normalize", True):
                for t in tl.get("audio_tracks", []):
                    if float(t.get("volume", 1.0)) not in (0.0, 1.0):
                        warnings.append(f"{t.get('id')}: 'volume' {t.get('volume')} is ignored in mix mode "
                                        f"(levels come from project.mix); use 'gain_db' for a trim")
    for where, c in [("project.color", p.get("color"))] + \
                    [(f"{x.get('id')}.color", x.get("color")) for x in tl.get("clips", []) if "color" in x]:
        if c is None or c is False:
            continue
        if not isinstance(c, dict):
            errors.append(f"{where} must be an object or false")
            continue
        if c.get("look") not in (None, *LOOKS):
            errors.append(f"{where}.look '{c.get('look')}' unknown (available: {', '.join(LOOKS)})")
        if c.get("correct") not in (None, "auto", "none"):
            errors.append(f"{where}.correct must be 'auto' or 'none'")
        for key, lo, hi in (("intensity", 0, 1), ("brightness", -0.3, 0.3), ("contrast", 0.5, 2),
                            ("saturation", 0, 3), ("gamma", 0.5, 2), ("vibrance", -1, 1), ("sharpen", 0, 1.5),
                            ("vignette", 0, 1), ("grain", 0, 30), ("temperature", 2000, 12000)):
            v = c.get(key)
            if v is not None and not (isinstance(v, (int, float)) and lo <= v <= hi):
                errors.append(f"{where}.{key} must be between {lo} and {hi}")
        if c.get("lut") and not resolve_path(c["lut"]).is_file():
            errors.append(f"{where}.lut: file not found {c['lut']}")
    return errors, warnings


# --------------------------------------------------------------------------- user questions


def questions_text(style: dict | None = None) -> str:
    mix = resolve_mix({"mix": build_mix({}, style)}) or DEFAULT_MIX
    color = build_color({}, style)
    sname = (style or {}).get("name", "none")
    lines = [f"ASK THE USER before building the timeline (defaults from style '{sname}'):",
             f"  1. Audio levels - preset? {' | '.join(MIX_PRESETS)}  "
             f"(default: voice {mix['voice_db']:+g} dB, music {mix['music_db']:+g} dB under speech, "
             f"SFX {mix['sfx_db']:+g} dB, music dips {mix['duck_db']:g} dB while speaking)",
             "     or exact faders: --voice-level / --music-level / --sfx-level / --duck-level (dB)",
             f"  2. Colour correction - auto (fix exposure, levels, white balance) or none?  (default: {color['correct']})",
             f"  3. Colour grade - {' | '.join(LOOKS)}  (default: {color['look']}"
             + (f", intensity {color['intensity']}" if 'intensity' in color else "") + ")",
             "     show options first: py engine/finishing.py preview-color --looks natural,warm,cinematic,vibrant",
             "  Then pass the answers to generate_timeline.py (--mix/--music-level/--look/--color-correct ...)",
             "  or change an existing timeline with: py engine/finishing.py set ..."]
    return "\n".join(lines)


# --------------------------------------------------------------------------- CLI


def _timeline(path: str) -> tuple[Path, dict]:
    p = resolve_path(path)
    if not p.is_file():
        raise EngineError(f"No timeline at {rel(p)}; build one with generate_timeline.py first")
    return p, load_json(p)


def add_finishing_args(ap: argparse.ArgumentParser) -> None:
    """Options shared by generate_timeline.py and `finishing.py set`."""
    g = ap.add_argument_group("mix levels (dB)")
    g.add_argument("--mix", dest="mix_preset", choices=sorted(MIX_PRESETS), help="mix preset")
    g.add_argument("--voice-level", type=float, help="dialogue bus vs reference, e.g. 2 (louder) or -2")
    g.add_argument("--music-level", type=float, help="music under speech vs voice, e.g. -18")
    g.add_argument("--sfx-level", type=float, help="sound effects vs voice, e.g. -4")
    g.add_argument("--duck-level", type=float, help="dB the music dips while speaking (0 = off)")
    g.add_argument("--sfx-duck-level", type=float, help="dB the SFX dip while speaking (default 4, 0 = off)")
    g.add_argument("--voice-enhance", choices=["auto", "basic", "off"],
                   help="auto (default): check the speaker and fix low level, noise, uneven sentences; "
                        "basic: high-pass + compressor only; off: gain staging only")
    g.add_argument("--no-voice-enhance", action="store_true", default=None, help="same as --voice-enhance off")
    g.add_argument("--legacy-volumes", action="store_true", default=None,
                   help="old behaviour: raw track volumes, no loudness gain staging")
    c = ap.add_argument_group("colour")
    c.add_argument("--color-correct", choices=["auto", "none"])
    c.add_argument("--look", choices=sorted(LOOKS))
    c.add_argument("--intensity", type=float, help="look strength 0..1")
    c.add_argument("--brightness", type=float)
    c.add_argument("--contrast", type=float)
    c.add_argument("--saturation", type=float)
    c.add_argument("--gamma", type=float)
    c.add_argument("--temperature", type=float, help="Kelvin; lower = warmer (e.g. 5200), higher = cooler")
    c.add_argument("--vibrance", type=float)
    c.add_argument("--sharpen", type=float)
    c.add_argument("--vignette", type=float)
    c.add_argument("--grain", type=float)
    c.add_argument("--lut", help=".cube file, e.g. assets/luts/look.cube")


def mix_overrides(a) -> dict:
    o = {"preset": getattr(a, "mix_preset", None), "voice_db": a.voice_level, "music_db": a.music_level,
         "sfx_db": a.sfx_level, "duck_db": a.duck_level, "sfx_duck_db": a.sfx_duck_level}
    if a.duck_level is not None:
        o["duck"] = a.duck_level > 0.5
    if a.no_voice_enhance:
        o["voice_enhance"] = "off"
    elif getattr(a, "voice_enhance", None):
        o["voice_enhance"] = a.voice_enhance
    if a.legacy_volumes:
        o["normalize"] = False
    return o


def color_overrides(a) -> dict:
    return {"correct": a.color_correct, "look": a.look, "intensity": a.intensity, "brightness": a.brightness,
            "contrast": a.contrast, "saturation": a.saturation, "gamma": a.gamma, "temperature": a.temperature,
            "vibrance": a.vibrance, "sharpen": a.sharpen, "vignette": a.vignette, "grain": a.grain,
            "lut": rel(resolve_path(a.lut)) if a.lut else None}


def cmd_set(a) -> None:
    from generate_timeline import save_timeline, validate_timeline
    path, tl = _timeline(a.timeline)
    p = tl["project"]
    mo = {k: v for k, v in mix_overrides(a).items() if v is not None}
    if mo:
        mix = dict(p.get("mix") or {"normalize": True})
        if mo.get("preset"):   # a preset resets the faders it defines
            for k in ("music_db", "sfx_db", "duck_db"):
                mix.pop(k, None)
        mix.update(mo)
        p["mix"] = mix
        if mix.get("normalize", True):
            for t in tl.get("audio_tracks", []):
                if float(t.get("volume", 1.0)) not in (0.0, 1.0):
                    log.info("%s: volume %s replaced by mix levels", t["id"], t["volume"])
                    t["volume"] = 1.0
    co = {k: v for k, v in color_overrides(a).items() if v is not None}
    if co:
        color = dict(p.get("color") or {})
        color.update(co)
        p["color"] = color
    if not mo and not co:
        raise EngineError("Nothing to set. See: py engine/finishing.py set --help")
    errors, warnings = validate_timeline(tl)
    if errors:
        raise EngineError("Settings rejected:\n  - " + "\n  - ".join(errors))
    save_timeline(tl, path)
    print(show_text(tl))
    print(f"Timeline updated: {rel(path)}")


def show_text(tl: dict) -> str:
    p = tl["project"]
    mix = resolve_mix(p)
    lines = []
    if mix:
        lines.append(f"Mix ({mix.get('preset', 'custom')}): voice {mix['voice_db']:+g} dB | music {mix['music_db']:+g} dB "
                     f"under speech | SFX {mix['sfx_db']:+g} dB | duck "
                     f"{(str(mix['duck_db']) + ' dB') if music_ducked(mix) else 'off'} | SFX dip "
                     f"{mix.get('sfx_duck_db', 0):g} dB | voice enhance "
                     f"{_enhance_mode(mix)}")
    else:
        lines.append("Mix: legacy (raw track volumes, no gain staging) - set one with: py engine/finishing.py set --mix balanced")
    c = p.get("color")
    if c:
        extra = {k: v for k, v in c.items() if k not in ("correct", "look", "intensity") and v != DEFAULT_COLOR.get(k)}
        lines.append(f"Colour: correction {c.get('correct', 'auto')} | look {c.get('look', 'none')} "
                     f"(intensity {c.get('intensity', 1.0)})" + (f" | {extra}" if extra else ""))
    else:
        lines.append("Colour: untouched (no project.color)")
    own = [x["id"] for x in tl.get("clips", []) if "color" in x]
    if own:
        lines.append(f"  clips with their own colour settings: {', '.join(own)}")
    return "\n".join(lines)


def cmd_voice_check(a) -> None:
    if a.files:
        srcs = a.files
    else:
        _, tl = _timeline(a.timeline)
        srcs = voice_sources(tl)
        if not srcs:
            print("No speaker audio in the timeline (camera audio muted and no voiceover).")
    for src in srcs:
        for line in voice_check_lines(src, analyze_voice(src)):
            print(line)
    print("Fixes are applied automatically at render time (voice_enhance: auto). Turn off with --no-voice-enhance.")


def cmd_measure(a) -> None:
    _, tl = _timeline(a.timeline)
    mix = resolve_mix(tl["project"]) or DEFAULT_MIX
    dialogue = has_dialogue(tl)
    print(f"{'track':28} {'type':10} {'source LUFS':>11} {'gain dB':>8} {'level vs voice':>15}")
    seen = set()
    for c in tl.get("clips", []):
        if not c.get("keep_audio", True) or float(c.get("volume", 1.0)) == 0 or c["source"] in seen:
            continue
        seen.add(c["source"])
        if not probe_media(resolve_path(c["source"]), log)["has_audio"]:
            continue
        g = gain_for("voice", c["source"], mix, dialogue, float(c.get("gain_db") or 0))
        print(f"{'clip audio':28} {'dialogue':10} {_n(g['source_lufs']):>11} {g['gain_db']:>+8.1f} {_rel(g):>15}  {c['source']}")
    for t in tl.get("audio_tracks", []):
        kind = "voice" if t["type"] in VOICE_TYPES else t["type"]
        g = gain_for(kind, t["source"], mix, dialogue, float(t.get("gain_db") or 0))
        note = " (peak estimate)" if g["estimated"] else ""
        if kind == "music" and dialogue and music_ducked(mix):
            note += f" (dips to {g['target_lufs'] - mix['duck_db'] - REF_LUFS:+.1f} under speech)"
        print(f"{t['id'][:28]:28} {t['type']:10} {_n(g['source_lufs']):>11} {g['gain_db']:>+8.1f} {_rel(g):>15}{note}")


def _n(v):
    return "n/a" if v is None else f"{v:.1f}"


def _rel(g):
    return "n/a" if g["target_lufs"] is None else f"{g['target_lufs'] - REF_LUFS:+.1f} dB"


def cmd_preview_color(a) -> Path:
    """Still frame: original, corrected, and each look side by side (contact sheet)."""
    tl = None if a.source else _timeline(a.timeline)[1]
    if a.source:
        src, t = resolve_path(a.source), a.time
        base = {"correct": "auto"}
    else:
        clips = [c for c in tl["clips"] if not is_inside(resolve_path(c["source"]), DIRS["assets"])] or tl["clips"]
        c = clips[0]
        src = resolve_path(c["source"])
        from common import parse_time
        t = a.time if a.time is not None else (parse_time(c["in"]) + parse_time(c["out"])) / 2
        base = dict(tl["project"].get("color") or {"correct": "auto"})
    looks = [x.strip() for x in (a.looks or "natural,warm,cinematic,vibrant,moody,film").split(",") if x.strip()]
    variants = [("original", None), ("corrected", {**DEFAULT_COLOR, **base, "look": "none", "correct": "auto"})]
    variants += [(lk, {**DEFAULT_COLOR, **base, "look": lk}) for lk in looks]
    outdir = PROJECT_FILES / "color_preview"
    outdir.mkdir(parents=True, exist_ok=True)
    tiles = []
    for label, color in variants:
        vf = ["scale=480:-2"]
        if color:
            vf += color_filters(color, src)[0]
        vf += ["format=yuv420p", f"drawtext=text='{label}':x=12:y=12:fontsize=26:fontcolor=white:box=1:boxcolor=black@0.6:boxborderw=6"]
        tile = outdir / f"_{label}.png"
        run([find_tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{t or 0:.3f}", "-i", src,
             "-frames:v", "1", "-vf", ",".join(vf), tile], log, cwd=PROJECT_ROOT)
        tiles.append(tile)
    cols = min(4, len(tiles))
    inputs = sum((["-i", str(x)] for x in tiles), [])
    pads = "".join(f"[{i}:v]" for i in range(len(tiles)))
    positions = "|".join(f"{'+'.join(['w0'] * (i % cols)) or '0'}_{'+'.join(['h0'] * (i // cols)) or '0'}"
                         for i in range(len(tiles)))
    sheet = outdir / f"{Path(src).stem}_looks.jpg"
    run([find_tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", *inputs, "-filter_complex",
         f"{pads}xstack=inputs={len(tiles)}:layout={positions}:fill=black", "-frames:v", "1", "-q:v", "3", sheet], log)
    for x in tiles:
        x.unlink(missing_ok=True)
    print(f"Colour preview: {rel(sheet)}  (frame at {t or 0:.2f}s of {rel(src)})")
    return sheet


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--timeline", default="project_files/timeline.json")
    sub = ap.add_subparsers(dest="cmd", required=True)
    q = sub.add_parser("questions", help="questions to ask the user before an edit")
    q.add_argument("--style")
    sub.add_parser("show")
    sub.add_parser("looks")
    sub.add_parser("measure")
    s = sub.add_parser("set")
    add_finishing_args(s)
    vc = sub.add_parser("voice-check", help="check the speaker's level, noise, evenness and clipping")
    vc.add_argument("files", nargs="*", help="audio/video files (default: speaker sources in the timeline)")
    pc = sub.add_parser("preview-color")
    pc.add_argument("--looks", help="comma separated looks (default: natural,warm,cinematic,vibrant,moody,film)")
    pc.add_argument("--source", help="media file (default: first footage clip in the timeline)")
    pc.add_argument("--time", type=float, help="seconds into the source")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "questions":
            from config import load_config
            from styles import load_style
            name = a.style or load_config().get("style")
            print(questions_text(load_style(name) if name else None))
        elif a.cmd == "show":
            print(show_text(_timeline(a.timeline)[1]))
        elif a.cmd == "looks":
            print("Colour looks (--look):")
            for k, v in LOOKS.items():
                print(f"  {k:13} {v['about']}")
            print("Mix presets (--mix):")
            for k, v in MIX_PRESETS.items():
                print(f"  {k:13} music {v['music_db']:+g} dB, SFX {v['sfx_db']:+g} dB, duck {v['duck_db']:g} dB - {v['about']}")
        elif a.cmd == "measure":
            cmd_measure(a)
        elif a.cmd == "voice-check":
            cmd_voice_check(a)
        elif a.cmd == "set":
            cmd_set(a)
        else:
            cmd_preview_color(a)
        return 0
    except EngineError as exc:
        log.error(str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
