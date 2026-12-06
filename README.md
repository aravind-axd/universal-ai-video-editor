# Agentic Video Editor

AI-agent video editor that works in any IDE: Claude Code, Gemini CLI, Codex, Cursor or Copilot.
Your agent follows [`AGENTS.md`](AGENTS.md) to drive a free, local Python + FFmpeg engine. The engine studies
reference edits and builds a JSON timeline with pause removal, jump zooms, animated captions, music ducking and
colour grading. Then it renders the video and checks the result.

No paid APIs. Everything runs on your machine.

## What it does

- **Analyses** reference videos and raw footage: metadata, silences, loudness, scene cuts, transcripts, key frames and candidate moments.
- **Picks the edit mode** for you: `talking_head`, `voiceover_broll` or `music_montage`.
- **Builds a timeline** (`project_files/timeline.json`) that you or the agent can edit by hand. It supports pause removal, scene-based B-roll, transitions and eased zooms.
- **Adds captions**: word-level Faster-Whisper transcripts become animated ASS captions (word highlight, pop or static).
- **Mixes the sound**: EBU R128 gain staging, music ducked under the voice, SFX placement, and automatic voice enhancement (boost, de-noise, levelling).
- **Grades the colour**: automatic correction (exposure, levels, white balance) plus looks such as `cinematic`, `warm`, `film` and `bw`.
- **Applies style presets**: `fast_reel`, `talking_head_clean`, `cinematic_vlog`, `podcast_clip`, `documentary`, `product_ad`, and you can save your own.
- **Adds motion graphics**: titles, lower-thirds and logo stings made as HTML with givemotion (MIT) or HyperFrames (Apache-2.0).
- **Checks quality**: every render is checked for decode errors, resolution, FPS, A/V sync, black frames, silence, loudness and voice clarity, and an edit report is written.

## Installation

### 1. Requirements

| Tool | Version | Needed for |
|---|---|---|
| Windows | 10 / 11 | The installer uses `winget` and `.bat` scripts |
| Python | 3.10 or newer | The editing engine (`py` launcher on PATH) |
| FFmpeg + FFprobe | Any recent build | All rendering and analysis |
| Node.js | 22 or newer | Motion graphics only (givemotion / HyperFrames) |
| An AI agent | Any | Optional: Claude Code, Gemini CLI, Codex, Cursor, Copilot... |

Disk space: allow about 1-3 GB for the Whisper models, plus room for your footage and renders.
A GPU is not required. Everything runs on the CPU.

### 2. Get the project

```bat
git clone https://github.com/aravind-axd/universal-ai-video-editor.git
cd universal-ai-video-editor
```

Or download the ZIP from GitHub and extract it.

### 3. Run the installer

Double-click `install.bat`, or run it from a terminal in the project folder:

```bat
install.bat
```

It installs:
1. **FFmpeg** (shared build) through `winget`
2. **Node.js LTS** through `winget`
3. **Python packages**: `opencv-python`, `scenedetect`, `faster-whisper`
4. **Motion-graphics tools**: givemotion and the HyperFrames skills
5. **Project config**: creates `project_files/config.json` with the defaults

**Restart your terminal (and your IDE) afterwards** so `ffmpeg` and `node` are found on PATH.

<details>
<summary>Manual install (if you don't use <code>install.bat</code>)</summary>

```bat
winget install --id Gyan.FFmpeg.Shared -e
winget install --id OpenJS.NodeJS.LTS -e
py -m pip install -r engine/requirements.txt
py -m pip install "scenedetect[opencv]"
npx -y givemotion install
py engine/config.py init
```

If FFmpeg is installed somewhere that isn't on PATH, set the paths to it:

```bat
set FFMPEG_BIN=C:\ffmpeg\bin\ffmpeg.exe
set FFPROBE_BIN=C:\ffmpeg\bin\ffprobe.exe
```
</details>

### 4. Check the installation

```bat
ffmpeg -version
py --version
py engine/config.py show          :: prints the project defaults
py tests/run_e2e_test.py          :: end-to-end test on generated media
```

The end-to-end test generates its own sample media, runs the whole pipeline and must finish without failures.

The first time you transcribe, Faster-Whisper downloads the chosen model size from Hugging Face
(`tiny`, `base`, `small`, `medium`, `large-v3`). After that it works offline.

### 5. Optional: set your defaults

```bat
py engine/config.py set style fast_reel        :: default style
py engine/config.py set aspect 9:16            :: default output shape
py engine/config.py set whisper.model small    :: transcription accuracy vs speed
py engine/config.py set mix.preset voice_first :: default audio balance
py engine/config.py set color.look warm        :: default colour grade
```

Options you type on the command line always override these defaults.

## How to use

There are two ways to work: **ask your AI agent** (easiest) or **run the commands yourself**.

### Step 1: Add your media

Copy your files into these folders. The engine only reads them and never changes them.

| Folder | Put here | Example |
|---|---|---|
| `reference/` | An edit whose style you want to copy | `reference/style_example.mp4` |
| `raw_footage/` | Camera footage | `raw_footage/talk.mp4`, `raw_footage/broll.mp4` |
| `voiceovers/` | Narration audio | `voiceovers/vo.wav` |
| `music/` | Background music only | `music/bed.mp3` |
| `sound_effects/` | Whooshes, risers, booms, hits (use descriptive names) | `sound_effects/transitions/Whoosh_Fast_01.wav` |
| `assets/` | Logos, overlays, fonts (`assets/fonts/*.ttf`) | `assets/logo.png` |

### Step 2a: Ask your AI agent

Open the project folder in your IDE, start your agent and describe the video you want. For example:

> Edit `raw_footage/talk.mp4` into a 9:16 reel in the style of the reference video.
> Remove the pauses, add word-highlight captions, put `music/bed.mp3` underneath and add whooshes on the cuts.

The agent will:
1. Run `py engine/edit_mode.py` to scan your folders and pick the edit mode and style
2. Ask you three finishing questions: **audio levels**, **colour correction** and **colour grade**
3. Analyse the reference and your footage, then transcribe the speech
4. Build `project_files/timeline.json`, then validate and render it
5. Report the QC result and point you to the file in `output/`

You can then ask for changes, such as *"make the music quieter"*, *"use the cinematic look"*
or *"cut the first 3 seconds"*, and the agent updates the timeline and renders again.

### Step 2b: Or run it yourself

**1. Find out what kind of edit you have**

```bat
py engine/edit_mode.py
```

This prints the mode (`talking_head`, `voiceover_broll` or `music_montage`), a suggested style,
any problems (such as SFX files sitting in `music/`) and the commands to run next.

**2. Analyse and transcribe**

```bat
py engine/analyze_video.py reference --full
py engine/analyze_video.py raw_footage voiceovers --full
py engine/transcribe_audio.py raw_footage/talk.mp4 --language en
py engine/sfx_library.py index
```

**3. Choose the finishing settings**

```bat
py engine/finishing.py questions       :: the three questions and the style's defaults
py engine/finishing.py looks           :: available colour looks and mix presets
py engine/finishing.py preview-color --looks natural,warm,cinematic,vibrant
py engine/finishing.py voice-check     :: is the speaker too quiet, noisy or clipped?
```

`preview-color` saves comparison frames of your own footage in `project_files/color_preview/`.

**4. Build the timeline**

Talking-head example (vertical reel):

```bat
py engine/generate_timeline.py --style fast_reel ^
   --remove-pauses raw_footage/talk.mp4 --pause 0.6 --jump-zoom 1.12 ^
   --music music/bed.mp3 --mix balanced ^
   --color-correct auto --look cinematic --intensity 0.7 ^
   --sfx sound_effects/whoosh.wav@12.4@-2db ^
   --captions project_files/transcripts/talk.json --caption-media raw_footage/talk.mp4 ^
   --highlight-words "free,today" --output my_reel.mp4
```

Voiceover + B-roll example:

```bat
py engine/generate_timeline.py --style documentary ^
   --from-scenes raw_footage/broll.mp4 --max-clip 3 ^
   --voiceover voiceovers/vo.wav --music music/bed.mp3 --mix voice_first ^
   --captions project_files/transcripts/vo.json --caption-media voiceovers/vo.wav ^
   --output explainer.mp4
```

Pick exact clips with `--clips "raw_footage/b.mp4@00:05-00:12.5"`. Clip sources are added in the order you type them.

**5. Review and adjust**

```bat
py engine/generate_timeline.py --validate project_files/timeline.json
py engine/finishing.py show                                  :: current mix and colour settings
py engine/finishing.py set --music-level -20 --look warm     :: change them without rebuilding
py engine/finishing.py measure                               :: loudness of every source
py engine/sfx_library.py cues                                :: good moments for sound effects
```

You can also edit `project_files/timeline.json` by hand: change in/out points, transitions, zooms,
caption style and so on. The format is documented in [`engine/README.md`](engine/README.md#timeline-format-project_filestimelinejson).

**6. Render**

```bat
py engine/render_video.py --preview    :: fast half-resolution draft
py engine/render_video.py              :: final render
```

The final render automatically:
- writes the video to `output/` (never overwriting, so a new version gets `_v2`, `_v3`...)
- runs the quality check and saves it to `project_files/qc/`
- writes the edit report to `project_files/edit_report.md`

An edit is finished when QC says **PASS**. If it says **WARN**, read each warning in the report.
For example, if "voice clarity" warns, raise `--voice-level` or lower the music/SFX and render again.

### Styles

| Style | Good for |
|---|---|
| `fast_reel` | 9:16 social reels: fast cuts, punchy captions |
| `talking_head_clean` | Clean talking-head videos |
| `cinematic_vlog` | Vlogs with a cinematic feel |
| `podcast_clip` | Podcast and interview clips |
| `documentary` | Narration over B-roll |
| `product_ad` | Short product promos |

```bat
py engine/styles.py list
py engine/styles.py show fast_reel
py engine/styles.py save my_reel --from fast_reel --set captions.highlight_colour=#00E5FF --set pacing.pause=0.5
```

Your saved styles live in `styles/` and can be used like built-ins: `--style my_reel`.

### Motion graphics (optional)

Titles, lower-thirds and logo stings are HTML compositions in `motion/`, rendered with givemotion:

```bat
npx givemotion check motion/intro.html
npx givemotion snapshot motion/intro.html
npx givemotion render motion/intro.html -o assets/generated/intro.mp4
```

Then add the rendered clip to `timeline.json`. The final video is still rendered by `engine/render_video.py`.

### Troubleshooting

| Problem | Fix |
|---|---|
| `ffmpeg` or `node` not found | Restart the terminal/IDE after `install.bat`, or set `FFMPEG_BIN` / `FFPROBE_BIN` |
| A command fails | Read `project_files/logs/engine.log` |
| Render stops with "invalid timeline" | Run `--validate` and fix the problems it lists (missing files, `out <= in`, times past the end of the source) |
| Rendering is slow | Use `--preview` while iterating; long 4K timelines with zooms are CPU-heavy |
| Captions are wrong or out of sync | Transcribe again with a bigger model: `--model medium` or `large-v3` |
| Voice buried under music | `py engine/finishing.py set --mix voice_first` or lower `--music-level` |
| No SFX found | Give the files descriptive names; search matches file and folder names |

## Using it with your AI agent

The agent instructions live in [`AGENTS.md`](AGENTS.md), and the skills (video analysis, professional editing,
sound design, captions, quality control, givemotion) are in [`.agents/skills/`](.agents/skills/).

| Tool | Reads |
|---|---|
| Codex, Cursor, Copilot and other AGENTS.md-aware tools | `AGENTS.md` |
| Claude Code | `AGENTS.md` / `CLAUDE.md`, skills in `.claude/skills/` |
| Gemini CLI | `GEMINI.md` by default. Point it at `AGENTS.md` (`"contextFileName": "AGENTS.md"` in `.gemini/settings.json`) or add a `GEMINI.md` that refers to it |

Before every edit, the agent asks you about audio levels, colour correction and the colour grade.
An edit counts as done only when the render exists in `output/` and its QC status is PASS
(or WARN with every warning explained).

## Project layout

```
engine/          Python editing engine (see engine/README.md for every script and the timeline format)
engine/styles/   Built-in style presets
styles/          Your saved styles
motion/          Motion-graphics compositions (HTML)
project_files/   Analysis, transcripts, timeline.json, reports, logs
output/          Rendered exports
tests/           End-to-end test
```

## Safety rules

- Nothing is ever written to `reference/`, `raw_footage/`, `voiceovers/`, `sound_effects/` or `music/`.
- Existing exports are never overwritten. New versions get `_v2`, `_v3` and so on.
- `timeline.json` is backed up before it is regenerated.
- Invalid timelines stop the render with a clear list of problems, and a failed QC check makes the render exit non-zero.

## Known limits

- Rendering runs on the CPU (libx264). For long 4K timelines, use `--preview` while you iterate.
- Hook and moment detection is rule-based. It suggests candidates; it does not make editorial decisions.
- SFX search matches file and folder names, so name your sound files descriptively.

## Documentation

- [`engine/README.md`](engine/README.md): every script, the full timeline format, mix and colour details
- [`AGENTS.md`](AGENTS.md): workflow and rules for AI agents
- Every engine script has `--help`
