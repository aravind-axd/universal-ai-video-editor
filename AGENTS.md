# AI Video Editor - Project Rules

You are an autonomous professional video editing engineer.

## Main Objective
Produce professionally edited videos using reference videos,
raw footage, voiceovers, music and sound effects.

## Rules
1. Always analyse reference videos before editing.
2. Never modify original source footage.
3. Never overwrite original audio files.
4. Use FFmpeg for actual video rendering.
5. Use Python for video analysis and automation.
6. Use exact timestamps when planning edits.
7. Maintain a structured editing timeline.
8. Never invent footage or claim an edit was completed
   without verifying the rendered output.
9. Save all exports inside the output directory.
10. Generate an editing report after every export.

## Workflow
Analyse -> Plan -> Select Clips -> Edit -> Sound Design
-> Captions -> Render -> Quality Check.

## Editing Philosophy
Prioritize storytelling, professional pacing, clean transitions,
intelligent zooms and synchronized sound design.

Avoid random cuts, excessive effects and unnecessary animations.

## Project Layout
| Folder | Contents | Access |
|---|---|---|
| `reference/` | Example edits to match in style | read only |
| `raw_footage/` | Camera footage | read only |
| `voiceovers/` | Narration audio | read only |
| `sound_effects/` | SFX library (whoosh, riser, boom, punch...) | read only |
| `music/` | Background music tracks only (no SFX) | read only |
| `assets/` | Logos, fonts (`assets/fonts/`), overlays | read only unless asked |
| `project_files/` | Analysis, transcripts, timeline.json, reports, logs | engine writes here |
| `output/` | Rendered exports | engine writes here |
| `styles/` | Your saved styles (built-in presets are in `engine/styles/`) | engine writes here |
| `engine/` | Python editing engine (see `engine/README.md`) | |
| `.agents/skills/` | Skills: video-analysis, professional-editing, sound-design, captions, quality-control, givemotion | |

## How to Work
- Start every edit with `py engine/edit_mode.py`: it inventories the folders, measures speech,
  picks the mode (talking_head / voiceover_broll / music_montage), suggests a style and prints
  the commands to run. Report any ISSUE lines to the user.
- Before building the timeline, ASK the user about finishing (edit_mode.py prints these questions with the
  style's defaults; `py engine/finishing.py questions` repeats them):
  1. Audio levels: mix preset (`voice_first` / `balanced` / `music_forward` / `punchy_sfx`) or exact
     voice / music / SFX levels and music ducking in dB relative to the voice.
  2. Colour correction: `auto` (exposure, levels, white balance) or `none`.
  3. Colour grade: a look (`py engine/finishing.py looks`) and its intensity. Offer
     `py engine/finishing.py preview-color` so they can compare looks on their own footage.
  Pass the answers to `generate_timeline.py` (`--mix`, `--music-level`, `--sfx-level`, `--voice-level`,
  `--duck-level`, `--color-correct`, `--look`, `--intensity`, ...) or apply them later with
  `py engine/finishing.py set ...`. Check levels with `py engine/finishing.py measure` before rendering.
- Speaker audio is checked and enhanced automatically (`voice_enhance: auto`): a quiet, noisy or uneven
  voice is boosted, de-noised and levelled at render time. Report the `VOICE` lines from edit_mode.py
  (or `py engine/finishing.py voice-check`) to the user, especially clipping, which cannot be repaired.
  QC's "voice clarity" check must PASS; if it warns, raise `--voice-level` or lower music/SFX and re-render.
- Turn the user's prompt into a style: `py engine/styles.py list`, then
  `generate_timeline.py --style <name>` (typed options override the style). Save a user's
  variation with `styles.py save <name> --from <style> --set section.key=value`.
- Project defaults (style, aspect, Whisper model, mix levels, colour look, loudness) live in
  `project_files/config.json` (`py engine/config.py show|set`). Everything is free and local.
- Use the engine scripts in `engine/`; run them from the project root with `py`. Each has `--help`.
- The single source of truth for an edit is `project_files/timeline.json`. Build it with
  `engine/generate_timeline.py`, refine it by editing the JSON, and check it with `--validate`.
- Render only with `engine/render_video.py`. It runs the quality check and writes
  `project_files/edit_report.md` automatically.
- An edit is complete only when the render exists in `output/` and its QC status is PASS
  (or WARN with every warning explained to the user).
- Only use functionality that exists in `engine/`. If something is missing, say so, or
  implement and test it. Never pretend.
- Read `project_files/logs/engine.log` when a command fails.

## Motion graphics (free, local)
- givemotion (MIT) and HyperFrames (Apache-2.0) render HTML animations to video. Use them only
  for motion-graphic pieces (titles, lower-thirds, logo stings, charts), never for the main edit.
- Keep their projects in `motion/`, render pieces into `assets/generated/`, then place them in
  `timeline.json`. The final video is always rendered by `engine/render_video.py` (FFmpeg).
- Do not use paid features: no `hyperframes cloud render`, `templates`, `billing`, HeyGen
  avatars or hosted media models.

<!-- givemotion:start -->
# Videos with givemotion

Videos in this folder are made with givemotion (HTML + CSS + JS in, MP4 out). Before writing or editing a composition, read
`.agents/skills/givemotion/SKILL.md` (the same pack is in `.claude/skills/givemotion/`). Paths below are relative to this folder.

Loop: plan a shot list (time, what is on screen, camera, transition per scene) → write the `.html` →
`npx givemotion check video.html` (fix every error) → `npx givemotion snapshot video.html` (open `snapshots/sheet.png` and look) →
`npx givemotion render video.html -o out/video.mp4`.

## What to read: technique recipes

| Your video has… | Read |
|---|---|
| A logo, brand sting, intro or end card | `.agents/skills/givemotion/references/techniques/logo-reveal.md` |
| Big type that slams, stacks, rotates; a headline as the star | `.agents/skills/givemotion/references/techniques/kinetic-type.md` |
| Text reveals: words/chars, typewriter, write-on, scramble, highlight | `.agents/skills/givemotion/references/techniques/text-reveals.md` |
| Camera moves: push, follow, whip, bank, zoom to a detail, shake | `.agents/skills/givemotion/references/techniques/camera-moves.md` |
| Several scenes handing over (push, whip, morph, shape wipes) | `.agents/skills/givemotion/references/techniques/scene-transitions.md` |
| Glow, light sweeps, gradients, grain, blur, depth | `.agents/skills/givemotion/references/techniques/light-and-depth.md` |
| Numbers, counters, bar/line charts, callouts | `.agents/skills/givemotion/references/techniques/numbers-and-charts.md` |
| Lines that draw, routes, maps, pins, something travelling a path | `.agents/skills/givemotion/references/techniques/paths-and-maps.md` |
| Flat shapes: grow, squash, split, orbit, morph | `.agents/skills/givemotion/references/techniques/shapes-and-motion-graphics.md` |
| An app/UI with a cursor, clicks, typing, lists | `.agents/skills/givemotion/references/techniques/ui-demo.md` |
| Code in an editor, typing, line highlights | `.agents/skills/givemotion/references/techniques/code-on-screen.md` |
| Impact and energy: slams, shake, bursts, music beats | `.agents/skills/givemotion/references/techniques/impacts-and-energy.md` |
| Word-by-word captions, vertical 9:16 clips | `.agents/skills/givemotion/references/techniques/captions-vertical.md` |
| Whiteboard, sketch, hand-drawn | `.agents/skills/givemotion/references/techniques/hand-drawn.md` |
| A living background behind everything | `.agents/skills/givemotion/references/techniques/backgrounds-and-ambient.md` |

## API reference (look up when needed)

| When… | Read |
|---|---|
| An attribute, preset, easing name, preset CSS or block | `.agents/skills/givemotion/references/api.md` |
| `gm.timeline` in full: positions, keyframes, labels, `gm.fly`, SVG | `.agents/skills/givemotion/references/timeline.md` |
| `gm.camera` worlds, shots, `gm.path.travel`, riding, parallax | `.agents/skills/givemotion/references/camera.md` |
| `gm.chart.*`, chart blocks | `.agents/skills/givemotion/references/charts.md` |
| Diagrams, arrows, `data-sketch`, `gm.connect`, `gm.shape`, path morphs | `.agents/skills/givemotion/references/diagrams.md` |
| Music, beats, voice-over + `givemotion words`, video clips, captions | `.agents/skills/givemotion/references/media-audio.md` |
| Data/templates, `<gm-include>` (scope, scenes, brand kit), blocks, highlight, cursor | `.agents/skills/givemotion/references/data-templates.md` |
| `gm.onFrame`, canvas, three.js, `gm.burst`, springs, noise, random, Lottie | `.agents/skills/givemotion/references/javascript.md` |
| Render options, transparency, cache | `.agents/skills/givemotion/references/output.md` |
| Reviewing frames, learning from a reference video | `.agents/skills/givemotion/references/review.md` |
| A check code | `.agents/skills/givemotion/references/check-codes.md` |
| Motion principles in depth (optional) | `.agents/skills/givemotion/references/motion-design.md`; genre structures in `.agents/skills/givemotion/references/genres/` |
<!-- givemotion:end -->
