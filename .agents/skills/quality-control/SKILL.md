---
name: quality-control
description: Verify every export before it is called finished. Checks resolution, frame rate, duration, audio presence and loudness, A/V length, black frames, long silences, decode errors and missing media, then writes a QC report. Use after every render and before telling the user an edit is done.
---

# Quality Control

## Purpose
Prove with measurements that the exported video is technically correct and matches the timeline,
and catch problems (black frames, silence, clipping, wrong format, corrupt file) before the user does.

## When to use
- After every `render_video.py` export (the renderer runs QC automatically; review the result).
- Before reporting any edit as complete (AGENTS.md rule 8).
- On any video the user asks to check, including files not made by this engine.
- When diagnosing a playback or upload problem.

## Step-by-step workflow
1. **Run the check** (skip if the renderer just did it):
   `py engine/quality_check.py output/final.mp4 --timeline project_files/timeline.json`
   Without `--timeline`, timeline-specific checks (resolution, fps and duration vs plan, missing media) are skipped.
2. **Read the report**, `project_files/qc/<name>_qc.md`:
   | Check | FAIL / WARN means |
   |---|---|
   | decode integrity | file corrupt or truncated: re-render |
   | video / audio stream | stream missing |
   | resolution / frame rate | export doesn't match `project` settings |
   | duration | export length differs from the timeline (more than 2 frames) |
   | A/V stream length | audio and video lengths differ by more than 0.1 s (possible sync drift) |
   | black frames | unexpected black of 0.5 s or longer (intentional fades are excluded) |
   | long silences | 2 s or more of silence below -50 dB |
   | loudness | quieter than -30 LUFS, louder than -9 LUFS, or true peak above -0.5 dBTP |
   | timeline media | a timeline source file is missing |
3. **Visual spot-check**: `py engine/extract_frames.py output/final.mp4 --count 16` and view
   `contact_sheet.jpg`. Confirm framing, captions placement, zooms and no letterboxing surprises.
4. **Sync spot-check** (dialogue edits): `py engine/transcribe_audio.py output/final.mp4 --model base`
   and compare a few word times with the captions/plan.
5. **Fix and repeat**: on FAIL, fix the cause (timeline, levels, source) and re-render. On WARN,
   fix it or explain why it is acceptable (for example a deliberate pause).
6. **Report** to the user: status, output path, duration, format and any warnings with timestamps.

## Available tools
| Command | Use |
|---|---|
| `py engine/quality_check.py <video> [--timeline FILE] [--black-min S] [--silence-min S]` | full QC, exit code 2 on FAIL |
| `py engine/generate_timeline.py --validate FILE` | pre-render check for missing media / bad timestamps |
| `py engine/extract_frames.py <video>` | visual inspection |
| `py engine/transcribe_audio.py <video>` | sync verification |
| `py engine/analyze_video.py <video>` | metadata of any file |

## Rules and restrictions
- Never declare an edit finished without a QC report for that exact output file.
- Never edit a QC report or hide a warning. Report results as measured.
- QC is read-only: it never modifies the video.
- QC checks technical quality, not taste. Say so when the user asks "is it good?", and use the
  visual spot-check for an opinion.
- If a check could not run (for example no audio stream), say that rather than calling it passed.

## Expected output
- `project_files/qc/<name>_qc.md` and `.json` with status PASS / WARN / FAIL and per-check details.
- QC section in `project_files/edit_report.md` (written by the renderer).
- A clear statement to the user: final status, file path and any issues with timestamps.
