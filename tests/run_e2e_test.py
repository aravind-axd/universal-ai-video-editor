"""End-to-end test of the engine on generated sample media.

  py tests/run_e2e_test.py            (uses the 'tiny' Whisper model)

Creates tests/sandbox/ with the full project layout, generates sample footage
(speech via Windows text-to-speech, test patterns, colour scenes, music, SFX),
then runs every engine CLI exactly as an agent would and checks the results.
Your real project folders are never touched (AVE_PROJECT_ROOT points at the sandbox).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "engine"
SANDBOX = ROOT / "tests" / "sandbox"
PY = sys.executable
FOLDERS = ["reference", "raw_footage", "voiceovers", "sound_effects/transitions", "sound_effects/ui",
           "music", "assets/fonts", "output", "project_files"]
ENV = {**os.environ, "AVE_PROJECT_ROOT": str(SANDBOX), "PYTHONIOENCODING": "utf-8"}
RESULTS: list[tuple[str, bool, str]] = []


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def engine(script, *args, expect=0):
    proc = subprocess.run([PY, str(ENGINE / script), *map(str, args)], cwd=SANDBOX, env=ENV,
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if expect is not None and proc.returncode != expect:
        print(proc.stdout, proc.stderr, sep="\n")
        raise AssertionError(f"{script} {' '.join(map(str, args))} -> exit {proc.returncode}, expected {expect}")
    return proc.stdout + proc.stderr


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name + (f"  ({detail})" if detail else ""))


def tts(text_parts: list[str], out: Path):
    """Windows SAPI speech with a 1.6 s pause between parts."""
    ps = ["Add-Type -AssemblyName System.Speech",
          "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer",
          "$s.Rate = 0", "$p = New-Object System.Speech.Synthesis.PromptBuilder"]
    for i, t in enumerate(text_parts):
        if i:
            ps.append("$p.AppendBreak([TimeSpan]::FromMilliseconds(1600))")
        ps.append(f"$p.AppendText('{t}')")
    ps += [f"$s.SetOutputToWaveFile('{out}')", "$s.Speak($p)", "$s.Dispose()"]
    script = Path(tempfile.gettempdir()) / "ave_tts.ps1"
    script.write_text("\n".join(ps), encoding="utf-8")
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)], check=True)


def make_media():
    if SANDBOX.exists():
        shutil.rmtree(SANDBOX)
    for f in FOLDERS:
        (SANDBOX / f).mkdir(parents=True)
    raw, sfx = SANDBOX / "raw_footage", SANDBOX / "sound_effects"

    speech = SANDBOX / "voiceovers" / "narration.wav"
    tts(["Welcome to the AI video editor. This is a test of the editing engine.",
         "Here are three tips to edit faster. Number one, cut every long pause.",
         "Number two, add music and sound effects. Thanks for watching."], speech)
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                str(speech)], capture_output=True, text=True).stdout)
    # talking clip: 1280x720 30fps test pattern with the narration as camera audio
    ffmpeg("-f", "lavfi", "-i", f"testsrc2=s=1280x720:r=30:d={dur:.2f}", "-i", speech,
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", raw / "talking_head.mp4")
    # b-roll: 1920x1080 25fps bars + tone
    ffmpeg("-f", "lavfi", "-i", "smptehdbars=s=1920x1080:r=25:d=6", "-f", "lavfi", "-i", "sine=f=330:d=6",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-af", "volume=0.2", raw / "broll_bars.mp4")
    # three hard colour scenes, 640x480 24fps, NO audio stream
    ffmpeg("-f", "lavfi", "-i", "mandelbrot=s=640x480:r=24", "-f", "lavfi", "-i", "color=c=0x2050c0:s=640x480:r=24",
           "-f", "lavfi", "-i", "life=s=640x480:r=24:mold=10:ratio=0.5",
           "-filter_complex", "[0:v]trim=0:2.5,setpts=PTS-STARTPTS[a];[1:v]trim=0:2.5,setpts=PTS-STARTPTS[b];"
           "[2:v]trim=0:2.5,setpts=PTS-STARTPTS,scale=640:480,format=yuv420p[c];[a][b][c]concat=n=3:v=1:a=0[v]",
           "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p", raw / "scenes_noaudio.mp4")
    # music bed (chord), 12 s - shorter than the edit so looping is exercised
    ffmpeg("-f", "lavfi", "-i", "aevalsrc=0.2*sin(2*PI*220*t)+0.15*sin(2*PI*277.18*t)+0.15*sin(2*PI*329.63*t):s=48000:d=12",
           "-ac", "2", SANDBOX / "music" / "calm_bed.wav")
    ffmpeg("-f", "lavfi", "-i", "anoisesrc=d=0.6:c=pink:a=0.5", "-af", "afade=t=in:d=0.3,afade=t=out:st=0.3:d=0.3,highpass=f=800",
           sfx / "transitions" / "Whoosh_Fast_01.wav")
    ffmpeg("-f", "lavfi", "-i", "sine=f=1200:d=0.08", "-af", "afade=t=out:d=0.08", sfx / "ui" / "pop_click.wav")
    return speech


def main() -> int:
    print("== generating sample media")
    make_media()

    print("== analyze_video (metadata)")
    out = engine("analyze_video.py", "raw_footage")
    a = json.loads((SANDBOX / "project_files/analysis.json").read_text(encoding="utf-8"))
    files = a["files"]
    check("metadata for 3 files", len(files) == 3, ", ".join(files))
    th = files["raw_footage/talking_head.mp4"]["metadata"]
    check("talking_head 1280x720@30 with audio", th["video"]["width"] == 1280 and th["video"]["fps"] == 30 and th["has_audio"])
    check("scenes_noaudio has no audio", not files["raw_footage/scenes_noaudio.mp4"]["metadata"]["has_audio"])

    print("== detect_scenes")
    engine("detect_scenes.py", "raw_footage/scenes_noaudio.mp4")
    sc = json.loads((SANDBOX / "project_files/scenes/scenes_noaudio.json").read_text(encoding="utf-8"))
    check("3 scenes detected", sc["scene_count"] == 3, f"cuts={sc['cuts']}")
    check("cuts near 2.5s and 5.0s", len(sc["cuts"]) == 2 and abs(sc["cuts"][0] - 2.5) < 0.1 and abs(sc["cuts"][1] - 5.0) < 0.1)

    print("== extract_frames")
    engine("extract_frames.py", "raw_footage/scenes_noaudio.mp4", "--scenes")
    fdir = SANDBOX / "project_files/frames/scenes_noaudio"
    check("3 scene frames + contact sheet", len(list(fdir.glob("frame_*.jpg"))) == 3 and (fdir / "contact_sheet.jpg").is_file())

    print("== transcribe_audio (tiny model)")
    engine("transcribe_audio.py", "voiceovers/narration.wav", "--model", "tiny", "--language", "en")
    tr = json.loads((SANDBOX / "project_files/transcripts/narration.json").read_text(encoding="utf-8"))
    text = tr["text"].lower()
    check("transcript has word timestamps", tr["word_timestamps"] and tr["word_count"] > 20, f"{tr['word_count']} words")
    check("transcript text recognisable", "video editor" in text and "music" in text, tr["text"][:80])
    check("srt written", (SANDBOX / "project_files/transcripts/narration.srt").is_file())

    print("== analyze_video --full")
    engine("analyze_video.py", "raw_footage/talking_head.mp4", "--full", "--model", "tiny", "--language", "en")
    a = json.loads((SANDBOX / "project_files/analysis.json").read_text(encoding="utf-8"))
    full = a["files"]["raw_footage/talking_head.mp4"]
    pauses = [m for m in full["moments"] if m["type"] == "pause"]
    check("full analysis found the two 1.6s pauses", len([s for s in full["silences"] if s["duration"] > 1.2]) >= 2,
          f"silences={[(s['start'], s['duration']) for s in full['silences']]}")
    check("moments include pauses and hooks", pauses and any(m["type"] == "hook_candidate" for m in full["moments"]))
    check("analysis_report.md written", (SANDBOX / "project_files/analysis_report.md").is_file())

    print("== sfx_library")
    engine("sfx_library.py", "index")
    out = engine("sfx_library.py", "search", "swoosh")
    check("synonym search finds whoosh", "Whoosh_Fast_01.wav" in out)

    print("== generate_timeline")
    engine("generate_timeline.py",
           "--remove-pauses", "raw_footage/talking_head.mp4", "--pause", "1.2",
           "--from-scenes", "raw_footage/scenes_noaudio.mp4",
           "--clips", "raw_footage/broll_bars.mp4@1-3.5",
           "--transition", "cut", "--jump-zoom", "1.15",
           "--music", "music/calm_bed.wav", "--music-volume", "0.25", "--duck",
           "--sfx", "sound_effects/ui/pop_click.wav@1.0",
           "--captions", "project_files/transcripts/talking_head.json", "--caption-media", "raw_footage/talking_head.mp4",
           "--highlight-words", "three,music", "--width", "1280", "--height", "720", "--fps", "30",
           "--fade-in", "0.3", "--fade-out", "0.5", "--output", "e2e_test.mp4")
    tl_path = SANDBOX / "project_files/timeline.json"
    tl = json.loads(tl_path.read_text(encoding="utf-8"))
    talk = [c for c in tl["clips"] if c["source"].endswith("talking_head.mp4")]
    check("pauses removed -> 3 speech clips", len(talk) == 3, str([(c["in"], c["out"]) for c in talk]))
    check("jump zoom alternates", [c["zoom"]["type"] for c in talk] == ["none", "punch_in", "none"])
    # add a dissolve and a slow zoom by hand, as an agent editing the JSON would
    tl["clips"][3]["transition_in"] = {"type": "dissolve", "duration": 0.5}
    tl["clips"][4]["zoom"] = {"type": "zoom_in", "start_scale": 1.0, "end_scale": 1.2, "center": [0.5, 0.5], "easing": "ease_in_out"}
    tl["clips"][-1]["transition_in"] = {"type": "fadeblack", "duration": 0.4}
    whoosh_t = None
    tl_path.write_text(json.dumps(tl, indent=2), encoding="utf-8")
    out = engine("generate_timeline.py", "--summary", "project_files/timeline.json")
    check("hand-edited timeline validates", "Timeline is valid" in out)
    from_layout = [l for l in out.splitlines() if l.strip().startswith("clip_004 ")]
    if from_layout:
        whoosh_t = from_layout[0].split()[1].split("-")[0]
    tl["audio_tracks"].append({"id": "sfx_x", "type": "sfx", "source": "sound_effects/transitions/Whoosh_Fast_01.wav",
                               "start": whoosh_t or 5.0, "in": 0, "out": None, "volume": 0.6, "fade_in": 0, "fade_out": 0})
    tl_path.write_text(json.dumps(tl, indent=2), encoding="utf-8")
    out = engine("sfx_library.py", "cues")
    check("sfx cues list transitions and emphasis words", "transition:dissolve" in out and "emphasis_word" in out)

    print("== validation catches bad input")
    bad = json.loads(json.dumps(tl))
    bad["clips"][0]["out"] = 999
    bad["clips"][1]["source"] = "raw_footage/does_not_exist.mp4"
    bad["clips"][2]["in"] = "abc"
    (SANDBOX / "project_files/bad_timeline.json").write_text(json.dumps(bad), encoding="utf-8")
    out = engine("generate_timeline.py", "--validate", "project_files/bad_timeline.json", expect=1)
    check("invalid timestamp / missing file / beyond-duration reported",
          "beyond source duration" in out and "missing source file" in out and "Invalid" in out)
    out = engine("render_video.py", "--timeline", "project_files/bad_timeline.json", expect=1)
    check("render refuses invalid timeline", "Timeline is invalid" in out)
    out = engine("render_video.py", "--output", str(SANDBOX / "raw_footage" / "x.mp4"), expect=1)
    check("render refuses writing into raw_footage/", "Refusing to write into source folder" in out)

    print("== render_video")
    out = engine("render_video.py", "--keep-cache")
    print(out[-600:])
    final = SANDBOX / "output" / "e2e_test.mp4"
    check("output rendered", final.is_file() and final.stat().st_size > 100_000)
    qc = json.loads((SANDBOX / "project_files/qc/e2e_test_qc.json").read_text(encoding="utf-8"))
    status = {c["check"]: c["status"] for c in qc["checks"]}
    check("QC not FAIL", qc["status"] != "FAIL", json.dumps(status))
    for k in ("decode integrity", "resolution", "frame rate", "duration", "audio stream", "A/V stream length"):
        check(f"QC {k} PASS", status.get(k) == "PASS", next(c["detail"] for c in qc["checks"] if c["check"] == k))
    check("edit report written", (SANDBOX / "project_files/edit_report.md").is_file())
    ass = next((SANDBOX / "project_files/render_cache").glob("*/captions.ass"), None)
    check("captions generated", ass is not None and ass.read_text(encoding="utf-8").count("Dialogue:") > 10)

    print("== caption sync check: re-transcribe the render")
    engine("transcribe_audio.py", "output/e2e_test.mp4", "--model", "tiny", "--language", "en")
    rt = json.loads((SANDBOX / "project_files/transcripts/e2e_test.json").read_text(encoding="utf-8"))
    tl = json.loads(tl_path.read_text(encoding="utf-8"))
    sys.path.insert(0, str(ENGINE))
    os.environ["AVE_PROJECT_ROOT"] = str(SANDBOX)
    from captions import load_words, map_to_timeline  # noqa: E402
    from generate_timeline import compute_layout  # noqa: E402
    planned = map_to_timeline(load_words(json.loads((SANDBOX / tl["captions"]["transcript"]).read_text(encoding="utf-8")))[0],
                              tl, compute_layout(tl))
    actual = [w for s in rt["segments"] for w in s["words"]]
    def first(words, needle):
        return next((w["start"] for w in words if needle in w["word"].lower()), None)
    drift = [abs(first(planned, n) - first(actual, n)) for n in ("welcome", "tips", "thanks")
             if first(planned, n) is not None and first(actual, n) is not None]
    check("captions in sync with rendered speech (<0.25s)", drift and max(drift) < 0.25, f"drift={drift}")

    print("== preview render + no-overwrite")
    engine("render_video.py", "--preview", "--no-qc")
    check("preview rendered", (SANDBOX / "output/e2e_test_preview.mp4").is_file())
    engine("render_video.py", "--no-qc")
    check("second export did not overwrite (_v2)", (SANDBOX / "output/e2e_test_v2.mp4").is_file())

    print("== Phase 1: config, styles, edit mode, styled vertical render")
    out = engine("config.py", "set", "whisper.model", "tiny")
    check("config set writes config.json", json.loads((SANDBOX / "project_files/config.json").read_text(
        encoding="utf-8"))["whisper"]["model"] == "tiny")
    out = engine("styles.py", "list")
    check("6 built-in styles listed", all(s in out for s in ("fast_reel", "talking_head_clean", "cinematic_vlog",
                                                            "podcast_clip", "documentary", "product_ad")))
    engine("styles.py", "save", "my_reel", "--from", "fast_reel", "--set", "captions.highlight_colour=#00FF88",
           "--set", "pacing.pause=0.9")
    mine = json.loads((SANDBOX / "styles/my_reel.json").read_text(encoding="utf-8"))
    check("custom style saved from preset", mine["captions"]["highlight_colour"] == "#00FF88"
          and mine["captions"]["uppercase"] is True)
    out = engine("styles.py", "save", "bad", "--set", "format.aspect=7:3", expect=1)
    check("invalid style rejected", "format.aspect" in out)

    out = engine("edit_mode.py")
    em = json.loads((SANDBOX / "project_files/edit_mode.json").read_text(encoding="utf-8"))
    talk = next(r for r in em["raw_footage"] if r["file"].endswith("talking_head.mp4"))
    bars = next(r for r in em["raw_footage"] if r["file"].endswith("broll_bars.mp4"))
    check("edit mode = voiceover_broll (narration present)", em["mode"] == "voiceover_broll", em["reason"])
    check("speech detected in talking head, not in tone b-roll", talk["has_speech"] and not bars["has_speech"],
          f"talk={talk['speech_ratio']} bars={bars['speech_ratio']}")
    check("suggested commands include style and voiceover", any("--voiceover" in s and "--style" in s
                                                               for s in em["next_steps"]))

    engine("generate_timeline.py", "--style", "my_reel", "--remove-pauses", "raw_footage/talking_head.mp4",
           "--pause", "1.2", "--captions", "project_files/transcripts/talking_head.json",
           "--caption-media", "raw_footage/talking_head.mp4", "--output", "e2e_vertical.mp4")
    tl = json.loads(tl_path.read_text(encoding="utf-8"))
    p, st = tl["project"], tl["captions"]["style"]
    check("style -> 1080x1920 cover", (p["width"], p["height"], p["fit"]) == (1080, 1920, "cover"))
    check("style captions applied", st["uppercase"] and st["animation"] == "pop" and st["highlight_colour"] == "#00FF88")
    check("typed --pause overrides style", len([c for c in tl["clips"]]) == 3, f"{len(tl['clips'])} clips")
    check("style recorded in timeline", tl.get("style", {}).get("name") == "my_reel" and p["loudness_target"] == -14)
    engine("render_video.py")
    qc = json.loads((SANDBOX / "project_files/qc/e2e_vertical_qc.json").read_text(encoding="utf-8"))
    status = {c["check"]: c["status"] for c in qc["checks"]}
    check("vertical styled render QC not FAIL", qc["status"] != "FAIL" and status.get("resolution") == "PASS",
          json.dumps(status))
    check("style mix + colour recorded", p["mix"].get("preset") == "punchy_sfx" and p["color"]["look"] == "vibrant",
          json.dumps({"mix": p["mix"], "color": p["color"]}))

    print("== Finishing: mix levels, colour correction and grading")
    out = engine("edit_mode.py")
    check("edit mode asks about levels and colour", "Audio levels" in out and "Colour grade" in out)
    engine("generate_timeline.py", "--from-scenes", "raw_footage/scenes_noaudio.mp4", "--mute-clips",
           "--voiceover", "voiceovers/narration.wav", "--music", "music/calm_bed.wav",
           "--sfx", "sound_effects/transitions/Whoosh_Fast_01.wav@2.0@-2db",
           "--mix", "voice_first", "--look", "cinematic", "--intensity", "0.7", "--output", "e2e_mix.mp4")
    tl = json.loads(tl_path.read_text(encoding="utf-8"))
    p = tl["project"]
    music = next(t for t in tl["audio_tracks"] if t["type"] == "music")
    sfx_t = next(t for t in tl["audio_tracks"] if t["type"] == "sfx")
    check("mix preset + look written", p["mix"]["preset"] == "voice_first" and p["color"]["look"] == "cinematic"
          and p["color"]["correct"] == "auto")
    check("mix mode: unit volumes, per-SFX trim in dB", music["volume"] == 1.0 and sfx_t.get("gain_db") == -2.0
          and music["duck"] is True)
    out = engine("finishing.py", "set", "--music-level", "-12", "--sfx-level", "-3", "--look", "warm",
                 "--temperature", "5200")
    tl = json.loads(tl_path.read_text(encoding="utf-8"))
    check("finishing set updates faders and look", tl["project"]["mix"]["music_db"] == -12
          and tl["project"]["color"]["look"] == "warm" and tl["project"]["color"]["temperature"] == 5200)
    out = engine("finishing.py", "measure")
    print(out)
    check("measure: music sits at -12 dB under speech", "dips to -12.0" in out, out.splitlines()[-2:])
    check("measure: whoosh at sfx level + trim (-5 dB)", "-5.0 dB" in out)
    out = engine("finishing.py", "set", "--music-level", "50", expect=1)
    check("out-of-range level rejected", "music_db" in out)
    engine("render_video.py")
    qc = json.loads((SANDBOX / "project_files/qc/e2e_mix_qc.json").read_text(encoding="utf-8"))
    status = {c["check"]: c["status"] for c in qc["checks"]}
    check("mixed + graded render QC not FAIL", qc["status"] != "FAIL", json.dumps(status))
    rep = (SANDBOX / "project_files/edit_report.md").read_text(encoding="utf-8")
    check("edit report shows gains and colour", "gain-staged" in rep and "LUFS, gain" in rep
          and "look warm" in rep and "## Colour" in rep)
    out = engine("finishing.py", "preview-color", "--source", "raw_footage/talking_head.mp4", "--time", "1",
                 "--looks", "warm,bw")
    check("colour preview sheet written", (SANDBOX / "project_files/color_preview/talking_head_looks.jpg").is_file())
    engine("generate_timeline.py", "--from-scenes", "raw_footage/scenes_noaudio.mp4", "--mute-clips",
           "--music", "music/calm_bed.wav", "--music-volume", "0.25", "--legacy-volumes", "--output", "e2e_legacy.mp4")
    tl = json.loads(tl_path.read_text(encoding="utf-8"))
    check("--legacy-volumes keeps raw volumes", tl["project"]["mix"]["normalize"] is False
          and tl["audio_tracks"][0]["volume"] == 0.25)

    print("== Voice check: quiet, noisy, uneven speaker is detected, fixed, kept in sync and verified")
    bad_vo = SANDBOX / "voiceovers" / "weak_speaker.wav"
    ffmpeg("-i", SANDBOX / "voiceovers/narration.wav", "-f", "lavfi", "-i", "anoisesrc=c=pink:a=0.003:r=48000:d=60",
           "-filter_complex", "[0:a]aresample=48000,aformat=channel_layouts=mono,"
           "volume='if(gt(t,9),0.03,0.1)':eval=frame[v];[v][1:a]amix=inputs=2:normalize=0:duration=first",
           bad_vo)
    out = engine("finishing.py", "voice-check", "voiceovers/weak_speaker.wav")
    print(out[-700:])
    check("voice check flags quiet, noisy and uneven speaker",
          "speaker is quiet" in out and "background noise" in out and "uneven speech level" in out)
    out = engine("edit_mode.py")
    check("edit mode reports speaker problems", "VOICE voiceovers/weak_speaker.wav" in out)
    engine("generate_timeline.py", "--clips", "raw_footage/broll_bars.mp4@0-6", "raw_footage/scenes_noaudio.mp4",
           "--mute-clips", "--voiceover", "voiceovers/weak_speaker.wav", "--music", "music/calm_bed.wav",
           "--sfx", "sound_effects/transitions/Whoosh_Fast_01.wav@3.0", "--mix", "balanced",
           "--color-correct", "none", "--output", "e2e_voice.mp4")
    engine("render_video.py", "--keep-cache")
    qc = json.loads((SANDBOX / "project_files/qc/e2e_voice_qc.json").read_text(encoding="utf-8"))
    vc = next((c for c in qc["checks"] if c["check"] == "voice clarity"), None)
    check("QC voice clarity PASS after enhancement", vc and vc["status"] == "PASS", vc and vc["detail"])
    vcl = qc["metadata"].get("voice_clarity", {})
    check("enhanced dialogue lands on the -16 LUFS voice level",
          vcl.get("voice_lufs") is not None and abs(vcl["voice_lufs"] + 16) < 1.5, str(vcl.get("voice_lufs")))
    rep = (SANDBOX / "project_files/edit_report.md").read_text(encoding="utf-8")
    check("edit report has the voice check", "## Voice check" in rep and "noise reduction" in rep)
    stem = sorted((SANDBOX / "project_files/render_cache").glob("e2e_voice_*/voice_stem.wav"))[-1]
    import numpy as np  # noqa: E402

    def pcm(f):
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(f), "-t", "13", "-ac", "1", "-ar", "48000",
                              "-f", "f32le", "-"], capture_output=True).stdout
        return np.frombuffer(raw, np.float32)
    a, b = pcm(bad_vo), pcm(stem)
    lag = max(range(-2400, 2401, 4), key=lambda l: float(np.dot(a[48000:480000], b[48000 + l:480000 + l])))
    check("enhanced voice in sync with the source (< 2 ms)", abs(lag) < 96, f"offset {lag / 48:.2f} ms")
    engine("finishing.py", "set", "--music-level", "6", "--duck-level", "0")
    engine("render_video.py", "--output", "e2e_voice_buried.mp4", expect=None)
    qc = json.loads((SANDBOX / "project_files/qc/e2e_voice_buried_qc.json").read_text(encoding="utf-8"))
    vc = next((c for c in qc["checks"] if c["check"] == "voice clarity"), None)
    check("QC catches a voice buried under loud music", vc and vc["status"] in ("WARN", "FAIL"), vc and vc["detail"])

    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
