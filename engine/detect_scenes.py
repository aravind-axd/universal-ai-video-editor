"""Detect scene boundaries (cuts) with PySceneDetect.

Examples:
  py engine/detect_scenes.py raw_footage/clip.mp4
  py engine/detect_scenes.py reference/ref.mp4 --detector adaptive
  py engine/detect_scenes.py raw_footage/clip.mp4 --threshold 20 --min-scene 1.0

Output: project_files/scenes/<name>.json
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from common import (PROJECT_FILES, EngineError, expand_media, fmt_ts, get_logger,
                    now_iso, probe_media, rel, require_file, safe_stem, save_json,
                    VIDEO_EXTS)

log = get_logger("detect_scenes")

DEFAULT_THRESHOLDS = {"content": 27.0, "adaptive": 3.0, "threshold": 12.0}


def _secs(tc) -> float:
    return float(tc.get_seconds())


def _make_detector(kind: str, threshold: float, min_frames: int):
    from scenedetect import AdaptiveDetector, ContentDetector, ThresholdDetector
    if kind == "content":
        return ContentDetector(threshold=threshold, min_scene_len=min_frames)
    if kind == "adaptive":
        return AdaptiveDetector(adaptive_threshold=threshold, min_scene_len=min_frames)
    if kind == "threshold":  # fades to/from black
        return ThresholdDetector(threshold=threshold, min_scene_len=min_frames)
    raise EngineError(f"Unknown detector '{kind}' (content | adaptive | threshold)")


def detect_scenes(video: str | Path, detector: str = "content", threshold: float | None = None,
                  min_scene_len: float = 0.5, save: bool = True) -> dict:
    from scenedetect import SceneManager, open_video

    src = require_file(video, "video")
    meta = probe_media(src, log)
    if not meta["has_video"]:
        raise EngineError(f"No video stream in {src}")
    threshold = threshold if threshold is not None else DEFAULT_THRESHOLDS.get(detector, 27.0)

    try:
        stream = open_video(str(src))
    except Exception as exc:  # OpenCV can fail on odd codecs/paths; PyAV is the fallback
        log.warning("OpenCV backend failed (%s); retrying with PyAV", exc)
        stream = open_video(str(src), backend="pyav")
    fps = float(stream.frame_rate)
    min_frames = max(1, round(min_scene_len * fps))

    log.info("Detecting scenes in %s (detector=%s threshold=%s)", rel(src), detector, threshold)
    sm = SceneManager()
    sm.add_detector(_make_detector(detector, threshold, min_frames))
    sm.detect_scenes(video=stream, show_progress=False)
    scene_list = sm.get_scene_list(start_in_scene=True)

    duration = meta["duration"] or 0.0
    scenes = []
    for i, (start, end) in enumerate(scene_list, 1):
        s, e = _secs(start), _secs(end)
        scenes.append({"index": i, "start": round(s, 3), "end": round(e, 3),
                       "duration": round(e - s, 3), "start_frame": start.get_frames(),
                       "end_frame": end.get_frames(), "start_tc": fmt_ts(s), "end_tc": fmt_ts(e)})
    if not scenes:
        scenes = [{"index": 1, "start": 0.0, "end": round(duration, 3), "duration": round(duration, 3),
                   "start_frame": 0, "end_frame": round(duration * fps), "start_tc": fmt_ts(0),
                   "end_tc": fmt_ts(duration)}]

    result = {
        "file": rel(src),
        "generated_at": now_iso(),
        "detector": detector,
        "threshold": threshold,
        "min_scene_len": min_scene_len,
        "fps": fps,
        "duration": duration,
        "scene_count": len(scenes),
        "cuts": [s["start"] for s in scenes[1:]],
        "average_shot_length": round(duration / len(scenes), 3) if scenes else None,
        "scenes": scenes,
    }
    if save:
        out = save_json(result, PROJECT_FILES / "scenes" / f"{safe_stem(src)}.json")
        result["saved_to"] = rel(out)
        log.info("%d scenes -> %s", len(scenes), rel(out))
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("videos", nargs="+", help="video files or folders")
    ap.add_argument("--detector", default="content", choices=list(DEFAULT_THRESHOLDS))
    ap.add_argument("--threshold", type=float)
    ap.add_argument("--min-scene", type=float, default=0.5, help="minimum scene length in seconds")
    a = ap.parse_args(argv)
    try:
        for v in expand_media(a.videos, VIDEO_EXTS):
            r = detect_scenes(v, a.detector, a.threshold, a.min_scene)
            print(f"{r['file']}: {r['scene_count']} scenes, cuts at {[fmt_ts(c) for c in r['cuts']]}")
        return 0
    except EngineError as exc:
        log.error(str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
