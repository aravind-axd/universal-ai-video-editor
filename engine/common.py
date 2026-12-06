"""Shared helpers for the AI Video Editor engine.

Everything that touches the filesystem, FFmpeg/FFprobe or logging goes through
this module so that the safety rules (never overwrite sources, exports only in
output/, log every operation) are enforced in one place.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Sequence

ENGINE_DIR = Path(__file__).resolve().parent
# AVE_PROJECT_ROOT lets tests run against a sandbox copy of the project layout.
PROJECT_ROOT = Path(os.environ.get("AVE_PROJECT_ROOT", ENGINE_DIR.parent)).resolve()

FOLDER_NAMES = (
    "reference", "raw_footage", "voiceovers", "sound_effects",
    "music", "assets", "output", "project_files",
)
DIRS = {name: PROJECT_ROOT / name for name in FOLDER_NAMES}
# Folders holding original media. The engine never writes into these.
SOURCE_DIR_NAMES = ("reference", "raw_footage", "voiceovers", "sound_effects", "music")
OUTPUT_DIR = DIRS["output"]
PROJECT_FILES = DIRS["project_files"]
LOG_DIR = PROJECT_FILES / "logs"

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".mts", ".m2ts", ".wmv", ".flv", ".mxf"}
AUDIO_EXTS = {".wav", ".mp3", ".aac", ".m4a", ".flac", ".ogg", ".opus", ".wma", ".aif", ".aiff"}


class EngineError(Exception):
    """A user-facing error (missing file, invalid timestamp, failed command)."""


# --------------------------------------------------------------------------- logging

_LOGGING_READY = False


def get_logger(name: str) -> logging.Logger:
    """Return a logger that writes to the console and project_files/logs/engine.log."""
    global _LOGGING_READY
    if not _LOGGING_READY:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        root = logging.getLogger("ave")
        root.setLevel(logging.INFO)
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
        fh = logging.FileHandler(LOG_DIR / "engine.log", encoding="utf-8")
        fh.setFormatter(fmt)
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(logging.Formatter("[%(levelname)s] %(message)s"))
        root.addHandler(fh)
        root.addHandler(sh)
        root.propagate = False
        _LOGGING_READY = True
    return logging.getLogger(f"ave.{name}")


# --------------------------------------------------------------------------- tools

def find_tool(name: str) -> str:
    """Locate ffmpeg / ffprobe. FFMPEG_BIN / FFPROBE_BIN env vars take priority."""
    env = os.environ.get(f"{name.upper()}_BIN")
    if env and Path(env).is_file():
        return env
    found = shutil.which(name)
    if not found:
        raise EngineError(f"'{name}' was not found on PATH. Run install.bat and restart the terminal.")
    return found


def run(cmd: Sequence[str], log: logging.Logger, cwd: Path | None = None,
        check: bool = True) -> subprocess.CompletedProcess:
    """Run a command, log it, and raise EngineError with the stderr tail on failure."""
    cmd = [str(c) for c in cmd]
    log.info("RUN: %s", subprocess.list2cmdline(cmd))
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", cwd=str(cwd) if cwd else None)
    if check and proc.returncode != 0:
        tail = "\n".join((proc.stderr or "").strip().splitlines()[-25:])
        log.error("Command failed (exit %s):\n%s", proc.returncode, tail)
        raise EngineError(f"{Path(cmd[0]).name} failed (exit {proc.returncode}):\n{tail}")
    return proc


# --------------------------------------------------------------------------- paths

def resolve_path(p: str | Path) -> Path:
    """Resolve a path; relative paths are relative to the project root."""
    path = Path(p)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.resolve()


def rel(p: str | Path) -> str:
    """Project-relative POSIX path when possible (used in JSON/reports)."""
    path = Path(p).resolve()
    try:
        return path.relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return str(path)


def require_file(p: str | Path, what: str = "file") -> Path:
    path = resolve_path(p)
    if not path.is_file():
        raise EngineError(f"Missing {what}: {p} (looked for {path})")
    return path


def is_inside(path: Path, folder: Path) -> bool:
    try:
        path.resolve().relative_to(folder.resolve())
        return True
    except ValueError:
        return False


def assert_safe_output(path: Path, inputs: Iterable[Path] = (), must_be_in: Path | None = None) -> None:
    """Refuse to write into source folders, over an input file, or outside must_be_in."""
    path = path.resolve()
    for name in SOURCE_DIR_NAMES:
        if is_inside(path, DIRS[name]):
            raise EngineError(f"Refusing to write into source folder '{name}/': {path}")
    for src in inputs:
        if Path(src).resolve() == path:
            raise EngineError(f"Refusing to overwrite an input file: {path}")
    if must_be_in is not None and not is_inside(path, must_be_in):
        raise EngineError(f"Output must be inside {must_be_in}: {path}")


def unique_path(path: Path) -> Path:
    """Return path, or path with _v2, _v3 ... appended if it already exists."""
    if not path.exists():
        return path
    n = 2
    while True:
        candidate = path.with_name(f"{path.stem}_v{n}{path.suffix}")
        if not candidate.exists():
            return candidate
        n += 1


def safe_stem(path: Path) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", Path(path).stem).strip("_") or "media"


def expand_media(paths: Iterable[str | Path], exts: set[str]) -> list[Path]:
    """Expand files and folders into a sorted list of media files."""
    out: list[Path] = []
    for p in paths:
        path = resolve_path(p)
        if path.is_dir():
            out.extend(sorted(f for f in path.rglob("*") if f.suffix.lower() in exts))
        elif path.is_file():
            out.append(path)
        else:
            raise EngineError(f"Not found: {p}")
    return out


# --------------------------------------------------------------------------- time

_TS_RE = re.compile(r"^\d+(?::\d{1,2}){0,2}(?:\.\d+)?$")


def parse_time(value: Any, what: str = "timestamp") -> float:
    """Accept seconds (12.5) or timecodes (MM:SS(.ms) / HH:MM:SS(.ms))."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        sec = float(value)
    elif isinstance(value, str) and _TS_RE.match(value.strip()):
        sec = 0.0
        for part in value.strip().split(":"):
            sec = sec * 60 + float(part)
    else:
        raise EngineError(f"Invalid {what}: {value!r} (use seconds or HH:MM:SS.mmm)")
    if sec < 0:
        raise EngineError(f"Invalid {what}: {value!r} is negative")
    return sec


def fmt_ts(sec: float | None) -> str:
    if sec is None:
        return "-"
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


# --------------------------------------------------------------------------- json

def save_json(data: Any, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def load_json(path: str | Path) -> Any:
    p = require_file(path, "JSON file")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise EngineError(f"Invalid JSON in {p}: {exc}") from exc


# --------------------------------------------------------------------------- probing

def _fps(rate: str | None) -> float | None:
    if not rate or rate in ("0/0", "0"):
        return None
    try:
        if "/" in rate:
            n, d = rate.split("/")
            return round(float(n) / float(d), 6) if float(d) else None
        return float(rate)
    except ValueError:
        return None


def _num(v: Any, cast=float):
    try:
        return cast(v)
    except (TypeError, ValueError):
        return None


def probe_media(path: str | Path, log: logging.Logger) -> dict:
    """Return normalised metadata for a media file using ffprobe."""
    p = require_file(path, "media file")
    proc = run([find_tool("ffprobe"), "-v", "error", "-show_format", "-show_streams",
                "-of", "json", p], log)
    data = json.loads(proc.stdout or "{}")
    fmt = data.get("format", {})
    streams = data.get("streams", [])
    vstreams = [s for s in streams if s.get("codec_type") == "video"
                and not s.get("disposition", {}).get("attached_pic")]
    astreams = [s for s in streams if s.get("codec_type") == "audio"]

    video = None
    if vstreams:
        v = vstreams[0]
        rotation = 0
        for sd in v.get("side_data_list", []) or []:
            if "rotation" in sd:
                rotation = int(sd["rotation"])
        if not rotation and "rotate" in v.get("tags", {}):
            rotation = int(v["tags"]["rotate"])
        video = {
            "codec": v.get("codec_name"),
            "profile": v.get("profile"),
            "width": v.get("width"),
            "height": v.get("height"),
            "display_aspect_ratio": v.get("display_aspect_ratio"),
            "pix_fmt": v.get("pix_fmt"),
            "fps": _fps(v.get("avg_frame_rate")) or _fps(v.get("r_frame_rate")),
            "r_frame_rate": v.get("r_frame_rate"),
            "nb_frames": _num(v.get("nb_frames"), int),
            "duration": _num(v.get("duration")),
            "bit_rate": _num(v.get("bit_rate"), int),
            "rotation": rotation,
            "field_order": v.get("field_order"),
        }
    audio = [{
        "index": a.get("index"),
        "codec": a.get("codec_name"),
        "sample_rate": _num(a.get("sample_rate"), int),
        "channels": a.get("channels"),
        "channel_layout": a.get("channel_layout"),
        "bit_rate": _num(a.get("bit_rate"), int),
        "duration": _num(a.get("duration")),
        "language": a.get("tags", {}).get("language"),
    } for a in astreams]

    duration = _num(fmt.get("duration"))
    if duration is None:
        durs = [d for d in [video and video["duration"]] + [a["duration"] for a in audio] if d]
        duration = max(durs) if durs else None

    return {
        "file": rel(p),
        "abs_path": str(p),
        "container": fmt.get("format_name"),
        "duration": duration,
        "size_bytes": _num(fmt.get("size"), int),
        "bit_rate": _num(fmt.get("bit_rate"), int),
        "has_video": video is not None,
        "has_audio": bool(audio),
        "video": video,
        "audio": audio,
    }


def ffmpeg_detect(path: Path, filter_args: list[str], log: logging.Logger) -> str:
    """Run ffmpeg with analysis filters and return stderr (filters print there)."""
    cmd = [find_tool("ffmpeg"), "-hide_banner", "-nostats", "-i", path] + filter_args + ["-f", "null", "-"]
    return run(cmd, log).stderr or ""


def detect_silences(path: str | Path, log: logging.Logger, noise_db: float = -35.0,
                    min_duration: float = 0.5) -> list[dict]:
    """Silence intervals using FFmpeg silencedetect."""
    p = require_file(path, "media file")
    meta = probe_media(p, log)
    if not meta["has_audio"]:
        return []
    err = ffmpeg_detect(p, ["-vn", "-af", f"silencedetect=n={noise_db}dB:d={min_duration}"], log)
    out, start = [], None
    for line in err.splitlines():
        m = re.search(r"silence_start:\s*(-?[\d.]+)", line)
        if m:
            start = max(0.0, float(m.group(1)))
            continue
        m = re.search(r"silence_end:\s*([\d.]+)", line)
        if m and start is not None:
            end = float(m.group(1))
            out.append({"start": round(start, 3), "end": round(end, 3), "duration": round(end - start, 3)})
            start = None
    if start is not None and meta["duration"]:
        end = meta["duration"]
        out.append({"start": round(start, 3), "end": round(end, 3), "duration": round(end - start, 3)})
    return out


def detect_black(path: str | Path, log: logging.Logger, min_duration: float = 0.5,
                 pix_th: float = 0.10) -> list[dict]:
    """Black intervals using FFmpeg blackdetect."""
    p = require_file(path, "media file")
    err = ffmpeg_detect(p, ["-an", "-vf", f"blackdetect=d={min_duration}:pix_th={pix_th}"], log)
    out = []
    for m in re.finditer(r"black_start:([\d.]+)\s+black_end:([\d.]+)\s+black_duration:([\d.]+)", err):
        out.append({"start": float(m.group(1)), "end": float(m.group(2)), "duration": float(m.group(3))})
    return out


def measure_loudness(path: str | Path, log: logging.Logger) -> dict | None:
    """Integrated loudness (LUFS), true peak (dBTP) and LRA via loudnorm analysis."""
    p = require_file(path, "media file")
    if not probe_media(p, log)["has_audio"]:
        return None
    err = ffmpeg_detect(p, ["-vn", "-af", "loudnorm=print_format=json"], log)
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", err, re.S)
    if not m:
        log.warning("Could not parse loudness for %s", p)
        return None
    raw = json.loads(m.group(0))

    def f(key):
        try:
            return float(raw[key])
        except (KeyError, ValueError):
            return None  # "-inf" for digital silence
    return {"integrated_lufs": f("input_i"), "true_peak_dbtp": f("input_tp"),
            "lra": f("input_lra"), "threshold": f("input_thresh")}
