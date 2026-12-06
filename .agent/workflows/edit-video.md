---
description: Edit the raw footage into a finished video from the user's prompt (style, audio, captions, render, QC)
---

1. Read `AGENTS.md` and `engine/README.md`.
2. Run `py engine/edit_mode.py`. Tell the user the mode, the suggested style and any ISSUE lines.
3. Run `py engine/styles.py list`. Map the user's prompt to a style (or `styles.py save` a variation).
4. If there is speech or narration, run the transcribe command that edit_mode suggested.
5. Look at the footage: `py engine/extract_frames.py raw_footage/<file>` and open the contact sheet.
6. Build the timeline with `py engine/generate_timeline.py --style <style> ...` using exact timestamps.
   Add music (`--music`, `--duck`) and SFX (`py engine/sfx_library.py search ...`, then `--sfx file@time`).
7. Validate: `py engine/generate_timeline.py --validate project_files/timeline.json`.
8. Preview: `py engine/render_video.py --preview`, check frames with `extract_frames.py output/<file>`.
9. Final: `py engine/render_video.py`. Read `project_files/qc/<name>_qc.md` and `project_files/edit_report.md`.
10. Report the output path, QC status and every warning to the user.
