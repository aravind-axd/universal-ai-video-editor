# Editing Engine

Python + FFmpeg scripts that analyse footage, build an editable timeline, render it and verify the result.
All commands run from the project root.

## Setup

```
install.bat                      # FFmpeg + Python packages
py tests/run_e2e_test.py         # end-to-end test on generated media (45 checks)
```

Requirements: Windows, Python 3.10+, Node.js 22+ (motion graphics), FFmpeg/FFprobe on PATH (or set `FFMPEG_BIN` / `FFPROBE_BIN`).
Faster-Whisper downloads its model from Hugging Face the first time a model size is used.

## Modules

| Script | Does | Writes |
|---|---|---|
| `analyze_video.py` | FFprobe metadata. `--full` adds silences, loudness, scenes, transcript, frames and candidate moments (hooks, pauses, cut points) | `project_files/analysis.json`, `analysis_report.md` |
| `extract_frames.py` | Representative frames (even / every N s / timestamps / per scene) + labelled contact sheet | `project_files/frames/<name>/` |
| `detect_scenes.py` | PySceneDetect scene boundaries (`content`, `adaptive`, `threshold`) | `project_files/scenes/<name>.json` |
| `transcribe_audio.py` | Faster-Whisper with word-level timestamps | `project_files/transcripts/<name>.json/.srt/.txt` |
| `generate_timeline.py` | Builds / validates / summarises the JSON timeline (pause removal, scene clips, jump zooms, audio tracks, captions) | `project_files/timeline.json` |
| `render_video.py` | Renders the timeline with FFmpeg, runs QC, writes the edit report | `output/<name>.mp4`, `project_files/edit_report.md` |
| `quality_check.py` | Verifies an export: decode errors, resolution, FPS, duration, A/V length, black frames, silence, loudness, missing media | `project_files/qc/<name>_qc.md/.json` |
| `captions.py` | Transcript to animated ASS captions mapped onto the edited timeline (used by the renderer) | `.ass` file |
| `sfx_library.py` | Indexes and searches `sound_effects/`, lists SFX sync points in the timeline | `project_files/sfx_index.json` |
| `edit_mode.py` | Inventories the folders, measures speech (Silero VAD), picks talking_head / voiceover_broll / music_montage, flags misplaced SFX/music, prints suggested commands | `project_files/edit_mode.json` |
| `styles.py` | Lists, shows, validates and saves style presets (built-ins in `engine/styles/`, yours in `styles/`) | `styles/<name>.json` |
| `finishing.py` | Mix levels (voice / music / SFX / ducking in dB, loudness gain staging) and colour correction + grading looks: `questions`, `show`, `looks`, `set`, `measure`, `preview-color` | `project_files/color_preview/`, loudness/colour caches |
| `config.py` | Project defaults: style, aspect, Whisper model, music volume, loudness | `project_files/config.json` |
| `common.py` | Shared: logging, FFmpeg calls, path safety, probing, silence/black/loudness detection | |

Every script has `--help`. Every command is logged to `project_files/logs/engine.log`.

## Typical workflow

```
py engine/edit_mode.py                                       # what kind of edit? which style? which commands?
py engine/generate_timeline.py --style fast_reel --remove-pauses raw_footage/talk.mp4 ...   # 9:16, style applied
py engine/styles.py save my_reel --from fast_reel --set captions.highlight_colour=#00E5FF

py engine/analyze_video.py reference --full                  # study the style first
py engine/analyze_video.py raw_footage voiceovers --full
py engine/sfx_library.py index

py engine/generate_timeline.py ^
   --remove-pauses raw_footage/talk.mp4 --pause 0.6 --jump-zoom 1.12 ^
   --from-scenes raw_footage/broll.mp4 --max-clip 3 ^
   --music music/bed.mp3 --mix balanced --music-level -18 --sfx-level -4 ^
   --color-correct auto --look cinematic --intensity 0.7 ^
   --sfx sound_effects/whoosh.wav@12.4@-2db ^
   --captions project_files/transcripts/talk.json --caption-media raw_footage/talk.mp4 ^
   --highlight-words "free,today" --loudness -14 --output my_edit.mp4

# hand-edit project_files/timeline.json if needed, then:
py engine/generate_timeline.py --validate project_files/timeline.json
py engine/render_video.py --preview          # quick draft at half resolution
py engine/render_video.py                     # final + QC + edit report
```

Clip sources (`--clips`, `--from-scenes`, `--remove-pauses`) are added in the order you type them.

## Styles

Built-in presets: `fast_reel`, `talking_head_clean`, `cinematic_vlog`, `podcast_clip`, `documentary`, `product_ad`.
A style sets `format` (aspect, fit, fps), `pacing` (pause, pad, min/max clip), `transition`, `zoom`,
`captions` (animation, position, colours, uppercase, words per line, `font_size_ratio`) and `audio`
(music volume, duck, loudness, fades). `music`, `sfx_rules`, `voice` and `motion` are stored in the
timeline for the later phases (auto music/SFX, AI voice, motion graphics).
Priority: typed option > style > `project_files/config.json` > built-in default.
`--aspect 9:16|16:9|1:1|4:5` gives 1080x1920 / 1920x1080 / 1080x1080 / 1080x1350 and fills the frame (`cover`).

## Timeline format (`project_files/timeline.json`)

```jsonc
{
  "project": { "width": 1920, "height": 1080, "fps": 30, "fit": "contain|cover",
               "fade_in": 0, "fade_out": 0.5, "loudness_target": -14, "output": "final.mp4" },
  "clips": [{
     "id": "clip_001", "order": 1, "source": "raw_footage/a.mp4",
     "in": 2.5, "out": "00:00:07.250",                 // seconds or timecode, in source time
     "transition_in": { "type": "cut | dissolve | fade | fadeblack | wipeleft | slideup | zoomin ...", "duration": 0.4 },
     "zoom": { "type": "none | punch_in | zoom_in | zoom_out | custom",
               "start_scale": 1.0, "end_scale": 1.15, "center": [0.5, 0.45], "easing": "ease_in_out | linear" },
     "keep_audio": true, "volume": 1.0, "fit": null
  }],
  "audio_tracks": [
     { "type": "voiceover", "source": "voiceovers/vo.wav", "start": 0, "in": 0, "out": null, "volume": 1.0 },
     { "type": "music", "source": "music/bed.mp3", "start": 0, "volume": 0.15, "loop": true, "duck": true,
       "duck_amount": 8, "fade_in": 1, "fade_out": 2 },
     { "type": "sfx", "source": "sound_effects/whoosh.wav", "start": 12.4, "volume": 0.8 }
  ],
  "captions": { "enabled": true, "transcript": "project_files/transcripts/a.json", "media": "raw_footage/a.mp4",
                "offset": 0, "style": { "font": "Arial", "font_size": 60, "primary_colour": "#FFFFFF",
                "highlight_colour": "#FFD400", "emphasis_colour": "#00E5FF", "position": "bottom|center|top",
                "margin_v": 108, "animation": "word_highlight|pop|static", "highlight_words": ["free"],
                "max_words_per_line": 4, "uppercase": false, "fonts_dir": "assets/fonts" } }
}
```

- **Transitions** overlap clips (xfade + acrossfade). A 0.5 s dissolve shortens the edit by 0.5 s, and `compute_layout` accounts for it.
- **Zoom center**: 0 = left/top edge, 0.5 = centre, 1 = right/bottom edge. `punch_in` (start = end scale) is a sharp crop. Animated zooms use eased `zoompan`.
- **Captions** are mapped from source time to timeline time: words inside removed sections are dropped and the rest follow their clip. Custom fonts: put `.ttf`/`.otf` files in `assets/fonts/` and use the font's family name.
- **Audio**: clip audio and voiceover form the dialogue bus. Music can be sidechain-ducked under it. Everything goes through a limiter, plus optional loudness normalisation.
- **Mix levels** (`project.mix`): every source is measured (EBU R128) and gain-staged so the voice sits at a -16 LUFS
  reference, music at `music_db` under speech (pre-raised by `duck_db`, then ducked back down while someone speaks),
  SFX at `sfx_db`. Ducking depth was calibrated on real narration (requested 6 dB -> measured 6.0 dB).
  Voice enhance = 80 Hz high-pass + compressor with measured make-up gain. Per-track trims: `gain_db`.
  In mix mode `volume` only mutes (0). `--legacy-volumes` keeps the old raw multipliers.
- **Speaker check** (`finishing.py voice-check`, `voice_enhance: auto`): quiet voices are boosted (up to +36 dB),
  noisy ones de-noised (afftdn; its fixed 25 ms latency is padded/trimmed away, verified sample-accurate),
  uneven ones levelled (dynaudnorm), clipping reported. The renderer also writes a dialogue stem and a
  music+SFX stem; QC "voice clarity" PASSes when the voice is >= 8 dB above the background while speaking.
- **Colour** (`project.color`, per-clip `color`, `"color": false` to skip): `correct: auto` measures each source
  (signalstats over 16 frames) and applies partial grey-world white balance, black/white levels and mid-tone
  exposure, identical for every clip of that source so cuts match. `look` adds a grade (natural, clean_bright, warm,
  cool, cinematic, vibrant, moody, film, vintage, bw) scaled by `intensity`; manual knobs: brightness, contrast,
  saturation, gamma, temperature (K), vibrance, sharpen, vignette, grain, lut (.cube). Sources in `assets/` are
  skipped unless the clip has its own `color` block. RGB grading runs in 32-bit float.

## Safety rules (enforced in code)

- Nothing is ever written into `reference/`, `raw_footage/`, `voiceovers/`, `sound_effects/` or `music/`.
- Exports go only into `output/`. An existing export is never overwritten: `_v2`, `_v3` and so on are appended (unless `--overwrite`).
- `timeline.json` is backed up before it is regenerated.
- Invalid timelines (missing files, `out <= in`, timestamps beyond the source, bad transitions) stop the render with a clear list of problems.
- `render_video.py` exits non-zero if QC fails.

## Known limits

- Rendering is CPU (libx264). A long 4K timeline with animated zooms is slow; use `--preview` while iterating.
- "Hook" and "moment" detection in `analyze_video.py --full` is rule-based (questions, numbers, keywords, pauses, scene changes). It produces candidates for the editor to judge, not editorial decisions.
- SFX search matches file and folder names, so name your sound files descriptively.
