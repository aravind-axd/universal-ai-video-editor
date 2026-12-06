---
name: sound-design
description: Add and balance audio for an edit. Analyses voiceover and footage, searches the local sound_effects folder, recommends SFX for visual actions and dialogue, places them at exact timeline timestamps, and controls music vs dialogue levels with ducking and loudness targets.
---

# Sound Design

## Purpose
Make the edit sound professional: clear dialogue, music that supports without competing, and sound
effects that land exactly on the visual action, all at consistent, safe loudness.

## When to use
- After the professional-editing skill has a valid `project_files/timeline.json`.
- When the user asks for music, SFX, ducking, "make it sound better", or level fixes.
- When QC reports loudness, clipping or long-silence problems.

## Step-by-step workflow
1. **Analyse the audio sources**:
   `py engine/analyze_video.py voiceovers music --full --no-frames` (music: add `--no-transcribe`).
   Note each file's loudness (LUFS), true peak, silences and transcript timing.
2. **Index the SFX library**: `py engine/sfx_library.py index` (re-run when files are added).
3. **Find sync points**: `py engine/sfx_library.py cues` lists timeline times of cuts, transitions,
   punch-ins and emphasised caption words. Also check `generate_timeline.py --summary` for clip
   start times. All times are **timeline** times (after cuts), not source times.
4. **Choose sounds**: search for what each moment needs:
   `py engine/sfx_library.py search whoosh --max-duration 1.5`, `search impact`, `search pop`,
   `search riser`. Search uses file and folder names plus synonyms. Listen-check by reading
   duration and tags. If nothing suitable exists, tell the user rather than forcing a bad match.
   Guidelines:
   - Transitions / whip moves: whoosh, timed so its peak lands on the cut (start roughly 0.1-0.3 s before).
   - Punch-in / text emphasis: soft pop or impact, at the exact frame.
   - Lists / numbers on screen: subtle click or pop per item.
   - Reveals / build-ups: riser ending on the reveal (start = reveal time - riser duration).
   - Less is more: at most about one accent every 2-3 s; none under important dialogue words.
5. **Add audio to the timeline**: edit `audio_tracks` in `project_files/timeline.json`:
   ```json
   {"type": "sfx", "source": "sound_effects/whoosh.wav", "start": 12.25, "in": 0, "out": null, "volume": 1.0, "gain_db": -2, "fade_in": 0, "fade_out": 0}
   {"type": "music", "source": "music/bed.mp3", "start": 0, "volume": 1.0, "loop": true, "duck": true, "fade_in": 1.0, "fade_out": 2.0}
   {"type": "voiceover", "source": "voiceovers/vo.wav", "start": 0.5, "volume": 1.0}
   ```
   (or use `--music/--sfx file@time[@-2db]/--voiceover file@start` when generating).
6. **Set levels: ask the user first** (`py engine/finishing.py questions`). Levels live in
   `project.mix` and are dB relative to the voice. Every source is measured (LUFS) and gain-staged, so
   a quiet narration and a loud mastered song end up where the faders say:
   - Presets: `voice_first` (music -22, SFX -8, duck 8), `balanced` (-16, -6, 6), `music_forward` (-11, -5, 6),
     `punchy_sfx` (-15, -2, 6). Faders: `--voice-level`, `--music-level` (music under speech),
     `--sfx-level`, `--duck-level` (dB the music dips while someone speaks; it comes back up in pauses).
   - Change an existing timeline: `py engine/finishing.py set --music-level -20 --sfx-level -4`.
   - Check before rendering: `py engine/finishing.py measure` (source LUFS, gain, resulting level per track).
   - In mix mode a track's `volume` is ignored except 0 (mute); use `gain_db` for one-off trims.
   - Voice enhance (`auto`, default): `py engine/finishing.py voice-check` measures each speaker source
     (level, noise floor in 50 ms windows, loudness range, clipping). At render time a quiet voice is boosted
     (up to +36 dB), background noise is reduced (afftdn, its 25 ms latency compensated so lip sync holds),
     uneven sentences are levelled (dynaudnorm), then high-pass + gentle compressor with measured make-up
     gain. `--voice-enhance basic|off` to reduce it. Clipping is only reported.
   - After the render, QC "voice clarity" compares the dialogue stem with the music+SFX stem while
     someone speaks: PASS when the voice is >= 8 dB above them; WARN/FAIL means the speaker is masked.
   - Set `project.loudness_target` (-14 LUFS for YouTube/social, -16 for podcasts or quieter content).
     A limiter is always applied. `--legacy-volumes` restores the old raw-volume behaviour.
   - `keep_audio: false` on a clip mutes camera audio (for example B-roll under a voiceover).
7. **Validate, then preview**: `py engine/generate_timeline.py --validate project_files/timeline.json`,
   then `py engine/render_video.py --preview`.
8. **Verify** the final render's QC loudness and true-peak lines and the long-silence check.

## Available tools
| Command | Use |
|---|---|
| `py engine/sfx_library.py index / search <terms> / cues` | library index, search, timeline sync points |
| `py engine/analyze_video.py <audio> --full` | loudness (LUFS/true peak), silences, transcript timing |
| `py engine/transcribe_audio.py` | word timestamps for dialogue-synced accents |
| `audio_tracks` in timeline.json | types `voiceover`, `dialogue`, `music`, `sfx`: `start`, `in`, `out`, `volume`, `fade_in`, `fade_out`, music `loop`, `duck`, `duck_amount` |
| `project.loudness_target`, `project.fade_in/fade_out` | final loudness normalisation and fades |
| Renderer audio chain | 48 kHz stereo, dialogue bus, sidechain ducking, amix, alimiter, optional loudnorm |

## Rules and restrictions
- Use only files that exist in `sound_effects/`, `music/` and `voiceovers/`. Never invent sound files
  or claim a sound exists without seeing it in the index.
- Never write into or overwrite audio source files. All processing happens in the render.
- Times in `audio_tracks.start` are timeline seconds. Convert from source time using the layout
  (`--summary`) when needed.
- Dialogue intelligibility comes first; music and SFX must never mask speech.
- The engine has no EQ, de-noise or reverb tools. If audio needs repair, say so instead of claiming it was fixed.

## Expected output
- Updated `audio_tracks` in `project_files/timeline.json`, with each SFX placed on an exact timestamp.
- A cue list for the user: time, sound file, reason, volume.
- After rendering: QC loudness between about -16 and -12 LUFS (when targeted), true peak below -0.5 dBTP,
  no unintended long silences, and audio summary in `project_files/edit_report.md`.
