"""Render a timeline JSON to a finished video with FFmpeg.

  py engine/render_video.py                                   # project_files/timeline.json
  py engine/render_video.py --timeline project_files/timeline.json --output cut_v1.mp4
  py engine/render_video.py --preview                         # fast low-quality draft

Pipeline:
  1. Validate the timeline (missing files, bad timestamps -> stop).
  2. Render each clip to a frame-accurate intermediate (scale/fit, fps, zoom,
     audio normalised to 48 kHz stereo PCM) in project_files/render_cache/.
  3. One final FFmpeg pass: cuts/transitions (concat / xfade + acrossfade),
     audio tracks (voiceover, music with ducking, SFX), limiter/loudness,
     fades, burned-in ASS captions. H.264 + AAC into output/.
  4. Quality check + edit report (project_files/edit_report.md).

Source files are only read, never written. Existing exports are never
overwritten unless --overwrite is given (a _v2 suffix is used instead).
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

from common import (OUTPUT_DIR, PROJECT_FILES, PROJECT_ROOT, EngineError, assert_safe_output, find_tool,
                    fmt_ts, get_logger, load_json, now_iso, parse_time, probe_media, rel,
                    resolve_path, run, safe_stem, unique_path)
from finishing import (_enhance_mode, REF_LUFS, VOICE_TYPES, color_filters, db_to_lin, duck_params, gain_for,
                       has_dialogue, music_ducked, resolve_color, resolve_mix, voice_filters)
from generate_timeline import TIMELINE_JSON, compute_layout, require_valid

log = get_logger("render_video")

FPS_FRACTIONS = {23.976: "24000/1001", 29.97: "30000/1001", 59.94: "60000/1001"}


def fps_str(fps: float) -> str:
    for k, v in FPS_FRACTIONS.items():
        if abs(fps - k) < 0.01:
            return v
    return f"{fps:g}"


def _f(x: float) -> str:
    return f"{x:.6f}".rstrip("0").rstrip(".") or "0"


# --------------------------------------------------------------------------- clip pass

def zoom_filters(zoom: dict, w: int, h: int, fps: float, frames: int) -> list[str]:
    kind = (zoom or {}).get("type", "none")
    if kind == "none":
        return []
    s0, s1 = float(zoom.get("start_scale", 1.0)), float(zoom.get("end_scale", 1.0))
    cx, cy = (zoom.get("center") or [0.5, 0.5])[:2]
    if abs(s0 - s1) < 1e-6:  # static punch-in: crop + scale (sharp, no jitter)
        return [f"crop=w=trunc(iw/{_f(s0)}/2)*2:h=trunc(ih/{_f(s0)}/2)*2:x=(iw-ow)*{_f(cx)}:y=(ih-oh)*{_f(cy)}",
                f"scale={w}:{h}:flags=lanczos"]
    den = max(frames - 1, 1)
    prog = f"min(on/{den}\\,1)"
    ease = prog if zoom.get("easing") == "linear" else f"(1-cos(PI*{prog}))/2"
    z = f"{_f(s0)}+({_f(s1 - s0)})*{ease}"
    # upscale first so zoompan's integer crop positions don't visibly jitter
    return [f"scale={w * 2}:{h * 2}:flags=bicubic",
            f"zoompan=z={z}:x=(iw-iw/zoom)*{_f(cx)}:y=(ih-ih/zoom)*{_f(cy)}:d=1:s={w}x{h}:fps={fps_str(fps)}"]


def render_clip(item: dict, tl: dict, index: int, cache: Path, preset: str, crf: int,
                fin: dict | None = None) -> Path:
    """fin: {"mix": resolved mix or None, "dialogue": bool, "color_notes": dict to fill}."""
    fin = fin or {"mix": None, "dialogue": True, "color_notes": {}}
    c = item["clip"]
    p = tl["project"]
    w, h, fps = int(p["width"]), int(p["height"]), float(p["fps"])
    src = resolve_path(c["source"])
    meta = probe_media(src, log)
    dur = item["duration"]
    frames = round(dur * fps)
    fit = c.get("fit") or p.get("fit", "contain")
    bg = p.get("background", "black")

    vf = [f"fps={fps_str(fps)}", "tpad=stop_mode=clone:stop_duration=1"]
    if fit == "cover":
        vf += [f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=bicubic", f"crop={w}:{h}"]
    else:
        vf += [f"scale={w}:{h}:force_original_aspect_ratio=decrease:flags=bicubic",
               f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color={bg}"]
    vf += zoom_filters(c.get("zoom"), w, h, fps, frames)
    color = resolve_color(p, c)
    if color:
        cf, cinfo = color_filters(color, src)
        vf += cf
        fin["color_notes"].setdefault(c["source"], cinfo)
    vf += ["setsar=1", "format=yuv420p"]

    cmd = [find_tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y",
           "-ss", _f(item["in"]), "-t", _f(dur + 0.5), "-i", src]
    fade = min(0.01, dur / 4)
    declick = f"afade=t=in:d={_f(fade)},afade=t=out:st={_f(dur - fade)}:d={_f(fade)}"
    if c.get("keep_audio", True) and meta["has_audio"]:
        amap = "0:a:0"
        vol = float(c.get("volume", 1.0))
        level = f"volume={_f(vol)}"
        if fin["mix"] and vol > 0:   # gain-staged (and enhanced) to the dialogue reference level
            level = voice_filters(src, fin["mix"], float(c.get("gain_db") or 0))[0]
        af = (f"aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
              f"{level},apad,atrim=0:{_f(dur)},{declick}")
    else:
        cmd += ["-f", "lavfi", "-t", _f(dur), "-i", "anullsrc=r=48000:cl=stereo"]
        amap = "1:a:0"
        af = f"apad,atrim=0:{_f(dur)}"
    out = cache / f"clip_{index:03d}.mkv"
    cmd += ["-map", "0:v:0", "-map", amap, "-vf", ",".join(vf), "-af", af,
            "-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-g", str(max(1, round(fps))),
            "-c:a", "pcm_s16le", "-ar", "48000", "-frames:v", str(frames), "-t", _f(dur), out]
    run(cmd, log, cwd=PROJECT_ROOT)   # cwd: LUT paths in the colour chain are project-relative
    got = probe_media(out, log)
    vd = (got["video"] or {}).get("duration") or got["duration"]
    if vd is None or abs(vd - dur) > 1.5 / fps:
        log.warning("%s: intermediate is %.3fs, expected %.3fs", c["id"], vd or -1, dur)
    log.info("Rendered %s  %s [%s-%s] -> %s", c["id"], c["source"], fmt_ts(item["in"]), fmt_ts(item["out"]), out.name)
    return out


# --------------------------------------------------------------------------- final pass

def build_final_graph(tl: dict, layout: dict, clip_files: list[Path], captions_file: str | None,
                      fonts_dir: str | None) -> tuple[list[str], str, list[dict]]:
    """Return (extra input args, filter_complex, notes about audio tracks)."""
    total = layout["total"]
    fps = float(tl["project"]["fps"])
    parts, inputs, notes = [], [], []
    for i, f in enumerate(clip_files):
        inputs += ["-i", str(f)]
        parts.append(f"[{i}:v]setsar=1,settb=AVTB,setpts=PTS-STARTPTS[v{i}]")
        parts.append(f"[{i}:a]asetpts=PTS-STARTPTS[a{i}]")

    cur_v, cur_a = "v0", "a0"
    length = layout["clips"][0]["duration"]
    for i, item in enumerate(layout["clips"][1:], 1):
        if item["transition"] == "cut":
            parts.append(f"[{cur_v}][v{i}]concat=n=2:v=1:a=0[vx{i}]")
            parts.append(f"[{cur_a}][a{i}]concat=n=2:v=0:a=1[ax{i}]")
        else:
            td = item["transition_duration"]
            parts.append(f"[{cur_v}][v{i}]xfade=transition={item['transition']}:duration={_f(td)}:offset={_f(length - td)}[vx{i}]")
            parts.append(f"[{cur_a}][a{i}]acrossfade=d={_f(td)}:c1=tri:c2=tri[ax{i}]")
            length -= td
        length += item["duration"]
        cur_v, cur_a = f"vx{i}", f"ax{i}"

    # video finishing
    p = tl["project"]
    vchain = []
    if float(p.get("fade_in") or 0) > 0:
        vchain.append(f"fade=t=in:st=0:d={_f(float(p['fade_in']))}")
    if float(p.get("fade_out") or 0) > 0:
        vchain.append(f"fade=t=out:st={_f(total - float(p['fade_out']))}:d={_f(float(p['fade_out']))}")
    if captions_file:
        sub = f"subtitles=filename={captions_file}"
        if fonts_dir:
            sub += f":fontsdir={fonts_dir}"
        vchain.append(sub)
    vchain += ["format=yuv420p", f"trim=duration={_f(total)}"]
    parts.append(f"[{cur_v}]{','.join(vchain)}[vout]")

    # audio tracks (mix mode: every source gain-staged to its bus level from measured loudness)
    mix = resolve_mix(p)
    talk = has_dialogue(tl) if mix else True
    dialogue, music, sfx = [f"[{cur_a}]"], [], []
    for k, t in enumerate(tl.get("audio_tracks", [])):
        src = resolve_path(t["source"])
        meta = probe_media(src, log)
        start = parse_time(t.get("start", 0))
        tin = parse_time(t.get("in", 0))
        avail = total - start
        if avail <= 0.01:
            notes.append({"track": t["id"], "status": "skipped", "reason": "starts after the timeline ends"})
            continue
        loop = t["type"] == "music" and t.get("loop", True)
        if loop:
            length = avail
            inputs += ["-stream_loop", "-1", "-i", str(src)]
        else:
            seg_end = parse_time(t["out"]) if t.get("out") is not None else (meta["duration"] or 0)
            length = min(seg_end - tin, avail)
            inputs += ["-i", str(src)]
        idx = inputs.count("-i") - 1
        vol = float(t.get("volume", 1.0))
        duck = bool(t.get("duck")) if not mix else (music_ducked(mix) and t.get("duck", True) is not False)
        g, level = None, f"volume={_f(vol)}"
        if mix and vol > 0:
            trim = float(t.get("gain_db") or 0)
            if t["type"] in VOICE_TYPES:
                level, g = voice_filters(src, mix, trim)
            else:
                g = gain_for("music" if t["type"] == "music" else "sfx", src, mix, talk, trim, ducked=duck)
                level = f"volume={_f(db_to_lin(g['gain_db']))}"
        chain = [f"atrim=start={_f(tin)}:duration={_f(length)}", "asetpts=PTS-STARTPTS", "aresample=48000",
                 "aformat=sample_fmts=fltp:channel_layouts=stereo", level]
        if float(t.get("fade_in") or 0) > 0:
            chain.append(f"afade=t=in:st=0:d={_f(float(t['fade_in']))}")
        if float(t.get("fade_out") or 0) > 0:
            fo = min(float(t["fade_out"]), length)
            chain.append(f"afade=t=out:st={_f(max(0.0, length - fo))}:d={_f(fo)}")
        if start > 0:
            ms = round(start * 1000)
            chain.append(f"adelay=delays={ms}:all=1")
        label = f"t{k}"
        parts.append(f"[{idx}:a]{','.join(chain)}[{label}]")
        note = {"track": t["id"], "status": "mixed", "type": t["type"], "start": start,
                "length": round(length, 3), "volume": t.get("volume", 1.0)}
        if g:
            note.update({"gain_db": g["gain_db"], "source_lufs": g["source_lufs"],
                         "level_db": None if g["target_lufs"] is None else round(g["target_lufs"] - REF_LUFS, 1),
                         "estimated": g["estimated"]})
        notes.append(note)
        if t["type"] in VOICE_TYPES:
            dialogue.append(f"[{label}]")
        elif t["type"] == "music":
            if mix:
                dp = duck_params(mix["duck_db"])
                sc = f"threshold={dp['threshold']}:ratio={_f(dp['ratio'])}:attack={dp['attack']}:release={dp['release']}"
            else:
                sc = f"threshold=0.02:ratio={_f(float(t.get('duck_amount', 8)))}:attack=15:release=400"
            music.append((f"[{label}]", duck, sc))
        else:
            sfx.append(f"[{label}]")

    if len(dialogue) > 1:
        parts.append(f"{''.join(dialogue)}amix=inputs={len(dialogue)}:normalize=0:duration=first:dropout_transition=0[dlg]")
    else:
        parts.append(f"{dialogue[0]}anull[dlg]")
    ducked = [m for m in music if m[1]]
    # SFX bus dips under speech too (risers/booms over words mask them); full punch between words
    sfx_duck = float(mix.get("sfx_duck_db") or 0) if mix and talk and sfx else 0.0
    n_sc = len(ducked) + (1 if sfx_duck > 0.5 else 0)
    mix_inputs = ["[dlg]"]
    if n_sc:
        sc = "".join(f"[sc{j}]" for j in range(n_sc))
        parts.append(f"[dlg]asplit={n_sc + 1}[dmain]{sc}")
        mix_inputs = ["[dmain]"]
    j = 0
    for lbl, duck, settings in music:
        if duck:
            parts.append(f"{lbl}[sc{j}]sidechaincompress={settings}:makeup=1[md{j}]")
            mix_inputs.append(f"[md{j}]")
            j += 1
        else:
            mix_inputs.append(lbl)
    if sfx_duck > 0.5:
        dp = duck_params(sfx_duck)
        bus = f"{''.join(sfx)}amix=inputs={len(sfx)}:normalize=0:duration=longest:dropout_transition=0" \
            if len(sfx) > 1 else f"{sfx[0]}anull"
        parts.append(f"{bus}[sfxbus]")
        parts.append(f"[sfxbus][sc{j}]sidechaincompress=threshold={dp['threshold']}:ratio={_f(dp['ratio'])}:"
                     f"attack=5:release=250:makeup=1[sfxd]")
        mix_inputs.append("[sfxd]")
    else:
        mix_inputs += sfx

    # stems for the voice-clarity QC: dialogue vs everything else, exactly as mixed (after ducking)
    if mix and talk and len(mix_inputs) > 1:
        first, rest = mix_inputs[0], mix_inputs[1:]
        parts.append(f"{first}asplit=2[dmix][dstem0]")
        parts.append(f"[dstem0]atrim=duration={_f(total)}[vstem]")
        main, bg = ["[dmix]"], []
        for k, lbl in enumerate(rest):
            parts.append(f"{lbl}asplit=2[bm{k}][bs{k}]")
            main.append(f"[bm{k}]")
            bg.append(f"[bs{k}]")
        mix_ = f"{''.join(bg)}amix=inputs={len(bg)}:normalize=0:duration=longest:dropout_transition=0" \
            if len(bg) > 1 else f"{bg[0]}anull"
        parts.append(f"{mix_},apad,atrim=duration={_f(total)}[bgstem]")
        mix_inputs = main
        notes.append({"stems": ["[vstem]", "[bgstem]"]})

    achain = []
    if len(mix_inputs) > 1:
        achain.append(f"{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:normalize=0:duration=first:dropout_transition=0")
    else:
        achain.append(f"{mix_inputs[0]}anull")
    post = []
    if float(p.get("fade_in") or 0) > 0:
        post.append(f"afade=t=in:st=0:d={_f(float(p['fade_in']))}")
    if float(p.get("fade_out") or 0) > 0:
        post.append(f"afade=t=out:st={_f(total - float(p['fade_out']))}:d={_f(float(p['fade_out']))}")
    if p.get("loudness_target") is not None:
        post.append(f"loudnorm=I={_f(float(p['loudness_target']))}:TP=-1.5:LRA=11")
    post += ["aresample=48000", "alimiter=limit=0.86:level=false", f"atrim=duration={_f(total)}"]
    parts.append(achain[0] + "," + ",".join(post) + "[aout]")
    return inputs, ";\n".join(parts), notes


def render(timeline_path: str | Path = TIMELINE_JSON, output: str | None = None, preview: bool = False,
           overwrite: bool = False, keep_cache: bool = False, qc: bool = True) -> dict:
    t0 = time.time()
    tl_path = resolve_path(timeline_path)
    tl = load_json(tl_path)
    warnings = require_valid(tl)
    layout = compute_layout(tl)
    p = tl["project"]
    if preview:  # half resolution, fast encode
        tl = {**tl, "project": {**p, "width": int(p["width"]) // 4 * 2, "height": int(p["height"]) // 4 * 2}}
        if tl.get("captions", {}).get("enabled"):
            st = dict(tl["captions"].get("style", {}))
            st["font_size"] = max(12, int(st.get("font_size", 60)) // 2)
            st["margin_v"] = int(st.get("margin_v", 100)) // 2
            st["outline"] = max(1, float(st.get("outline", 4)) / 2)
            tl["captions"] = {**tl["captions"], "style": st}
        p = tl["project"]

    name = output or p["output"]
    if preview:
        name = f"{Path(name).stem}_preview{Path(name).suffix}"
    out_path = Path(name) if Path(name).is_absolute() else OUTPUT_DIR / name
    sources = [resolve_path(c["source"]) for c in tl["clips"]] + [resolve_path(t["source"]) for t in tl.get("audio_tracks", [])]
    assert_safe_output(out_path, sources, must_be_in=OUTPUT_DIR)
    if out_path.exists() and not overwrite:
        out_path = unique_path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    cache = PROJECT_FILES / "render_cache" / f"{safe_stem(out_path)}_{datetime.now():%Y%m%d-%H%M%S}"
    cache.mkdir(parents=True, exist_ok=True)
    preset, crf = ("ultrafast", 26) if preview else ("veryfast", 14)
    log.info("Rendering %d clips (%.3fs) -> %s", len(layout["clips"]), layout["total"], rel(out_path))

    mix = resolve_mix(p)
    fin = {"mix": mix, "dialogue": has_dialogue(tl) if mix else True, "color_notes": {}}
    clip_files = [render_clip(item, tl, i, cache, preset, crf, fin) for i, item in enumerate(layout["clips"], 1)]

    cap_info = None
    captions_file = fonts_dir = None
    if tl.get("captions", {}).get("enabled"):
        from captions import write_captions_for_timeline
        cap_info = write_captions_for_timeline(tl, layout, cache / "captions.ass")
        captions_file = "captions.ass"  # relative: ffmpeg runs with cwd=cache (avoids Windows path escaping)
        fd = resolve_path(tl["captions"].get("style", {}).get("fonts_dir") or "assets/fonts")
        if fd.is_dir():
            fonts_dir = Path(os.path.relpath(fd, cache)).as_posix()

    inputs, graph, notes = build_final_graph(tl, layout, clip_files, captions_file, fonts_dir)
    graph_file = cache / "filter_graph.txt"
    graph_file.write_text(graph, encoding="utf-8")
    cmd = [find_tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y"] + inputs + \
          ["-/filter_complex", graph_file.name, "-map", "[vout]", "-map", "[aout]",
           "-c:v", "libx264", "-preset", "ultrafast" if preview else "medium", "-crf", "28" if preview else "18",
           "-pix_fmt", "yuv420p", "-r", fps_str(float(p["fps"])),
           "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    if out_path.suffix.lower() in (".mp4", ".mov"):
        cmd += ["-movflags", "+faststart"]
    cmd += ["-t", _f(layout["total"]), str(out_path)]
    stems = None
    if notes and "stems" in notes[-1]:
        notes.pop()
        stems = {"voice": cache / "voice_stem.wav", "background": cache / "background_stem.wav"}
        cmd += ["-map", "[vstem]", "-c:a", "pcm_s16le", str(stems["voice"]),   # stereo: LUFS comparable with the mix
                "-map", "[bgstem]", "-c:a", "pcm_s16le", str(stems["background"])]
    run(cmd, log, cwd=cache)

    if not out_path.is_file() or out_path.stat().st_size == 0:
        raise EngineError(f"FFmpeg finished but {out_path} was not created")
    result = {"output": rel(out_path), "timeline": rel(tl_path), "duration": layout["total"],
              "render_seconds": round(time.time() - t0, 1), "clips": len(layout["clips"]),
              "audio_notes": notes, "mix": mix, "color_notes": fin["color_notes"], "captions": cap_info and {**cap_info, "path": rel(cap_info["path"])},
              "timeline_warnings": warnings, "cache": rel(cache), "preview": preview}

    if qc:
        from quality_check import check_output
        result["qc"] = check_output(out_path, tl, stems=stems, voice_target=(REF_LUFS + float(mix["voice_db"]))
                                    if mix else None)
    result["report"] = rel(write_edit_report(tl, layout, result))
    if not keep_cache:
        shutil.rmtree(cache, ignore_errors=True)
        result["cache"] = None
    log.info("Done in %.1fs -> %s", result["render_seconds"], result["output"])
    return result


def write_edit_report(tl: dict, layout: dict, result: dict) -> Path:
    p = tl["project"]
    lines = ["# Edit Report", "", f"- Exported: {now_iso()}", f"- Output: `{result['output']}`",
             f"- Timeline: `{result['timeline']}`",
             f"- Format: {p['width']}x{p['height']} @ {p['fps']} fps, fit={p.get('fit', 'contain')}",
             f"- Duration: {fmt_ts(layout['total'])} ({layout['total']:.3f}s)",
             f"- Render time: {result['render_seconds']}s" + (" (preview quality)" if result["preview"] else ""), "",
             "## Clips", "", "| # | Timeline | Source | Source in-out | Transition | Zoom |", "|---|---|---|---|---|---|"]
    for c in layout["clips"]:
        z = c["clip"].get("zoom", {})
        zs = z.get("type", "none") if z.get("type", "none") == "none" else \
            f"{z['type']} {z.get('start_scale')}->{z.get('end_scale')}"
        tr = c["transition"] if c["transition"] == "cut" else f"{c['transition']} {c['transition_duration']:.2f}s"
        lines.append(f"| {c['id']} | {fmt_ts(c['start'])}-{fmt_ts(c['end'])} | `{c['source']}` | "
                     f"{fmt_ts(c['in'])}-{fmt_ts(c['out'])} | {tr} | {zs} |")
    lines += ["", "## Audio", ""]
    lines.append(f"- Clip audio: {'kept' if any(c.get('keep_audio', True) for c in tl['clips']) else 'muted'}")
    mix = result.get("mix")
    if mix:
        lines.append(f"- Mix ({mix.get('preset', 'custom')}, gain-staged from measured loudness): voice "
                     f"{mix['voice_db']:+g} dB, music {mix['music_db']:+g} dB under speech, SFX {mix['sfx_db']:+g} dB, "
                     f"duck {str(mix['duck_db']) + ' dB' if music_ducked(mix) else 'off'}, "
                     f"SFX dip under speech {mix.get('sfx_duck_db', 0):g} dB, "
                     f"voice enhance {_enhance_mode(mix)} (levels relative to the voice)")
    else:
        lines.append("- Mix: legacy raw volumes (no loudness gain staging)")
    for t, note in zip(tl.get("audio_tracks", []), result["audio_notes"]):
        if "gain_db" in note:
            src = "n/a" if note["source_lufs"] is None else f"{note['source_lufs']:.1f} LUFS"
            lvl = "n/a" if note["level_db"] is None else f"{note['level_db']:+.1f} dB"
            extra = f"source {src}{' (peak estimate)' if note['estimated'] else ''}, gain {note['gain_db']:+.1f} dB, level {lvl}"
        else:
            extra = f"volume {t.get('volume', 1.0)}" + (" (ducked under dialogue)" if t.get("duck") else "")
        lines.append(f"- {t['id']} `{t['source']}` at {fmt_ts(parse_time(t.get('start', 0)))}, {extra}: {note['status']}")
    if p.get("loudness_target") is not None:
        lines.append(f"- Loudness normalised to {p['loudness_target']} LUFS")
    if mix and _enhance_mode(mix) == "auto":
        from finishing import analyze_voice, voice_check_lines, voice_sources
        srcs = voice_sources(tl)
        if srcs:
            lines += ["", "## Voice check (automatic enhancement)", ""]
            for src in srcs:
                lines += [f"- {x.strip()}" if i == 0 else f"  {x.strip()}"
                          for i, x in enumerate(voice_check_lines(f"`{src}`", analyze_voice(src)))]
    lines += ["", "## Colour", ""]
    cn = result.get("color_notes") or {}
    if not cn:
        lines.append("- untouched (no colour settings, or only assets/ sources)")
    for src, info in cn.items():
        corr = info.get("correction") or {}
        desc = []
        if info["correct"] == "auto":
            desc.append("auto correction: " + (", ".join(
                x for x in (corr.get("wb") and f"white balance gains {corr['wb']}",
                            corr.get("levels") and f"levels {corr['levels']}",
                            corr.get("gamma", 1.0) != 1.0 and f"exposure gamma {corr['gamma']}") if x) or "already balanced"))
        if info["look"] != "none":
            desc.append(f"look {info['look']} at {info['intensity']}")
        lines.append(f"- `{src}`: {'; '.join(desc) or 'manual adjustments'}")
    lines += ["", "## Captions", ""]
    cap = result.get("captions")
    lines.append(f"- {cap['events']} events from {cap['words']} words, style `{tl['captions']['style'].get('animation')}`"
                 + (" (approximate timing)" if cap.get("approximate") else "") if cap else "- none")
    if result["timeline_warnings"]:
        lines += ["", "## Timeline warnings", ""] + [f"- {w}" for w in result["timeline_warnings"]]
    qc = result.get("qc")
    if qc:
        lines += ["", f"## Quality check: **{qc['status']}**", "", "| Check | Status | Detail |", "|---|---|---|"]
        lines += [f"| {c['check']} | {c['status']} | {str(c['detail']).replace('|', '/')} |" for c in qc["checks"]]
    text = "\n".join(lines) + "\n"
    report = PROJECT_FILES / "edit_report.md"
    report.write_text(text, encoding="utf-8")
    hist = PROJECT_FILES / "reports" / f"{Path(result['output']).stem}_edit_report.md"
    hist.parent.mkdir(parents=True, exist_ok=True)
    hist.write_text(text, encoding="utf-8")
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--timeline", default=str(TIMELINE_JSON))
    ap.add_argument("--output", help="file name inside output/ (default: project.output)")
    ap.add_argument("--preview", action="store_true", help="half resolution, fast encode")
    ap.add_argument("--overwrite", action="store_true")
    ap.add_argument("--keep-cache", action="store_true", help="keep intermediates + filter graph")
    ap.add_argument("--no-qc", action="store_true")
    a = ap.parse_args(argv)
    try:
        r = render(a.timeline, a.output, a.preview, a.overwrite, a.keep_cache, not a.no_qc)
        print(f"Rendered {r['output']} ({fmt_ts(r['duration'])}) in {r['render_seconds']}s")
        if r.get("qc"):
            print(f"QC: {r['qc']['status']}  ->  {r['qc'].get('report_path')}")
        print(f"Edit report: {r['report']}")
        return 2 if r.get("qc", {}).get("status") == "FAIL" else 0
    except EngineError as exc:
        log.error(str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
