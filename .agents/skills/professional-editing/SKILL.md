---
name: professional-editing
description: Plan and build the edit. Studies reference videos for pacing, transitions, zoom patterns and storytelling, then turns raw footage into a timestamped timeline.json with intelligent cuts and dynamic zooms, and renders it with FFmpeg. Use after video-analysis.
---

# Professional Editing

## Purpose
Turn analysed footage into a story-driven edit that matches the reference style: the right clips,
in the right order, cut at the right moments, with restrained transitions and purposeful zooms.
The edit lives in `project_files/timeline.json` and is rendered by the engine.

## When to use
- After the video-analysis skill has produced `project_files/analysis.json`.
- When the user asks to edit, cut, assemble, tighten, re-pace or re-render a video.
- When changing an existing edit (modify the timeline, then re-render).

## Step-by-step workflow
1. **Study the reference** (never skip; see AGENTS.md rule 1). From the reference analysis note:
   - Pacing: average shot length and cuts per minute (`scenes.average_shot_length`, cut list).
   - Transitions: look at the frames around each cut (`extract_frames.py --times`). Hard cuts, or
     dissolves / whip transitions?
   - Zoom patterns: compare frames within one shot. Punch-ins on emphasis? Slow push-ins?
   - Story structure: hook in the first seconds, then setup, points and call to action (from the transcript).
   - Format: aspect ratio (16:9 vs 9:16), captions style, music presence.
   Write a short **style brief** (5-10 bullet points) before building anything.
2. **Plan the story**: from the raw footage transcripts, choose the hook (strongest line, ideally
   in the first 3 s), the order of points and the ending. Write the plan as a list of segments
   with exact source timestamps (`file in-out`, from transcript or analysis timings).
3. **Build the first timeline** with `generate_timeline.py`:
   - Talking footage: `--remove-pauses raw_footage/talk.mp4 --pause 0.6 --pad 0.12` removes dead air.
     Raise `--pause` for a calmer pace, lower it for a fast social edit.
   - Hide jump cuts: `--jump-zoom 1.1` (alternates framing on consecutive cuts from one source).
   - B-roll: `--from-scenes raw_footage/broll.mp4 --max-clip 2.5`, or exact picks with
     `--clips "raw_footage/broll.mp4@12.0-14.5"`.
   - Sources are placed in the order given. Set format with `--width/--height/--fps --fit cover`
     (use `cover` for vertical 1080x1920 made from 16:9 footage).
   - Transitions: default is `cut`. Use `--transition dissolve --transition-duration 0.3` only if the
     reference uses them.
4. **Refine by editing `timeline.json` directly** to reorder clips (`order`), trim `in`/`out`, set a
   per-clip `transition_in` and set `zoom` (`punch_in` for emphasis, `zoom_in` / `zoom_out` slow moves,
   `center` to aim at a face). Then validate:
   `py engine/generate_timeline.py --validate project_files/timeline.json`
5. **Hand off** to sound-design (music, SFX) and captions. They add to the same timeline.
6. **Draft render**: `py engine/render_video.py --preview`. Check frames with
   `py engine/extract_frames.py output/<name>_preview.mp4 --every 2` and view the contact sheet.
7. **Final render**: `py engine/render_video.py`. It runs QC and writes `project_files/edit_report.md`.
8. Run the quality-control skill and report to the user.

## Editing guidelines
- Cut on sentence ends or breaths, never mid-word. Use `sentence_end` moments and word timestamps.
- Keep the hook short; remove intros like "so, um, hi guys" unless the reference keeps them.
- One idea per shot; change the shot (B-roll, punch-in) when the topic changes.
- Zoom with purpose: punch in (1.08-1.2) on emphasis or to hide a jump cut. Slow zooms (1.0 to 1.08)
  on long static shots. Don't zoom every clip.
- Transitions: hard cuts by default. A dissolve signals passing time or a mood change. Never mix many
  transition types in one video.
- Match the reference pace. If the reference averages 2 s shots, don't deliver 8 s shots.

## Available tools
| Command | Use |
|---|---|
| `py engine/generate_timeline.py --clips / --from-scenes / --remove-pauses ... [options]` | build timeline (see `--help`) |
| `py engine/generate_timeline.py --validate FILE` / `--summary FILE` | check / print layout with timeline timestamps |
| `py engine/render_video.py [--preview] [--output name.mp4] [--keep-cache] [--overwrite]` | render + QC + edit report |
| `py engine/extract_frames.py`, `py engine/detect_scenes.py`, `py engine/transcribe_audio.py` | inspect results |
| Transitions available | `cut` plus FFmpeg xfade types: `fade`, `fadeblack`, `fadewhite`, `dissolve`, `wipeleft/right/up/down`, `slideleft/right/up/down`, `smoothleft/right/up/down`, `circleopen/close`, `zoomin`, `pixelize`, `radial`, `hblur`, ... |
| Zoom types | `none`, `punch_in`, `zoom_in`, `zoom_out`, `custom` (start/end scale 1.0-4.0, `center`, `easing`) |

## Rules and restrictions
- Never modify files in `reference/`, `raw_footage/`, `voiceovers/`, `music/` or `sound_effects/`.
  The engine refuses to write there.
- Render only through `render_video.py`. Exports go to `output/` and are never overwritten (`_v2`...).
- All edit decisions use exact timestamps taken from analysis or transcripts, not guesses.
- Avoid unnecessary transitions, stacked effects, constant zooming and random cuts.
- Colour: ask the user (correction auto/none, a look and its intensity) before building the timeline;
  show options with `py engine/finishing.py preview-color` (writes a contact sheet to
  `project_files/color_preview/`). Settings live in `project.color`; a clip can override with its own
  `color` block or opt out with `"color": false`. Sources in `assets/` (graphics) are left untouched.
  Keep looks subtle (intensity 0.6-0.8) and identical across clips from the same camera.
  The engine does not implement speed ramps; say so if requested.
- Never report an edit as finished until the render exists and QC is PASS (or WARN, explained).

## Expected output
- A style brief and story plan (in the reply to the user, or `project_files/edit_plan.md`).
- `project_files/timeline.json`, valid per `--validate`.
- Rendered video in `output/`.
- `project_files/edit_report.md`: clip list with timeline and source timestamps, transitions, zooms,
  audio, captions and QC results.
