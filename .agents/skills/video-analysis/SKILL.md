---
name: video-analysis
description: Analyse reference videos, raw footage and voiceovers before any edit. Extracts metadata, frames, scene cuts, transcripts, pauses and candidate hooks into a timestamped report. Use first on every new project or new media file.
---

# Video Analysis

## Purpose
Build an accurate, timestamped understanding of every media file before editing decisions are made:
what the footage is technically (resolution, fps, audio), what it shows (frames, scenes), what is said
(transcript with word timings), and where the editorial opportunities are (hooks, pauses, clean cut points).

## When to use
- At the start of every project, on `reference/`, `raw_footage/` and `voiceovers/`.
- Whenever new media is added.
- Before the professional-editing skill plans a timeline (it depends on this output).
- When a user asks "what's in this clip", "where are the pauses", "find a hook".

## Step-by-step workflow
1. **Inventory**: list the media folders and run metadata analysis on everything:
   `py engine/analyze_video.py reference raw_footage voiceovers`
   Note mismatched resolutions, frame rates, rotation, missing audio streams and very long files.
2. **Full analysis** of each file that matters (reference videos always):
   `py engine/analyze_video.py reference/ref.mp4 --full --model small --language en`
   This runs silence detection, loudness, scene detection, transcription, frame extraction and
   candidate-moment detection. Use `--model base` for speed, `small`/`medium` for accuracy.
   Use `--no-transcribe` for footage without speech.
3. **Look at the footage**: open `project_files/frames/<name>/contact_sheet.jpg` (image) to see the
   shots. For more detail: `py engine/extract_frames.py <file> --every 2` or `--times 12.5,40`.
4. **Scenes**: if cuts look wrong, re-run with another detector or threshold:
   `py engine/detect_scenes.py <file> --detector adaptive` (busy, handheld footage) or
   `--detector threshold` (fades to black) or `--threshold 20` (more sensitive).
5. **Transcript**: read `project_files/transcripts/<name>.txt`. Check names and terms; re-run with a
   bigger model or `--language` if accuracy is poor.
6. **Interpret moments**: read the moments table in `project_files/analysis_report.md`:
   - `hook_candidate`: questions, numbers, attention words, the first line. Judge which really hooks.
   - `pause`: silence of 0.7 s or longer. Candidate to tighten.
   - `scene_cut`: visual change. Natural edit point.
   - `sentence_end`: clean cut point after a complete sentence.
7. **For reference videos**, also record the style: average shot length (`scenes.average_shot_length`),
   cuts per minute, speech pace (`words_per_minute`), and loudness. The professional-editing skill
   uses these to match pacing.
8. **Summarise** for the user: per file, duration and format, key moments with timestamps, and problems.

## Available tools
| Command | Output |
|---|---|
| `py engine/analyze_video.py <files/folders> [--full] [--model] [--language] [--no-transcribe] [--no-frames] [--pause]` | `project_files/analysis.json`, `project_files/analysis_report.md` |
| `py engine/extract_frames.py <video> [--count N / --every S / --times a,b / --scenes]` | `project_files/frames/<name>/frame_*.jpg`, `contact_sheet.jpg` |
| `py engine/detect_scenes.py <videos> [--detector content/adaptive/threshold] [--threshold] [--min-scene]` | `project_files/scenes/<name>.json` |
| `py engine/transcribe_audio.py <media> [--model] [--language] [--device]` | `project_files/transcripts/<name>.json/.srt/.txt` |
| FFprobe / FFmpeg directly | for anything not covered above |

## Rules and restrictions
- Read-only on source folders. The scripts write only to `project_files/`.
- Every claim about the footage must come from tool output or from viewing extracted frames.
  Do not describe visuals you have not looked at.
- Hook and moment detection is rule-based. Present the results as candidates, not facts.
- Transcripts can contain errors. Quote them as transcribed and flag uncertain words.
- Always give timestamps as `HH:MM:SS.mmm` or seconds, taken from the tool output.

## Expected output
- `project_files/analysis.json` with an entry per file (metadata, silences, loudness, scenes,
  transcript summary, frames, moments).
- `project_files/analysis_report.md`, a human-readable report with a timestamped moments table.
- Contact sheets, scene JSON and transcripts per file.
- A short written summary to the user: what each file contains, best hook candidates, pauses to
  remove, technical issues (for example mixed frame rates or no audio).
