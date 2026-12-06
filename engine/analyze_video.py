"""Analyse media: metadata (FFprobe) and, with --full, a complete editing analysis.

Examples:
  py engine/analyze_video.py raw_footage/clip.mp4             # metadata only
  py engine/analyze_video.py raw_footage --full               # every file in the folder
  py engine/analyze_video.py reference/ref.mp4 --full --model small --language en

--full adds: silences/pauses, scene cuts, transcript (Faster-Whisper), frames +
contact sheet, and a list of candidate moments (hooks, pauses, potential cuts).

Output: project_files/analysis.json (merged per file) and project_files/analysis_report.md
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from common import (AUDIO_EXTS, PROJECT_FILES, VIDEO_EXTS, EngineError, detect_silences,
                    expand_media, fmt_ts, get_logger, load_json, measure_loudness, now_iso,
                    probe_media, rel, save_json)

log = get_logger("analyze_video")

ANALYSIS_JSON = PROJECT_FILES / "analysis.json"
REPORT_MD = PROJECT_FILES / "analysis_report.md"


def analyze_metadata(path: str | Path) -> dict:
    meta = probe_media(path, log)
    log.info("Metadata: %s  %.2fs  video=%s  audio=%d stream(s)", meta["file"], meta["duration"] or 0,
             f"{meta['video']['width']}x{meta['video']['height']}@{meta['video']['fps']}" if meta["video"] else "none",
             len(meta["audio"]))
    return meta


def _candidate_moments(meta: dict, silences: list[dict], scenes: dict | None,
                       transcript: dict | None, pause_min: float) -> list[dict]:
    """Rule-based candidates for the editor to review. These are suggestions, not decisions."""
    moments = []
    for s in silences:
        if s["duration"] >= pause_min:
            moments.append({"time": s["start"], "end": s["end"], "type": "pause",
                            "reason": f"{s['duration']:.2f}s pause: candidate cut / tighten"})
    if scenes:
        for c in scenes.get("cuts", []):
            moments.append({"time": c, "type": "scene_cut", "reason": "visual scene change"})
    if transcript:
        segs = transcript.get("segments", [])
        for i, seg in enumerate(segs):
            text = seg["text"]
            reasons = []
            if i == 0:
                reasons.append("first spoken line (opening / hook position)")
            if text.rstrip().endswith("?"):
                reasons.append("question (possible hook)")
            if re.search(r"\d", text):
                reasons.append("contains a number / stat")
            if re.search(r"\b(secret|mistake|never|always|best|worst|how to|why|stop|imagine|here's)\b", text, re.I):
                reasons.append("attention keyword")
            if reasons:
                moments.append({"time": seg["start"], "end": seg["end"], "type": "hook_candidate",
                                "text": text, "reason": "; ".join(reasons)})
            if i + 1 < len(segs):
                gap = segs[i + 1]["start"] - seg["end"]
                if gap >= pause_min and not any(m["type"] == "pause" and abs(m["time"] - seg["end"]) < 0.5 for m in moments):
                    moments.append({"time": seg["end"], "end": segs[i + 1]["start"], "type": "pause",
                                    "reason": f"{gap:.2f}s gap between sentences"})
            moments.append({"time": seg["end"], "type": "sentence_end",
                            "reason": "clean cut point after a complete sentence"})
    return sorted(moments, key=lambda m: m["time"])


def analyze_full(path: Path, model: str = "base", language: str | None = None,
                 transcribe: bool = True, frames: bool = True, pause_min: float = 0.7) -> dict:
    meta = analyze_metadata(path)
    result = {"metadata": meta, "analyzed_at": now_iso()}

    if meta["has_audio"]:
        result["silences"] = detect_silences(path, log, -35, 0.4)
        result["loudness"] = measure_loudness(path, log)
    else:
        result["silences"], result["loudness"] = [], None

    scenes = None
    if meta["has_video"]:
        from detect_scenes import detect_scenes
        scenes = detect_scenes(path)
        result["scenes"] = {"file": scenes.get("saved_to"), "scene_count": scenes["scene_count"],
                            "cuts": scenes["cuts"], "average_shot_length": scenes["average_shot_length"]}
        if frames:
            from extract_frames import frames_and_sheet
            fr = frames_and_sheet(path, scenes=scenes if 1 < scenes["scene_count"] <= 24 else None)
            result["frames"] = {"count": len(fr["frames"]), "contact_sheet": fr["contact_sheet"],
                                "folder": str(Path(fr["frames"][0]["path"]).parent.as_posix()) if fr["frames"] else None}

    transcript = None
    if transcribe and meta["has_audio"]:
        from transcribe_audio import transcribe as run_whisper
        transcript = run_whisper(path, model, language)
        words = transcript.get("word_count") or len(transcript["text"].split())
        speech_time = sum(s["end"] - s["start"] for s in transcript["segments"]) or None
        result["transcript"] = {"file": transcript.get("saved_to"), "language": transcript["language"],
                                "segments": len(transcript["segments"]), "words": words,
                                "words_per_minute": round(words / speech_time * 60, 1) if speech_time else None,
                                "text": transcript["text"]}

    result["moments"] = _candidate_moments(meta, result["silences"], scenes, transcript, pause_min)
    return result


def write_report(analysis: dict) -> Path:
    lines = ["# Analysis Report", "", f"_Updated {now_iso()}_", ""]
    for key, item in analysis.get("files", {}).items():
        meta = item["metadata"]
        v = meta.get("video")
        lines += [f"## {key}", "",
                  f"- Duration: {fmt_ts(meta['duration'])} ({meta['duration'] or 0:.2f}s)",
                  f"- Video: {v['width']}x{v['height']} @ {v['fps']} fps, {v['codec']}, {v['pix_fmt']}" if v else "- Video: none",
                  "- Audio: " + (", ".join(f"{a['codec']} {a['sample_rate']}Hz {a['channels']}ch" for a in meta["audio"]) or "none")]
        if item.get("loudness"):
            ld = item["loudness"]
            lines.append(f"- Loudness: {ld['integrated_lufs']} LUFS, true peak {ld['true_peak_dbtp']} dBTP")
        if "scenes" in item:
            sc = item["scenes"]
            lines.append(f"- Scenes: {sc['scene_count']} (avg shot {sc['average_shot_length']}s); cuts at "
                         + (", ".join(fmt_ts(c) for c in sc["cuts"][:30]) or "none"))
        if item.get("frames", {}).get("contact_sheet"):
            lines.append(f"- Contact sheet: `{item['frames']['contact_sheet']}`")
        if "transcript" in item:
            tr = item["transcript"]
            lines += [f"- Transcript: `{tr['file']}` ({tr['language']}, {tr['words']} words, {tr['words_per_minute']} wpm)",
                      "", f"> {tr['text'][:1500]}"]
        if item.get("moments"):
            lines += ["", "| Time | Type | Notes |", "|---|---|---|"]
            for m in item["moments"]:
                end = f" -> {fmt_ts(m['end'])}" if m.get("end") else ""
                note = m["reason"] + (f' - "{m["text"]}"' if m.get("text") else "")
                lines.append(f"| {fmt_ts(m['time'])}{end} | {m['type']} | {note.replace('|', '/')} |")
        lines.append("")
    REPORT_MD.parent.mkdir(parents=True, exist_ok=True)
    REPORT_MD.write_text("\n".join(lines), encoding="utf-8")
    return REPORT_MD


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("media", nargs="+", help="files or folders")
    ap.add_argument("--full", action="store_true", help="scenes, silences, transcript, frames, moments")
    ap.add_argument("--model", default="base", help="Whisper model for --full")
    ap.add_argument("--language")
    ap.add_argument("--no-transcribe", action="store_true")
    ap.add_argument("--no-frames", action="store_true")
    ap.add_argument("--pause", type=float, default=0.7, help="min pause length to flag (s)")
    a = ap.parse_args(argv)
    try:
        files = expand_media(a.media, VIDEO_EXTS | AUDIO_EXTS)
        if not files:
            raise EngineError("No media files found")
        analysis = load_json(ANALYSIS_JSON) if ANALYSIS_JSON.is_file() else {}
        analysis.setdefault("files", {})
        for f in files:
            if a.full:
                item = analyze_full(f, a.model, a.language, not a.no_transcribe, not a.no_frames, a.pause)
            else:
                item = {"metadata": analyze_metadata(f), "analyzed_at": now_iso()}
            analysis["files"][rel(f)] = item
        analysis["updated_at"] = now_iso()
        save_json(analysis, ANALYSIS_JSON)
        report = write_report(analysis)
        print(f"Analysed {len(files)} file(s) -> {rel(ANALYSIS_JSON)}, {rel(report)}")
        return 0
    except EngineError as exc:
        log.error(str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
