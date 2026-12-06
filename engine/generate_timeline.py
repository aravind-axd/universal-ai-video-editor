"""Build, validate and summarise the editable JSON timeline (project_files/timeline.json).

Clip sources (combine freely, order is kept):
  --clips raw_footage/a.mp4 "raw_footage/b.mp4@00:05-00:12.5"   whole file or file@in-out
  --from-scenes raw_footage/broll.mp4                             one clip per detected scene
  --remove-pauses raw_footage/talk.mp4                            cut silences out of a talking clip

Audio / captions:
  --voiceover voiceovers/vo.wav[@start]   --music music/bed.mp3 --music-volume 0.15 --duck
  --sfx sound_effects/whoosh.wav@3.2[@-3db]  (repeatable; optional per-SFX trim)

Mix levels and colour (see py engine/finishing.py --help):
  --mix balanced|voice_first|music_forward|punchy_sfx
  --voice-level 0 --music-level -16 --sfx-level -6 --duck-level 6     dB, relative to the voice
  --color-correct auto|none   --look cinematic --intensity 0.8   --temperature 5600 --saturation 1.1 ...
  --captions project_files/transcripts/talk.json --caption-media raw_footage/talk.mp4

Style:
  --style fast_reel            preset from engine/styles/ or styles/ (see py engine/styles.py list)
  --aspect 9:16                9:16 | 16:9 | 1:1 | 4:5 output shape (1080 wide / 1920x1080)
  --transition dissolve --transition-duration 0.4   --jump-zoom 1.12   --slow-zoom 1.08
  --width 1080 --height 1920 --fps 30 --fit cover
  Priority: command-line option > style > project_files/config.json > built-in default.

Other:
  --validate project_files/timeline.json      check a hand-edited timeline
  --summary  project_files/timeline.json      print the computed layout
"""
from __future__ import annotations

import argparse
import shutil
import sys
from datetime import datetime
from pathlib import Path

from common import (PROJECT_FILES, EngineError, detect_silences, fmt_ts, get_logger,
                    load_json, now_iso, parse_time, probe_media, rel, resolve_path,
                    safe_stem, save_json)
from config import load_config
from finishing import (add_finishing_args, build_color, build_mix, color_overrides, mix_overrides,
                       resolve_mix, show_text, validate_finishing)
from styles import ASPECTS, load_style

log = get_logger("generate_timeline")

TIMELINE_JSON = PROJECT_FILES / "timeline.json"
SCHEMA_VERSION = 1

XFADE_TRANSITIONS = {
    "fade", "fadeblack", "fadewhite", "dissolve", "wipeleft", "wiperight", "wipeup", "wipedown",
    "slideleft", "slideright", "slideup", "slidedown", "smoothleft", "smoothright", "smoothup",
    "smoothdown", "circleopen", "circleclose", "circlecrop", "rectcrop", "distance", "radial",
    "pixelize", "zoomin", "hblur", "fadegrays",
}
TRANSITIONS = {"cut"} | XFADE_TRANSITIONS
ZOOM_TYPES = {"none", "punch_in", "zoom_in", "zoom_out", "custom"}
EASINGS = {"linear", "ease_in_out"}
TRACK_TYPES = {"voiceover", "dialogue", "music", "sfx"}
CAPTION_ANIMATIONS = {"static", "word_highlight", "pop"}
CAPTION_POSITIONS = {"bottom", "center", "top"}
FITS = {"contain", "cover"}


def default_caption_style(height: int = 1080) -> dict:
    return {
        "font": "Arial", "font_size": max(24, round(height * 0.055)), "bold": True,
        "primary_colour": "#FFFFFF", "highlight_colour": "#FFD400", "emphasis_colour": "#00E5FF",
        "outline_colour": "#000000", "outline": 4, "shadow": 1,
        "position": "bottom", "margin_v": round(height * 0.1),
        "max_words_per_line": 4, "max_chars_per_line": 28, "uppercase": False,
        "animation": "word_highlight", "highlight_words": [], "emphasize_numbers": True,
        "fonts_dir": "assets/fonts",
    }


def new_timeline(width: int = 1920, height: int = 1080, fps: float = 30.0,
                 output: str = "final.mp4") -> dict:
    return {
        "version": SCHEMA_VERSION,
        "created_at": now_iso(),
        "project": {"width": width, "height": height, "fps": fps, "fit": "contain",
                    "background": "black", "fade_in": 0.0, "fade_out": 0.0,
                    "loudness_target": None, "output": output},
        "clips": [],
        "audio_tracks": [],
        "captions": {"enabled": False, "transcript": None, "media": None, "offset": 0.0,
                     "style": default_caption_style(height)},
        "notes": "",
    }


def zoom_spec(kind: str = "none", scale: float = 1.15, center=(0.5, 0.5), easing: str = "ease_in_out") -> dict:
    if kind == "none":
        return {"type": "none"}
    start, end = {"punch_in": (scale, scale), "zoom_in": (1.0, scale), "zoom_out": (scale, 1.0)}.get(kind, (1.0, scale))
    return {"type": kind, "start_scale": start, "end_scale": end, "center": list(center), "easing": easing}


def make_clip(source: str | Path, in_: float, out: float, **kw) -> dict:
    return {"id": None, "source": rel(resolve_path(source)), "in": round(in_, 3), "out": round(out, 3),
            "zoom": kw.get("zoom", {"type": "none"}),
            "transition_in": kw.get("transition_in", {"type": "cut", "duration": 0.0}),
            "keep_audio": kw.get("keep_audio", True), "volume": kw.get("volume", 1.0),
            "fit": kw.get("fit"), "label": kw.get("label", "")}


def make_track(kind: str, source: str | Path, start: float = 0.0, volume: float = 1.0, **kw) -> dict:
    t = {"id": None, "type": kind, "source": rel(resolve_path(source)), "start": round(start, 3),
         "in": kw.get("in", 0.0), "out": kw.get("out"), "volume": volume,
         "fade_in": kw.get("fade_in", 0.0), "fade_out": kw.get("fade_out", 0.0)}
    if kind == "music":
        t.update({"loop": kw.get("loop", True), "duck": kw.get("duck", False),
                  "duck_amount": kw.get("duck_amount", 8)})
    return t


def renumber(tl: dict) -> dict:
    for i, c in enumerate(tl["clips"], 1):
        c["id"] = f"clip_{i:03d}"
        c["order"] = i
    for i, t in enumerate(tl["audio_tracks"], 1):
        t["id"] = f"{t['type']}_{i:02d}"
    return tl


# --------------------------------------------------------------------------- layout

def frame_align(sec: float, fps: float) -> float:
    return round(sec * fps) / fps


def compute_layout(tl: dict) -> dict:
    """Timeline start/end of every clip, accounting for overlapping transitions."""
    fps = float(tl["project"]["fps"])
    placed, cursor = [], 0.0
    for i, c in enumerate(sorted(tl["clips"], key=lambda c: c.get("order", 0))):
        dur = frame_align(float(c["out"]) - float(c["in"]), fps)
        tr = c.get("transition_in") or {"type": "cut"}
        ttype = tr.get("type", "cut") if i > 0 else "cut"
        td = frame_align(float(tr.get("duration", 0) or 0), fps) if ttype != "cut" else 0.0
        start = cursor - td
        placed.append({"id": c["id"], "source": c["source"], "in": float(c["in"]), "out": float(c["in"]) + dur,
                       "start": round(start, 6), "end": round(start + dur, 6), "duration": dur,
                       "transition": ttype, "transition_duration": td, "clip": c})
        cursor = start + dur
    return {"clips": placed, "total": round(cursor, 6), "fps": fps}


# --------------------------------------------------------------------------- validation

_probe_cache: dict[str, dict] = {}


def _probe(path: Path) -> dict:
    key = str(path)
    if key not in _probe_cache:
        _probe_cache[key] = probe_media(path, log)
    return _probe_cache[key]


def validate_timeline(tl: dict, check_media: bool = True) -> tuple[list[str], list[str]]:
    errors, warnings = [], []
    p = tl.get("project", {})
    try:
        w, h, fps = int(p.get("width", 0)), int(p.get("height", 0)), float(p.get("fps", 0))
        if w <= 0 or h <= 0 or w % 2 or h % 2:
            errors.append(f"project width/height must be positive even numbers (got {w}x{h})")
        if not 1 <= fps <= 120:
            errors.append(f"project fps out of range: {fps}")
    except (TypeError, ValueError):
        errors.append("project width/height/fps must be numbers")
        fps = 30.0
    if p.get("fit", "contain") not in FITS:
        errors.append(f"project.fit must be one of {sorted(FITS)}")
    if not str(p.get("output", "")).lower().endswith((".mp4", ".mov", ".mkv")):
        errors.append("project.output must end in .mp4, .mov or .mkv")

    clips = sorted(tl.get("clips", []), key=lambda c: c.get("order", 0))
    if not clips:
        errors.append("timeline has no clips")
    prev_dur = None
    for i, c in enumerate(clips):
        cid = c.get("id") or f"clip #{i + 1}"
        try:
            cin, cout = parse_time(c.get("in", 0), f"{cid}.in"), parse_time(c.get("out"), f"{cid}.out")
        except EngineError as exc:
            errors.append(str(exc))
            continue
        if cout <= cin:
            errors.append(f"{cid}: out ({cout}) must be greater than in ({cin})")
            continue
        dur = cout - cin
        if dur < 1 / max(fps, 1):
            errors.append(f"{cid}: shorter than one frame")
        src = resolve_path(c.get("source", ""))
        if check_media:
            if not src.is_file():
                errors.append(f"{cid}: missing source file {c.get('source')}")
            else:
                meta = _probe(src)
                if not meta["has_video"]:
                    errors.append(f"{cid}: {c['source']} has no video stream")
                if meta["duration"] and cout > meta["duration"] + 0.05:
                    errors.append(f"{cid}: out {cout:.3f}s is beyond source duration {meta['duration']:.3f}s")
                if c.get("keep_audio", True) and not meta["has_audio"]:
                    warnings.append(f"{cid}: source has no audio; silence will be used")
        tr = c.get("transition_in") or {"type": "cut"}
        ttype = tr.get("type", "cut")
        if ttype not in TRANSITIONS:
            errors.append(f"{cid}: unknown transition '{ttype}'")
        elif ttype != "cut":
            td = float(tr.get("duration", 0) or 0)
            if i == 0:
                warnings.append(f"{cid}: transition on the first clip is ignored (use project.fade_in)")
            elif td <= 0:
                errors.append(f"{cid}: transition duration must be > 0")
            elif td >= dur or (prev_dur is not None and td >= prev_dur):
                errors.append(f"{cid}: transition {td}s is not shorter than both neighbouring clips")
        z = c.get("zoom") or {"type": "none"}
        if z.get("type", "none") not in ZOOM_TYPES:
            errors.append(f"{cid}: unknown zoom type '{z.get('type')}'")
        elif z.get("type") != "none":
            for k in ("start_scale", "end_scale"):
                if float(z.get(k, 1.0)) < 1.0 or float(z.get(k, 1.0)) > 4.0:
                    errors.append(f"{cid}: zoom {k} must be between 1.0 and 4.0")
            cx, cy = (z.get("center") or [0.5, 0.5])[:2]
            if not (0 <= cx <= 1 and 0 <= cy <= 1):
                errors.append(f"{cid}: zoom center must be within 0..1")
            if z.get("easing", "ease_in_out") not in EASINGS:
                errors.append(f"{cid}: zoom easing must be one of {sorted(EASINGS)}")
        if float(c.get("volume", 1.0)) < 0:
            errors.append(f"{cid}: volume must be >= 0")
        if c.get("fit") not in (None, *FITS):
            errors.append(f"{cid}: fit must be contain/cover")
        prev_dur = dur

    total = compute_layout(tl)["total"] if clips and not errors else None
    for t in tl.get("audio_tracks", []):
        tid = t.get("id") or t.get("source")
        if t.get("type") not in TRACK_TYPES:
            errors.append(f"{tid}: unknown track type '{t.get('type')}'")
        try:
            start = parse_time(t.get("start", 0), f"{tid}.start")
            tin = parse_time(t.get("in", 0), f"{tid}.in")
            tout = parse_time(t["out"], f"{tid}.out") if t.get("out") is not None else None
        except EngineError as exc:
            errors.append(str(exc))
            continue
        if tout is not None and tout <= tin:
            errors.append(f"{tid}: out must be greater than in")
        if float(t.get("volume", 1.0)) < 0:
            errors.append(f"{tid}: volume must be >= 0")
        src = resolve_path(t.get("source", ""))
        if check_media:
            if not src.is_file():
                errors.append(f"{tid}: missing audio file {t.get('source')}")
            else:
                meta = _probe(src)
                if not meta["has_audio"]:
                    errors.append(f"{tid}: {t['source']} has no audio stream")
                elif meta["duration"] and tin >= meta["duration"]:
                    errors.append(f"{tid}: in {tin}s is beyond file duration {meta['duration']:.2f}s")
        if total is not None and start >= total:
            warnings.append(f"{tid}: starts at {start}s, after the timeline ends ({total:.2f}s); it will be skipped")

    cap = tl.get("captions") or {}
    if cap.get("enabled"):
        if not cap.get("transcript") or not resolve_path(cap["transcript"]).is_file():
            errors.append(f"captions: transcript not found: {cap.get('transcript')}")
        st = cap.get("style", {})
        if st.get("animation", "word_highlight") not in CAPTION_ANIMATIONS:
            errors.append(f"captions: animation must be one of {sorted(CAPTION_ANIMATIONS)}")
        if st.get("position", "bottom") not in CAPTION_POSITIONS:
            errors.append(f"captions: position must be one of {sorted(CAPTION_POSITIONS)}")
        if cap.get("media"):
            m = rel(resolve_path(cap["media"]))
            used = {c["source"] for c in clips} | {t["source"] for t in tl.get("audio_tracks", [])}
            if m not in used:
                warnings.append(f"captions: media {m} is not used in the timeline; only 'offset' will be applied")
    fe, fw = validate_finishing(tl)
    return errors + fe, warnings + fw


def require_valid(tl: dict) -> list[str]:
    errors, warnings = validate_timeline(tl)
    for w in warnings:
        log.warning("timeline: %s", w)
    if errors:
        raise EngineError("Timeline is invalid:\n  - " + "\n  - ".join(errors))
    return warnings


# --------------------------------------------------------------------------- builders

def _split_spec(spec: str) -> list[str]:
    # "C:\x\file.mp4@1-5" -> ["C:\x\file.mp4", "1-5"]; '@' is not used in Windows drive syntax
    return spec.split("@")


def clips_from_spec(spec: str) -> list[dict]:
    parts = _split_spec(spec)
    src = resolve_path(parts[0])
    meta = _probe(src) if src.is_file() else None
    if meta is None:
        raise EngineError(f"Missing clip source: {parts[0]}")
    if len(parts) > 1 and parts[1]:
        if "-" not in parts[1]:
            raise EngineError(f"Clip range must look like in-out: {spec}")
        a, b = parts[1].split("-", 1)
        cin, cout = parse_time(a, "clip in"), parse_time(b, "clip out")
    else:
        cin, cout = 0.0, meta["duration"]
    if meta["duration"] and cout > meta["duration"] + 0.05:
        raise EngineError(f"{spec}: out {cout}s is beyond duration {meta['duration']:.2f}s")
    if cout <= cin:
        raise EngineError(f"{spec}: out must be greater than in")
    return [make_clip(src, cin, cout, label="manual")]


def clips_from_scenes(path: str, min_len: float = 0.8, max_len: float | None = None) -> list[dict]:
    src = resolve_path(path)
    sj = PROJECT_FILES / "scenes" / f"{safe_stem(src)}.json"
    if sj.is_file():
        scenes = load_json(sj)
    else:
        from detect_scenes import detect_scenes
        scenes = detect_scenes(src)
    clips = []
    for s in scenes["scenes"]:
        start, end = s["start"], s["end"]
        if end - start < min_len:
            continue
        if max_len and end - start > max_len:  # keep the middle of long shots
            mid = (start + end) / 2
            start, end = mid - max_len / 2, mid + max_len / 2
        clips.append(make_clip(src, start, end, label=f"scene {s['index']}"))
    log.info("%d clips from %d scenes of %s", len(clips), len(scenes["scenes"]), rel(src))
    return clips


def clips_from_pauses(path: str, pause: float = 0.6, pad: float = 0.12, min_seg: float = 0.4,
                      noise_db: float = -35.0) -> list[dict]:
    """Keep speech, drop pauses longer than `pause` seconds (jump-cut edit)."""
    src = resolve_path(path)
    meta = _probe(src)
    dur = meta["duration"]
    silences = detect_silences(src, log, noise_db, pause)
    speech, cursor = [], 0.0
    for s in silences:
        if s["start"] > cursor:
            speech.append([cursor, s["start"]])
        cursor = s["end"]
    if cursor < dur:
        speech.append([cursor, dur])
    padded = []
    for a, b in speech:
        a, b = max(0.0, a - pad), min(dur, b + pad)
        if padded and a <= padded[-1][1]:
            padded[-1][1] = max(padded[-1][1], b)
        else:
            padded.append([a, b])
    clips = [make_clip(src, a, b, label="speech") for a, b in padded if b - a >= min_seg]
    removed = dur - sum(c["out"] - c["in"] for c in clips)
    log.info("%s: %d speech segments kept, %.2fs of pauses removed", rel(src), len(clips), removed)
    return clips


def apply_jump_zoom(clips: list[dict], scale: float) -> None:
    """Alternate framing on consecutive cuts from the same source to hide jump cuts."""
    toggle = False
    for i, c in enumerate(clips):
        same = i > 0 and clips[i - 1]["source"] == c["source"]
        toggle = (not toggle) if same else False
        if toggle and c["zoom"].get("type") == "none":
            c["zoom"] = zoom_spec("punch_in", scale, (0.5, 0.45))


def apply_slow_zoom(clips: list[dict], scale: float, min_len: float = 3.0) -> None:
    for i, c in enumerate(clips):
        if c["zoom"].get("type") == "none" and c["out"] - c["in"] >= min_len:
            c["zoom"] = zoom_spec("zoom_in" if i % 2 == 0 else "zoom_out", scale)


def _project_from(source: Path) -> tuple[int, int, float]:
    v = _probe(source).get("video") or {}
    w, h = v.get("width") or 1920, v.get("height") or 1080
    if abs(v.get("rotation") or 0) in (90, 270):
        w, h = h, w
    fps = v.get("fps") or 30.0
    standard = [23.976, 24, 25, 29.97, 30, 50, 59.94, 60]
    fps = min(standard, key=lambda s: abs(s - fps))
    return w - w % 2, h - h % 2, fps


class _OrderedSource(argparse.Action):
    """Collect --clips / --from-scenes / --remove-pauses in command-line order."""

    def __call__(self, parser, namespace, values, option_string=None):
        items = getattr(namespace, "sources", None) or []
        items += [(self.dest, v) for v in values]
        setattr(namespace, "sources", items)


# argparse dest -> (style section, style key); used only when the option was not typed
STYLE_ARGS = {
    "aspect": ("format", "aspect"), "fit": ("format", "fit"), "fps": ("format", "fps"),
    "pause": ("pacing", "pause"), "pad": ("pacing", "pad"),
    "min_clip": ("pacing", "min_clip"), "max_clip": ("pacing", "max_clip"),
    "transition": ("transition", "type"), "transition_duration": ("transition", "duration"),
    "jump_zoom": ("zoom", "jump_zoom"), "slow_zoom": ("zoom", "slow_zoom"),
    "music_volume": ("audio", "music_volume"), "duck": ("audio", "duck"), "loudness": ("audio", "loudness"),
    "fade_in": ("audio", "fade_in"), "fade_out": ("audio", "fade_out"),
}
HARD_DEFAULTS = {
    "aspect": None, "fit": "contain", "fps": None, "pause": 0.6, "pad": 0.12, "min_clip": 0.8,
    "max_clip": None, "transition": "cut", "transition_duration": 0.4, "jump_zoom": None,
    "slow_zoom": None, "music_volume": 0.15, "duck": False, "loudness": None, "fade_in": 0.0, "fade_out": 0.0,
}


def resolve_settings(a) -> dict | None:
    """Fill options that were not typed: style first, then config.json, then built-in defaults."""
    cfg = load_config()
    style_name = a.style or cfg.get("style")
    style = load_style(style_name) if style_name else None
    from_config = {"aspect": cfg.get("aspect"), "loudness": cfg.get("loudness"),
                   "music_volume": (cfg.get("music") or {}).get("volume"),
                   "duck": (cfg.get("music") or {}).get("duck")}
    fit_chosen = a.fit is not None or bool(style and (style.get("format") or {}).get("fit"))
    for dest, (sec, key) in STYLE_ARGS.items():
        if getattr(a, dest) is not None:
            continue
        val = ((style or {}).get(sec) or {}).get(key)
        if val is None:
            val = from_config.get(dest)
        setattr(a, dest, HARD_DEFAULTS[dest] if val is None else val)
    if a.aspect and not fit_chosen:
        a.fit = "cover"        # a requested shape is filled, not letterboxed
    if style:
        log.info("Style '%s' applied (typed options override it)", style["name"])
    return style


def apply_style_captions(st: dict, style: dict | None, width: int, height: int) -> None:
    cs = dict((style or {}).get("captions") or {})
    ratio = cs.pop("font_size_ratio", None)
    if ratio:
        # size against the short side so vertical and widescreen captions read the same
        st["font_size"] = max(24, round(min(width, height) * ratio * (1.0 if height <= width else 1.5)))
    for k, v in cs.items():
        if v is not None:
            st[k] = v
    if height > width:
        st["margin_v"] = round(height * 0.16)   # clear of the app UI at the bottom of vertical video


def build_from_args(a) -> dict:
    typed_duck, typed_music_volume = a.duck, a.music_volume
    style = resolve_settings(a)
    mo = mix_overrides(a)
    if typed_duck and mo.get("duck") is None:
        mo["duck"] = True
    mix = build_mix(mo, style, load_config())
    mixing = resolve_mix({"mix": mix}) is not None
    if mixing and typed_music_volume is not None:
        log.warning("--music-volume is ignored with loudness gain staging; use --music-level (dB vs voice) "
                    "or --legacy-volumes")
    clips: list[dict] = []
    for kind, value in getattr(a, "sources", None) or []:
        if kind == "clips":
            clips += clips_from_spec(value)
        elif kind == "from_scenes":
            clips += clips_from_scenes(value, a.min_clip, a.max_clip)
        else:
            clips += clips_from_pauses(value, a.pause, a.pad)
    if not clips:
        raise EngineError("No clips. Use --clips, --from-scenes or --remove-pauses.")

    w, h, fps = _project_from(resolve_path(clips[0]["source"]))
    if a.aspect:
        w, h = ASPECTS[a.aspect]
    tl = new_timeline(a.width or w, a.height or h, a.fps or fps, a.output)
    if style:
        tl["style"] = style
    tl["project"]["fit"] = a.fit
    tl["project"]["fade_in"], tl["project"]["fade_out"] = a.fade_in, a.fade_out
    tl["project"]["loudness_target"] = a.loudness
    tl["project"]["mix"] = mix
    tl["project"]["color"] = build_color(color_overrides(a), style, load_config())

    for i, c in enumerate(clips):
        c["keep_audio"] = not a.mute_clips
        if i > 0 and a.transition != "cut":
            c["transition_in"] = {"type": a.transition, "duration": a.transition_duration}
    if a.jump_zoom:
        apply_jump_zoom(clips, a.jump_zoom)
    if a.slow_zoom:
        apply_slow_zoom(clips, a.slow_zoom)
    tl["clips"] = clips

    if a.voiceover:
        parts = _split_spec(a.voiceover)
        vo = make_track("voiceover", parts[0], parse_time(parts[1]) if len(parts) > 1 else 0.0,
                        1.0 if mixing else a.voiceover_volume)
        if mixing and a.voiceover_volume not in (None, 1.0):
            vo["gain_db"] = _vol_to_db(a.voiceover_volume)
        tl["audio_tracks"].append(vo)
    if a.music:
        tl["audio_tracks"].append(make_track("music", a.music, 0.0, 1.0 if mixing else a.music_volume, loop=True,
                                             duck=bool(mix.get("duck", True)) if mixing else a.duck,
                                             fade_in=1.0, fade_out=2.0))
    for spec in a.sfx or []:
        parts = _split_spec(spec)
        if len(parts) < 2:
            raise EngineError(f"--sfx needs a start time: file@seconds ({spec})")
        level = parts[2].strip().lower() if len(parts) > 2 else None
        if mixing:
            t = make_track("sfx", parts[0], parse_time(parts[1], "sfx start"), 1.0)
            if level:
                t["gain_db"] = float(level[:-2]) if level.endswith("db") else _vol_to_db(float(level))
        else:
            vol = float(level[:-2]) if level and level.endswith("db") else (float(level) if level else 0.8)
            t = make_track("sfx", parts[0], parse_time(parts[1], "sfx start"),
                           10 ** (vol / 20) if level and level.endswith("db") else vol)
        tl["audio_tracks"].append(t)
    if a.captions:
        st = tl["captions"]["style"]
        tl["captions"].update({"enabled": True, "transcript": rel(resolve_path(a.captions)),
                               "media": rel(resolve_path(a.caption_media)) if a.caption_media else None})
        apply_style_captions(st, style, tl["project"]["width"], tl["project"]["height"])
        for key, val in (("animation", a.caption_animation), ("position", a.caption_position),
                         ("font", a.font), ("font_size", a.font_size),
                         ("primary_colour", a.caption_colour), ("highlight_colour", a.highlight_colour)):
            if val is not None:
                st[key] = val
        if a.highlight_words:
            st["highlight_words"] = [w.strip() for w in a.highlight_words.split(",") if w.strip()]
    return renumber(tl)


def _vol_to_db(v: float) -> float:
    import math
    return round(20 * math.log10(v), 2) if v > 0 else -60.0


def save_timeline(tl: dict, out: Path) -> Path:
    if out.is_file():
        backup = out.with_name(f"{out.stem}.{datetime.now():%Y%m%d-%H%M%S}.bak.json")
        shutil.copy2(out, backup)
        log.info("Previous timeline backed up to %s", rel(backup))
    tl["updated_at"] = now_iso()
    return save_json(tl, out)


def summary(tl: dict) -> str:
    lay = compute_layout(tl)
    p = tl["project"]
    lines = [f"Project {p['width']}x{p['height']} @ {p['fps']} fps -> output/{p['output']}",
             f"Total duration: {fmt_ts(lay['total'])} ({lay['total']:.3f}s), {len(lay['clips'])} clips"]
    for c in lay["clips"]:
        z = c["clip"].get("zoom", {}).get("type", "none")
        tr = f"{c['transition']}({c['transition_duration']:.2f}s)" if c["transition"] != "cut" else "cut"
        lines.append(f"  {c['id']}  {fmt_ts(c['start'])}-{fmt_ts(c['end'])}  {c['source']} "
                     f"[{fmt_ts(c['in'])}-{fmt_ts(c['out'])}]  {tr}  zoom={z}")
    for t in tl.get("audio_tracks", []):
        lvl = f"gain_db={t['gain_db']:+g}" if t.get("gain_db") else f"vol={t['volume']}"
        lines.append(f"  {t['id']}  {t['type']}  {t['source']} @ {fmt_ts(float(t['start']))} {lvl}")
    if tl.get("captions", {}).get("enabled"):
        lines.append(f"  captions: {tl['captions']['transcript']} ({tl['captions']['style'].get('animation')})")
    lines.append(show_text(tl))
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--validate", metavar="TIMELINE")
    ap.add_argument("--summary", metavar="TIMELINE")
    ap.add_argument("--clips", nargs="+", action=_OrderedSource)
    ap.add_argument("--from-scenes", nargs="+", action=_OrderedSource)
    ap.add_argument("--remove-pauses", nargs="+", action=_OrderedSource)
    ap.add_argument("--style", help="style preset name (py engine/styles.py list)")
    ap.add_argument("--aspect", choices=sorted(ASPECTS), help="output shape, e.g. 9:16")
    ap.add_argument("--min-clip", type=float)
    ap.add_argument("--max-clip", type=float)
    ap.add_argument("--pause", type=float, help="pause length to remove (s), default 0.6")
    ap.add_argument("--pad", type=float, help="breathing room kept around speech (s), default 0.12")
    ap.add_argument("--transition", choices=sorted(TRANSITIONS))
    ap.add_argument("--transition-duration", type=float)
    ap.add_argument("--jump-zoom", type=float, help="punch-in scale for alternate jump cuts, e.g. 1.12")
    ap.add_argument("--slow-zoom", type=float, help="slow zoom scale on long clips, e.g. 1.08")
    ap.add_argument("--width", type=int)
    ap.add_argument("--height", type=int)
    ap.add_argument("--fps", type=float)
    ap.add_argument("--fit", choices=sorted(FITS))
    ap.add_argument("--fade-in", type=float)
    ap.add_argument("--fade-out", type=float)
    ap.add_argument("--loudness", type=float, help="target LUFS, e.g. -14")
    ap.add_argument("--mute-clips", action="store_true", help="drop the camera audio")
    ap.add_argument("--voiceover")
    ap.add_argument("--voiceover-volume", type=float, default=1.0)
    ap.add_argument("--music")
    ap.add_argument("--music-volume", type=float)
    ap.add_argument("--duck", action="store_true", default=None, help="duck music under dialogue")
    ap.add_argument("--sfx", action="append", help="file@start[@gain], gain as -3db (mix mode) or a volume")
    ap.add_argument("--captions", help="transcript JSON from transcribe_audio.py")
    ap.add_argument("--caption-media", help="media the transcript was made from")
    ap.add_argument("--caption-animation", choices=sorted(CAPTION_ANIMATIONS))
    ap.add_argument("--caption-position", choices=sorted(CAPTION_POSITIONS))
    ap.add_argument("--font")
    ap.add_argument("--font-size", type=int)
    ap.add_argument("--caption-colour")
    ap.add_argument("--highlight-colour")
    ap.add_argument("--highlight-words", help="comma separated words to emphasise")
    ap.add_argument("--output", default="final.mp4", help="file name inside output/")
    ap.add_argument("--out", default=str(TIMELINE_JSON), help="timeline JSON path")
    add_finishing_args(ap)
    a = ap.parse_args(argv)
    try:
        if a.validate or a.summary:
            tl = load_json(a.validate or a.summary)
            errors, warnings = validate_timeline(tl)
            for w in warnings:
                print(f"WARNING: {w}")
            for e in errors:
                print(f"ERROR: {e}")
            if not errors:
                print(summary(tl))
                print("Timeline is valid.")
            return 1 if errors else 0
        tl = build_from_args(a)
        require_valid(tl)
        out = save_timeline(tl, resolve_path(a.out))
        print(summary(tl))
        print(f"Timeline saved: {rel(out)}")
        return 0
    except EngineError as exc:
        log.error(str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
