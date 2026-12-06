# Video Editing Skills

Five skills that together cover a professional editing workflow. Each skill is a folder with a
`SKILL.md` (purpose, when to use, workflow, tools, rules, expected output). Every tool a skill
mentions is a real script in `engine/`; see `engine/README.md`.

```
              reference/ raw_footage/ voiceovers/
                            |
                   1. video-analysis
           metadata, frames, scenes, transcripts, moments
                            |  project_files/analysis.json
                   2. professional-editing
        style brief -> story plan -> timeline.json (cuts, zooms, transitions)
                     /                       \
          3. sound-design                 4. captions
   music, ducking, SFX on cues     word-timed animated captions
                     \                       /
                 render_video.py  ->  output/<name>.mp4
                            |
                   5. quality-control
        QC report + edit report -> only then "done"
```

| # | Skill | Reads | Writes |
|---|---|---|---|
| 1 | `video-analysis` | source media | `analysis.json`, `analysis_report.md`, frames, scenes, transcripts |
| 2 | `professional-editing` | analysis, transcripts | `timeline.json` (clips), renders |
| 3 | `sound-design` | timeline, `sound_effects/`, `music/`, `voiceovers/` | `timeline.json` (`audio_tracks`, loudness) |
| 4 | `captions` | transcripts, timeline | `timeline.json` (`captions`) |
| 5 | `quality-control` | rendered output, timeline | `qc/<name>_qc.md`, verdict |

## How they connect
- **One shared timeline.** Editing, sound design and captions all edit `project_files/timeline.json`.
  The renderer turns that file into the video. Nothing is edited "by hand" in FFmpeg outside it.
- **Timeline time vs source time.** Analysis and transcripts use source time. Cuts move everything.
  `generate_timeline.py --summary` shows where each clip sits; captions are remapped automatically;
  SFX `start` values are in timeline time.
- **Loop until QC passes.** Any skill can change the timeline; re-render with
  `render_video.py --preview` while iterating, and do a final render plus QC at the end.

## Typical request flow
"Edit my talking-head clip like the reference, add music and captions":
1. video-analysis on `reference/` and `raw_footage/`, then a style brief.
2. professional-editing: `--remove-pauses`, `--jump-zoom`, B-roll from scenes, then timeline.json.
3. sound-design: music bed with ducking and a few SFX on cues, loudness -14.
4. captions: `word_highlight` style with key words emphasised.
5. render, then quality-control, then report to the user with the output path and QC status.

Project-wide rules live in `AGENTS.md` at the project root and apply to every skill.
