"""Verify a rendered video and write a QC report.

  py engine/quality_check.py output/final.mp4
  py engine/quality_check.py output/final.mp4 --timeline project_files/timeline.json

Checks: file integrity (full decode), video/audio streams, resolution, frame rate,
duration vs timeline, A/V stream length match, black frames, long silences,
loudness and true peak, missing timeline media, and (when rendered with mix levels) voice
clarity: the speaker vs music+SFX while speaking, measured on stems from the render.
Status: PASS / WARN / FAIL. Exit code 2 on FAIL.
Output: project_files/qc/<name>_qc.json and .md
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from common import (PROJECT_FILES, EngineError, detect_black, detect_silences, find_tool,
                    fmt_ts, get_logger, load_json, measure_loudness, now_iso, probe_media,
                    rel, require_file, run, safe_stem, save_json)

log = get_logger("quality_check")


def _expected_black(tl: dict | None, layout: dict | None) -> list[tuple[float, float]]:
    """Windows where black is intentional (fades / fadeblack transitions)."""
    if not tl or not layout:
        return []
    win, p, total = [], tl["project"], layout["total"]
    if float(p.get("fade_in") or 0) > 0:
        win.append((0.0, float(p["fade_in"])))
    if float(p.get("fade_out") or 0) > 0:
        win.append((total - float(p["fade_out"]), total))
    for c in layout["clips"]:
        if c["transition"] in ("fadeblack", "fade") and c["transition_duration"]:
            win.append((c["start"], c["start"] + c["transition_duration"]))
    return win


def check_output(video: str | Path, tl: dict | None = None, black_min: float = 0.5,
                 silence_min: float = 2.0, save: bool = True, stems: dict | None = None,
                 voice_target: float | None = None) -> dict:
    """stems: {"voice": wav, "background": wav} written by the renderer -> adds the voice clarity check."""
    checks: list[dict] = []

    def add(name, status, detail):
        checks.append({"check": name, "status": status, "detail": detail})
        (log.error if status == "FAIL" else log.warning if status == "WARN" else log.info)("QC %s: %s - %s", status, name, detail)

    try:
        path = require_file(video, "rendered video")
    except EngineError as exc:
        return {"file": str(video), "status": "FAIL", "checks": [{"check": "file exists", "status": "FAIL", "detail": str(exc)}]}
    size = path.stat().st_size
    add("file exists", "PASS" if size > 0 else "FAIL", f"{size / 1_048_576:.2f} MB")

    meta = probe_media(path, log)
    v, auds = meta["video"], meta["audio"]

    proc = run([find_tool("ffmpeg"), "-hide_banner", "-v", "error", "-i", path, "-f", "null", "-"], log, check=False)
    errs = [l for l in (proc.stderr or "").splitlines() if l.strip()]
    add("decode integrity", "PASS" if proc.returncode == 0 and not errs else "FAIL",
        "decoded without errors" if not errs else f"{len(errs)} decode error(s): {errs[:3]}")

    add("video stream", "PASS" if v else "FAIL",
        f"{v['codec']} {v['width']}x{v['height']} @ {v['fps']} fps, {v['pix_fmt']}" if v else "no video stream")

    expected_audio = True
    layout = None
    if tl:
        from generate_timeline import compute_layout, validate_timeline
        errors, _ = validate_timeline(tl)
        missing = [e for e in errors if "missing" in e]
        add("timeline media", "FAIL" if missing else "PASS",
            "; ".join(missing) if missing else "all timeline sources present")
        if not errors:
            layout = compute_layout(tl)
        expected_audio = any(c.get("keep_audio", True) for c in tl["clips"]) or bool(tl.get("audio_tracks"))

    if auds:
        a = auds[0]
        add("audio stream", "PASS", f"{a['codec']} {a['sample_rate']} Hz, {a['channels']} ch")
    else:
        add("audio stream", "FAIL" if expected_audio else "WARN", "no audio stream")

    if tl and v:
        p = tl["project"]
        ok = v["width"] == int(p["width"]) and v["height"] == int(p["height"])
        add("resolution", "PASS" if ok else "FAIL", f"{v['width']}x{v['height']} (expected {p['width']}x{p['height']})")
        fps_ok = v["fps"] is not None and abs(v["fps"] - float(p["fps"])) < 0.02
        add("frame rate", "PASS" if fps_ok else "FAIL", f"{v['fps']} (expected {p['fps']})")
    if layout and meta["duration"]:
        diff = abs(meta["duration"] - layout["total"])
        tol = max(0.1, 2 / float(tl["project"]["fps"]))
        add("duration", "PASS" if diff <= tol else ("WARN" if diff <= 0.5 else "FAIL"),
            f"{meta['duration']:.3f}s (timeline {layout['total']:.3f}s, diff {diff:.3f}s)")

    if v and auds and v.get("duration") and auds[0].get("duration"):
        d = abs(v["duration"] - auds[0]["duration"])
        add("A/V stream length", "PASS" if d <= 0.1 else "WARN",
            f"video {v['duration']:.3f}s vs audio {auds[0]['duration']:.3f}s (diff {d:.3f}s)")

    if v:
        blacks = detect_black(path, log, black_min)
        expected = _expected_black(tl, layout)
        unexpected = [b for b in blacks if not any(b["start"] >= s - 0.15 and b["end"] <= e + 0.15 for s, e in expected)]
        add("black frames", "WARN" if unexpected else "PASS",
            ", ".join(f"{fmt_ts(b['start'])}-{fmt_ts(b['end'])}" for b in unexpected)
            or (f"none unexpected ({len(blacks)} intentional fade(s))" if blacks else "none"))

    if auds:
        silences = detect_silences(path, log, -50, silence_min)
        add("long silences", "WARN" if silences else "PASS",
            ", ".join(f"{fmt_ts(s['start'])}-{fmt_ts(s['end'])}" for s in silences) or f"none >= {silence_min}s")
        ld = measure_loudness(path, log)
        if ld and ld["integrated_lufs"] is not None:
            i, tp = ld["integrated_lufs"], ld["true_peak_dbtp"]
            notes = []
            if i < -30:
                notes.append("very quiet")
            elif i > -9:
                notes.append("very loud")
            if tp is not None and tp > -0.5:
                notes.append("true peak near clipping")
            add("loudness", "WARN" if notes else "PASS",
                f"{i} LUFS, true peak {tp} dBTP" + (f" ({', '.join(notes)})" if notes else ""))
            meta["loudness"] = ld
    if stems and all(Path(x).is_file() for x in stems.values()):
        from finishing import voice_clarity
        vc = voice_clarity(stems["voice"], stems["background"], voice_target)
        add("voice clarity", vc["status"], vc["detail"])
        meta["voice_clarity"] = {k: v for k, v in vc.items() if k not in ("status", "detail")}

    status = "FAIL" if any(c["status"] == "FAIL" for c in checks) else \
             "WARN" if any(c["status"] == "WARN" for c in checks) else "PASS"
    report = {"file": rel(path), "checked_at": now_iso(), "status": status, "metadata": meta,
              "expected_duration": layout["total"] if layout else None, "checks": checks}
    if save:
        base = PROJECT_FILES / "qc" / f"{safe_stem(path)}_qc"
        save_json(report, base.with_suffix(".json"))
        base.with_suffix(".md").write_text(to_markdown(report), encoding="utf-8")
        report["report_path"] = rel(base.with_suffix(".md"))
    log.info("QC %s for %s", status, rel(path))
    return report


def to_markdown(report: dict) -> str:
    lines = [f"# QC Report: {report['file']}", "", f"- Checked: {report['checked_at']}",
             f"- **Status: {report['status']}**", "", "| Check | Status | Detail |", "|---|---|---|"]
    lines += [f"| {c['check']} | {c['status']} | {str(c['detail']).replace('|', '/')} |" for c in report["checks"]]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("video")
    ap.add_argument("--timeline", help="timeline JSON to compare against")
    ap.add_argument("--black-min", type=float, default=0.5)
    ap.add_argument("--silence-min", type=float, default=2.0)
    a = ap.parse_args(argv)
    try:
        tl = load_json(a.timeline) if a.timeline else None
        r = check_output(a.video, tl, a.black_min, a.silence_min)
        print(to_markdown(r))
        print(f"Report: {r.get('report_path')}")
        return 2 if r["status"] == "FAIL" else 0
    except EngineError as exc:
        log.error(str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
