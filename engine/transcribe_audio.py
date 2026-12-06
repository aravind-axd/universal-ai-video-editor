"""Transcribe speech with Faster-Whisper (segment + word-level timestamps).

Examples:
  py engine/transcribe_audio.py voiceovers/vo.wav
  py engine/transcribe_audio.py raw_footage/interview.mp4 --model small --language en

Output (project_files/transcripts/):  <name>.json  <name>.srt  <name>.txt
Models download from Hugging Face on first use: tiny, base, small, medium, large-v3.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from common import (AUDIO_EXTS, PROJECT_FILES, VIDEO_EXTS, EngineError, expand_media,
                    fmt_ts, get_logger, now_iso, probe_media, rel, require_file,
                    safe_stem, save_json)
from config import load_config

log = get_logger("transcribe_audio")


def _pick_device(device: str, compute_type: str | None) -> tuple[str, str]:
    if device == "auto":
        try:
            import ctranslate2
            device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
        except Exception:
            device = "cpu"
    return device, compute_type or ("float16" if device == "cuda" else "int8")


def transcribe(media: str | Path, model_size: str = "base", language: str | None = None,
               device: str = "auto", compute_type: str | None = None, word_timestamps: bool = True,
               vad: bool = True, beam_size: int = 5, save: bool = True) -> dict:
    from faster_whisper import WhisperModel

    src = require_file(media, "media")
    meta = probe_media(src, log)
    if not meta["has_audio"]:
        raise EngineError(f"No audio stream in {src}; nothing to transcribe")

    device, compute_type = _pick_device(device, compute_type)
    log.info("Transcribing %s (model=%s device=%s compute=%s)", rel(src), model_size, device, compute_type)
    model = WhisperModel(model_size, device=device, compute_type=compute_type)
    segments_iter, info = model.transcribe(str(src), language=language, beam_size=beam_size,
                                           word_timestamps=word_timestamps, vad_filter=vad)
    segments = []
    for seg in segments_iter:
        words = [{"word": w.word.strip(), "start": round(w.start, 3), "end": round(w.end, 3),
                  "probability": round(w.probability, 3)} for w in (seg.words or [])]
        segments.append({"id": seg.id, "start": round(seg.start, 3), "end": round(seg.end, 3),
                         "text": seg.text.strip(), "avg_logprob": round(seg.avg_logprob, 3),
                         "no_speech_prob": round(seg.no_speech_prob, 3), "words": words})

    result = {
        "file": rel(src),
        "generated_at": now_iso(),
        "model": model_size,
        "language": info.language,
        "language_probability": round(info.language_probability, 3),
        "duration": round(info.duration, 3),
        "word_timestamps": word_timestamps and any(s["words"] for s in segments),
        "word_count": sum(len(s["words"]) for s in segments) if word_timestamps else None,
        "text": " ".join(s["text"] for s in segments),
        "segments": segments,
    }
    if save:
        base = PROJECT_FILES / "transcripts" / safe_stem(src)
        save_json(result, base.with_suffix(".json"))
        base.with_suffix(".srt").write_text(to_srt(segments), encoding="utf-8")
        base.with_suffix(".txt").write_text(to_text(segments), encoding="utf-8")
        result["saved_to"] = rel(base.with_suffix(".json"))
        log.info("%d segments -> %s(.json/.srt/.txt)", len(segments), rel(base))
    return result


def _srt_ts(sec: float) -> str:
    return fmt_ts(sec).replace(".", ",")


def to_srt(segments: list[dict]) -> str:
    return "\n".join(f"{i}\n{_srt_ts(s['start'])} --> {_srt_ts(s['end'])}\n{s['text']}\n"
                     for i, s in enumerate(segments, 1))


def to_text(segments: list[dict]) -> str:
    return "\n".join(f"[{fmt_ts(s['start'])} - {fmt_ts(s['end'])}] {s['text']}" for s in segments) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("media", nargs="+", help="audio/video files or folders")
    ap.add_argument("--model", help="tiny|base|small|medium|large-v3 (default: config whisper.model)")
    ap.add_argument("--language", help="e.g. en (default: config whisper.language, else auto-detect)")
    ap.add_argument("--device", choices=["auto", "cpu", "cuda"], help="default: config whisper.device")
    ap.add_argument("--compute-type")
    ap.add_argument("--no-words", action="store_true", help="segment timestamps only")
    ap.add_argument("--no-vad", action="store_true", help="disable voice-activity filter")
    a = ap.parse_args(argv)
    try:
        wcfg = load_config().get("whisper") or {}
        a.model = a.model or wcfg.get("model") or "base"
        a.language = a.language or wcfg.get("language")
        a.device = a.device or wcfg.get("device") or "auto"
        for m in expand_media(a.media, VIDEO_EXTS | AUDIO_EXTS):
            r = transcribe(m, a.model, a.language, a.device, a.compute_type, not a.no_words, not a.no_vad)
            print(f"{r['file']}: {len(r['segments'])} segments, language={r['language']} -> {r.get('saved_to')}")
        return 0
    except EngineError as exc:
        log.error(str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
