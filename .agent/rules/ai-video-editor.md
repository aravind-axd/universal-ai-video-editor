---
trigger: always_on
---

# AI Video Editor

Follow every rule in `AGENTS.md` at the project root. It is the single source of truth for this project
(folders, read-only rules, the engine workflow, QC requirements, free-tools-only motion graphics).

Before editing, read the skill files in `.agents/skills/` that match the task:
video-analysis, professional-editing, sound-design, captions, quality-control, givemotion.
Engine usage is in `engine/README.md`.

- Run engine scripts from the project root with `py engine/<script>.py` (each has `--help`).
- Never write into reference/, raw_footage/, voiceovers/, sound_effects/ or music/.
- An edit is done only when `py engine/render_video.py` has produced the file in output/ and QC is PASS,
  or WARN with every warning explained.
- Use only free, local tools. No paid APIs.
