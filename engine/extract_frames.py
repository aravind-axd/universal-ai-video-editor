"""Extract representative frames from a video and build a labelled contact sheet.

Examples:
  py engine/extract_frames.py raw_footage/clip.mp4                 # 12 evenly spaced frames
  py engine/extract_frames.py raw_footage/clip.mp4 --every 2       # one frame every 2 s
  py engine/extract_frames.py raw_footage/clip.mp4 --times 1.5,00:00:10.2
  py engine/extract_frames.py raw_footage/clip.mp4 --scenes        # middle frame of each detected scene
"""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import cv2
import numpy as np

from common import (PROJECT_FILES, EngineError, assert_safe_output, find_tool, fmt_ts,
                    get_logger, load_json, parse_time, probe_media, rel, require_file,
                    run, safe_stem)

log = get_logger("extract_frames")


def times_evenly(duration: float, count: int) -> list[float]:
    count = max(1, count)
    return [round(duration * (i + 0.5) / count, 3) for i in range(count)]


def times_every(duration: float, interval: float) -> list[float]:
    if interval <= 0:
        raise EngineError("--every must be > 0")
    n = int(duration // interval) + 1
    return [round(min(i * interval, max(0.0, duration - 0.05)), 3) for i in range(n)]


def times_from_scenes(scene_json: dict) -> list[float]:
    return [round((s["start"] + s["end"]) / 2, 3) for s in scene_json.get("scenes", [])]


def extract_frames(video: str | Path, times: list[float], out_dir: Path | None = None,
                   width: int = 480) -> list[dict]:
    """Grab one JPEG per timestamp. Returns [{time, timecode, path}]."""
    src = require_file(video, "video")
    meta = probe_media(src, log)
    if not meta["has_video"]:
        raise EngineError(f"No video stream in {src}")
    duration = meta["duration"] or 0
    out_dir = out_dir or PROJECT_FILES / "frames" / safe_stem(src)
    assert_safe_output(out_dir, [src])
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("frame_*.jpg"):
        old.unlink()

    ffmpeg = find_tool("ffmpeg")
    frames = []
    for i, t in enumerate(times, 1):
        if duration and t > duration:
            log.warning("Skipping %.3fs: beyond video duration %.3fs", t, duration)
            continue
        out = out_dir / f"frame_{i:03d}_{t:08.2f}s.jpg"
        run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{t:.3f}", "-i", src,
             "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "3", out], log)
        if not out.is_file():  # seeking to the very last frame can yield nothing
            run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-sseof", "-0.2", "-i", src,
                 "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "3", out], log)
        if out.is_file():
            frames.append({"time": t, "timecode": fmt_ts(t), "path": rel(out)})
        else:
            log.warning("No frame produced at %.3fs", t)
    log.info("Extracted %d frames to %s", len(frames), rel(out_dir))
    return frames


def _imread(path: Path):
    data = np.fromfile(str(path), dtype=np.uint8)  # works with non-ASCII paths on Windows
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


def contact_sheet(frames: list[dict], out_path: Path, columns: int = 4, title: str = "") -> Path:
    """Tile frames into one image with a timestamp under each."""
    from common import resolve_path
    imgs = []
    for f in frames:
        img = _imread(resolve_path(f["path"]))
        if img is not None:
            imgs.append((f["timecode"], img))
    if not imgs:
        raise EngineError("No frames available for a contact sheet")
    h, w = imgs[0][1].shape[:2]
    label_h = 28
    columns = max(1, min(columns, len(imgs)))
    rows = math.ceil(len(imgs) / columns)
    header = 36 if title else 0
    sheet = np.full((header + rows * (h + label_h), columns * w, 3), 24, np.uint8)
    if title:
        cv2.putText(sheet, title[:90], (8, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 1, cv2.LINE_AA)
    for i, (tc, img) in enumerate(imgs):
        img = cv2.resize(img, (w, h))
        r, c = divmod(i, columns)
        y, x = header + r * (h + label_h), c * w
        sheet[y:y + h, x:x + w] = img
        cv2.putText(sheet, tc, (x + 6, y + h + 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                    (230, 230, 230), 1, cv2.LINE_AA)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".jpg", sheet, [cv2.IMWRITE_JPEG_QUALITY, 88])
    if not ok:
        raise EngineError("Failed to encode contact sheet")
    buf.tofile(str(out_path))
    log.info("Contact sheet: %s", rel(out_path))
    return out_path


def frames_and_sheet(video: str | Path, count: int = 12, every: float | None = None,
                     times: list[float] | None = None, scenes: dict | None = None,
                     width: int = 480, columns: int = 4, sheet: bool = True) -> dict:
    src = require_file(video, "video")
    duration = probe_media(src, log)["duration"] or 0
    if times:
        ts = times
    elif scenes:
        ts = times_from_scenes(scenes)
    elif every:
        ts = times_every(duration, every)
    else:
        ts = times_evenly(duration, count)
    out_dir = PROJECT_FILES / "frames" / safe_stem(src)
    frames = extract_frames(src, ts, out_dir, width)
    result = {"file": rel(src), "frames": frames, "contact_sheet": None}
    if sheet and frames:
        cs = contact_sheet(frames, out_dir / "contact_sheet.jpg", columns, title=f"{src.name}  ({fmt_ts(duration)})")
        result["contact_sheet"] = rel(cs)
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("video")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--count", type=int, default=12, help="evenly spaced frames (default 12)")
    g.add_argument("--every", type=float, help="one frame every N seconds")
    g.add_argument("--times", help="comma separated timestamps")
    g.add_argument("--scenes", action="store_true", help="middle frame of each scene (uses project_files/scenes/<name>.json)")
    ap.add_argument("--width", type=int, default=480)
    ap.add_argument("--columns", type=int, default=4)
    ap.add_argument("--no-sheet", action="store_true")
    a = ap.parse_args(argv)
    try:
        times = [parse_time(t.strip()) for t in a.times.split(",")] if a.times else None
        scenes = None
        if a.scenes:
            sj = PROJECT_FILES / "scenes" / f"{safe_stem(Path(a.video))}.json"
            if not sj.is_file():
                raise EngineError(f"No scene file {rel(sj)}. Run detect_scenes.py first.")
            scenes = load_json(sj)
        res = frames_and_sheet(a.video, a.count, a.every, times, scenes, a.width, a.columns, not a.no_sheet)
        print(f"{len(res['frames'])} frames extracted. Contact sheet: {res['contact_sheet']}")
        return 0
    except EngineError as exc:
        log.error(str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
