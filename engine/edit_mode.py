"""Work out what kind of edit the footage calls for, from the audio that exists.

  py engine/edit_mode.py                 # scan the project folders, print mode + suggested commands
  py engine/edit_mode.py --min-speech 0.2

Modes
  talking_head     camera audio has speech  -> cut by speech, remove pauses, captions from camera audio
  voiceover_broll  narration in voiceovers/ (or project_files/generated_audio/) -> narration drives the edit,
                   camera audio muted, captions from the narration
  music_montage    no speech anywhere       -> music drives the edit (beat cutting arrives in Phase 3)

Speech is measured with the Silero voice-activity model bundled in faster-whisper (local, no download).
Also audits the audio folders: SFX sitting in music/ or songs sitting in sound_effects/ are reported.
Writes project_files/edit_mode.json.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from common import (AUDIO_EXTS, DIRS, PROJECT_FILES, VIDEO_EXTS, EngineError, expand_media,
                    get_logger, now_iso, probe_media, rel, safe_stem, save_json)
from config import load_config

log = get_logger("edit_mode")
OUT_JSON = PROJECT_FILES / "edit_mode.json"
GENERATED_AUDIO = PROJECT_FILES / "generated_audio"
SFX_WORDS = {"whoosh", "swoosh", "riser", "boom", "punch", "hit", "impact", "glitch", "downlifter",
             "uplifter", "suction", "click", "pop", "swipe", "transition", "sfx", "ding", "swish"}
MUSIC_MAX_SFX_LEN = 20.0     # shorter than this in music/ -> probably an SFX
SFX_MIN_MUSIC_LEN = 45.0     # longer than this in sound_effects/ -> probably a song


def speech_ratio(path) -> tuple[float, float]:
    """(seconds of speech, ratio of duration) using Silero VAD."""
    from faster_whisper.audio import decode_audio
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    sr = 16000
    audio = decode_audio(str(path), sampling_rate=sr)
    if len(audio) == 0:
        return 0.0, 0.0
    spans = get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=300), sampling_rate=sr)
    speech = sum(s["end"] - s["start"] for s in spans) / sr
    return round(speech, 2), round(speech / (len(audio) / sr), 3)


def _words(name: str) -> set[str]:
    return {w.lower() for w in re.split(r"[^A-Za-z]+", name) if w}


def _files(folder) -> list:
    return expand_media([folder], AUDIO_EXTS | VIDEO_EXTS) if folder.is_dir() else []


def scan(min_speech: float = 0.25) -> dict:
    raw, issues = [], []
    for f in _files(DIRS["raw_footage"]):
        meta = probe_media(f, log)
        if not meta["has_video"]:
            continue
        v = meta["video"] or {}
        w, h = v.get("width") or 0, v.get("height") or 0
        if abs(v.get("rotation") or 0) in (90, 270):
            w, h = h, w
        item = {"file": rel(f), "duration": round(meta["duration"] or 0, 2), "width": w, "height": h,
                "orientation": "vertical" if h > w else "horizontal" if w > h else "square",
                "has_audio": meta["has_audio"], "speech_seconds": 0.0, "speech_ratio": 0.0}
        if meta["has_audio"]:
            item["speech_seconds"], item["speech_ratio"] = speech_ratio(f)
        item["has_speech"] = item["speech_ratio"] >= min_speech
        raw.append(item)

    def audio_list(folder):
        out = []
        for f in _files(folder):
            meta = probe_media(f, log)
            if meta["has_audio"]:
                out.append({"file": rel(f), "name": f.stem, "duration": round(meta["duration"] or 0, 2)})
        return out

    voice = audio_list(DIRS["voiceovers"]) + audio_list(GENERATED_AUDIO)
    music = audio_list(DIRS["music"])
    sfx = audio_list(DIRS["sound_effects"])
    for m in music:
        if m["duration"] < MUSIC_MAX_SFX_LEN or _words(m["name"]) & SFX_WORDS:
            issues.append(f"music/ contains what looks like a sound effect: {m['file']} ({m['duration']}s) "
                          f"- move it to sound_effects/")
    for s in sfx:
        if s["duration"] > SFX_MIN_MUSIC_LEN:
            issues.append(f"sound_effects/ contains what looks like a music track: {s['file']} ({s['duration']}s) "
                          f"- move it to music/")
    real_music = [m for m in music if m["duration"] >= MUSIC_MAX_SFX_LEN and not _words(m["name"]) & SFX_WORDS]
    if not raw:
        issues.append("raw_footage/ has no video files")

    speakers = [r for r in raw if r["has_speech"]]
    if voice:
        mode, why = "voiceover_broll", f"narration found: {', '.join(v['file'] for v in voice)}"
    elif speakers:
        mode, why = "talking_head", f"speech in camera audio: {', '.join(r['file'] for r in speakers)}"
    else:
        mode, why = "music_montage", "no speech in the footage and no narration"
        if not real_music:
            issues.append("music_montage needs a background track: add a royalty-free song to music/ "
                          "(or record/generate a voiceover)")

    vertical = sum(r["orientation"] == "vertical" for r in raw) > len(raw) / 2 if raw else False
    cfg_style = load_config().get("style")
    suggested_style = cfg_style or {
        "talking_head": "podcast_clip" if vertical else "talking_head_clean",
        "voiceover_broll": "fast_reel" if vertical else "documentary",
        "music_montage": "fast_reel" if vertical else "cinematic_vlog",
    }[mode]

    result = {"generated_at": now_iso(), "mode": mode, "reason": why, "suggested_style": suggested_style,
              "orientation": "vertical" if vertical else "horizontal", "raw_footage": raw,
              "voiceovers": voice, "music": real_music, "sound_effects_count": len(sfx),
              "reference_count": len(_files(DIRS["reference"])), "issues": issues,
              "next_steps": next_steps(mode, raw, voice, real_music, suggested_style)}
    save_json(result, OUT_JSON)
    log.info("Edit mode: %s (%s)", mode, why)
    return result


def next_steps(mode: str, raw: list, voice: list, music: list, style: str) -> list[str]:
    steps, args = [], [f"--style {style}"]
    q = lambda p: f'"{p}"' if " " in p else p   # noqa: E731
    if mode == "talking_head":
        talk = [r for r in raw if r["has_speech"]]
        broll = [r for r in raw if not r["has_speech"]]
        steps.append("py engine/transcribe_audio.py " + " ".join(q(r["file"]) for r in talk))
        args.append("--remove-pauses " + " ".join(q(r["file"]) for r in talk))
        if broll:
            args.append("--from-scenes " + " ".join(q(r["file"]) for r in broll))
        main = talk[0]["file"]
        args.append(f"--captions project_files/transcripts/{safe_stem(Path(main))}.json "
                    f"--caption-media {q(main)}")
    elif mode == "voiceover_broll":
        vo = voice[0]["file"]
        steps.append(f"py engine/transcribe_audio.py {q(vo)}")
        args += ["--from-scenes " + " ".join(q(r["file"]) for r in raw), "--mute-clips",
                 f"--voiceover {q(vo)}",
                 f"--captions project_files/transcripts/{safe_stem(Path(vo))}.json "
                 f"--caption-media {q(vo)}"]
    else:
        args += ["--from-scenes " + " ".join(q(r["file"]) for r in raw), "--mute-clips"]
    if music:
        args.append(f"--music {q(music[0]['file'])}")
    steps.append("py engine/generate_timeline.py " + " ".join(args))
    steps.append("py engine/render_video.py --preview   # then: py engine/render_video.py")
    return steps


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--min-speech", type=float, default=0.25,
                    help="share of a clip that must be speech to count as talking (default 0.25)")
    a = ap.parse_args(argv)
    try:
        r = scan(a.min_speech)
        print(f"Mode: {r['mode']}  ({r['reason']})")
        print(f"Footage: {len(r['raw_footage'])} clip(s), mostly {r['orientation']}; suggested style: {r['suggested_style']}")
        for c in r["raw_footage"]:
            audio = f"speech {c['speech_ratio']:.0%}" if c["has_audio"] else "no audio"
            print(f"  {c['file']}  {c['width']}x{c['height']}  {c['duration']}s  {audio}")
        print(f"Voiceovers: {len(r['voiceovers'])}  Music tracks: {len(r['music'])}  "
              f"SFX: {r['sound_effects_count']}  References: {r['reference_count']}")
        for i in r["issues"]:
            print(f"ISSUE: {i}")
        from finishing import analyze_voice
        speakers = [v["file"] for v in r["voiceovers"]] + [c["file"] for c in r["raw_footage"] if c.get("has_speech")]
        for src in speakers:
            vc = analyze_voice(src)
            for issue in (vc or {}).get("issues", []):
                print(f"VOICE {src}: {issue}")
        print("Suggested commands:")
        for s in r["next_steps"]:
            print(f"  {s}")
        from finishing import questions_text
        from styles import load_style
        try:
            print(questions_text(load_style(r["suggested_style"])))
        except EngineError:
            print(questions_text(None))
        print(f"Saved {rel(OUT_JSON)}")
        return 0
    except EngineError as exc:
        log.error(str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
