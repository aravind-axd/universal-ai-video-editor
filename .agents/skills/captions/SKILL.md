---
name: captions
description: Create subtitles and animated burned-in captions from speech transcription. Word-by-word highlight or pop animations, emphasised keywords, custom fonts, colours and positions, kept in sync with the edited timeline.
---

# Captions

## Purpose
Add accurate, readable, on-brand captions that follow the edit exactly, with animated word
highlighting and emphasis on key words, as plain subtitle files and/or burned into the video.

## When to use
- When the user wants subtitles, captions, "TikTok/Reels style" text, or highlighted keywords.
- After the timeline is built (captions are mapped onto the edited timeline, so cut first).
- For an SRT deliverable only, transcription alone is enough (step 2).

## Step-by-step workflow
1. **Pick the speech source**: the file whose audio is heard in the edit: the voiceover
   (`voiceovers/vo.wav`) or the camera clip (`raw_footage/talk.mp4`).
2. **Transcribe with word timestamps** (if video-analysis has not already):
   `py engine/transcribe_audio.py raw_footage/talk.mp4 --model small --language en`
   This gives `project_files/transcripts/talk.json` (words), `.srt` (plain subtitles) and `.txt`.
3. **Proofread** the `.txt`. Fix misheard names and terms by editing the `"word"` and `"text"` values in
   the JSON. Keep timestamps unchanged.
4. **Enable captions in the timeline** (or pass `--captions`/`--caption-media` to `generate_timeline.py`):
   ```json
   "captions": {
     "enabled": true,
     "transcript": "project_files/transcripts/talk.json",
     "media": "raw_footage/talk.mp4",
     "offset": 0,
     "style": {
       "font": "Montserrat", "font_size": 64, "bold": true,
       "primary_colour": "#FFFFFF", "highlight_colour": "#FFD400", "emphasis_colour": "#00E5FF",
       "outline_colour": "#000000", "outline": 4, "shadow": 1,
       "position": "bottom", "margin_v": 140,
       "animation": "word_highlight", "max_words_per_line": 3, "max_chars_per_line": 24,
       "uppercase": false, "highlight_words": ["free", "today"], "emphasize_numbers": true,
       "fonts_dir": "assets/fonts"
     }
   }
   ```
   - `media` must be the same file as a clip `source` or an audio track `source`. The engine then maps
     word times through the cuts automatically (words in removed sections are dropped).
   - `animation`: `word_highlight` (phrase visible, active word coloured and slightly enlarged),
     `pop` (words appear one by one with a scale-up pop), `static` (plain phrases).
   - `highlight_words`: key words always shown in `emphasis_colour`. Pick 1-3 per sentence at most.
   - Vertical video: `position: "center"` or a larger `margin_v` to stay clear of platform UI.
   - Custom font: put the `.ttf`/`.otf` in `assets/fonts/` and use its family name in `font`.
5. **Preview the caption file** (optional): `py engine/captions.py --timeline project_files/timeline.json`
   writes `project_files/captions.ass`.
6. **Render**: `py engine/render_video.py --preview`, then check frames during speech
   (`py engine/extract_frames.py output/<name>_preview.mp4 --every 1`) for readability, line breaks
   and position. Then do the final render.
7. **Check sync** if anything looks off: transcribe the rendered output and compare the first word
   times with the plan. `offset` (seconds) shifts all captions if needed.

## Available tools
| Command | Use |
|---|---|
| `py engine/transcribe_audio.py <media> [--model] [--language]` | word timestamps + `.srt` + `.txt` |
| `py engine/captions.py --timeline FILE` / `--transcript FILE --width --height --animation` | generate/preview `.ass` |
| `timeline.captions` (see above) | burned in by `render_video.py` via FFmpeg `subtitles` (libass) |
| `assets/fonts/` | custom fonts |

## Rules and restrictions
- Captions must match what is actually said. Never paraphrase or invent text. Proofreading fixes
  recognition errors only.
- Never caption speech that was cut from the edit (the engine handles this when `media` is set correctly).
- Keep 1-2 lines and at most about 4 words per line on vertical video, and good contrast (outline or shadow).
- If the transcript has no word timestamps, the engine spreads words evenly across segments and marks
  timing as approximate. Tell the user.
- Burned-in captions cannot be removed later. Keep the `.srt` as a separate deliverable when useful.

## Expected output
- `project_files/transcripts/<name>.json/.srt/.txt`.
- `captions` block in `project_files/timeline.json`.
- Rendered video with animated captions in `output/`. The edit report lists the caption event and word counts.
