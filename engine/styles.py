"""Editing style presets: pacing, framing, transitions, zooms, captions and audio mix in one JSON file.

  py engine/styles.py list                                   # built-in + your styles
  py engine/styles.py show fast_reel                         # full JSON of one style
  py engine/styles.py save my_reel --from fast_reel --set captions.highlight_colour=#00E5FF --set pacing.pause=0.5
  py engine/styles.py validate my_reel

Built-in presets live in engine/styles/ (read only). Your styles are saved to styles/ in the
project root and take priority over a built-in style with the same name.
Use a style with:  py engine/generate_timeline.py --style fast_reel ...
Command-line options always override the style.

Sections used by generate_timeline today: format, pacing, transition, zoom, captions, audio, color.
audio: mix_preset, voice_db, music_db, sfx_db, duck_db (dB vs the voice), duck, voice_enhance, loudness, fades.
color: correct (auto|none), look, intensity and manual knobs (see py engine/finishing.py looks).
Sections stored for later phases (the timeline keeps them under "style"): music, sfx_rules, voice, motion.
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import sys

from common import ENGINE_DIR, PROJECT_ROOT, EngineError, get_logger, load_json, rel, save_json

log = get_logger("styles")

BUILTIN_DIR = ENGINE_DIR / "styles"
USER_DIR = PROJECT_ROOT / "styles"

ASPECTS = {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1080, 1080), "4:5": (1080, 1350)}
SECTIONS = {"name", "description", "format", "pacing", "transition", "zoom", "captions", "audio", "color",
            "music", "sfx_rules", "voice", "motion"}
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")


def style_paths() -> dict[str, dict]:
    found = {}
    for origin, folder in (("built-in", BUILTIN_DIR), ("yours", USER_DIR)):
        if folder.is_dir():
            for f in sorted(folder.glob("*.json")):
                found[f.stem] = {"path": f, "origin": origin}   # user styles override built-ins
    return found


def load_style(name: str) -> dict:
    paths = style_paths()
    if name not in paths:
        raise EngineError(f"Unknown style '{name}'. Available: {', '.join(sorted(paths)) or 'none'}")
    style = load_json(paths[name]["path"])
    errors = validate_style(style)
    if errors:
        raise EngineError(f"Style '{name}' is invalid:\n  - " + "\n  - ".join(errors))
    style["name"] = name
    return style


def validate_style(s: dict) -> list[str]:
    from generate_timeline import CAPTION_ANIMATIONS, CAPTION_POSITIONS, FITS, TRANSITIONS
    errors = []
    if not isinstance(s, dict):
        return ["style must be a JSON object"]
    for k in s:
        if k not in SECTIONS:
            errors.append(f"unknown section '{k}' (allowed: {', '.join(sorted(SECTIONS))})")
    f = s.get("format", {})
    if f.get("aspect") not in (None, *ASPECTS):
        errors.append(f"format.aspect must be one of {list(ASPECTS)} or null")
    if f.get("fit") not in (None, *FITS):
        errors.append(f"format.fit must be one of {sorted(FITS)}")
    t = s.get("transition", {})
    if t.get("type") not in (None, *TRANSITIONS):
        errors.append(f"transition.type '{t.get('type')}' is not a known transition")
    c = s.get("captions", {})
    if c.get("animation") not in (None, *CAPTION_ANIMATIONS):
        errors.append(f"captions.animation must be one of {sorted(CAPTION_ANIMATIONS)}")
    if c.get("position") not in (None, *CAPTION_POSITIONS):
        errors.append(f"captions.position must be one of {sorted(CAPTION_POSITIONS)}")
    for sec, key, lo, hi in (("pacing", "pause", 0.1, 5), ("pacing", "pad", 0, 1), ("pacing", "min_clip", 0.1, 30),
                             ("pacing", "max_clip", 0.3, 120), ("transition", "duration", 0.05, 3),
                             ("zoom", "jump_zoom", 1.0, 2.0), ("zoom", "slow_zoom", 1.0, 2.0),
                             ("audio", "music_volume", 0, 2), ("audio", "loudness", -40, -5),
                             ("audio", "fade_in", 0, 10), ("audio", "fade_out", 0, 10),
                             ("captions", "font_size_ratio", 0.02, 0.15),
                             ("audio", "voice_db", -20, 20), ("audio", "music_db", -40, 10),
                             ("audio", "sfx_db", -40, 15), ("audio", "duck_db", 0, 16),
                             ("color", "intensity", 0, 1)):
        v = s.get(sec, {}).get(key)
        if v is not None and not (isinstance(v, (int, float)) and lo <= v <= hi):
            errors.append(f"{sec}.{key} must be a number between {lo} and {hi} (got {v!r})")
    from finishing import LOOKS, MIX_PRESETS
    a, col = s.get("audio", {}), s.get("color", {})
    if a.get("mix_preset") not in (None, *MIX_PRESETS):
        errors.append(f"audio.mix_preset must be one of {list(MIX_PRESETS)}")
    if col.get("look") not in (None, *LOOKS):
        errors.append(f"color.look must be one of {list(LOOKS)}")
    if col.get("correct") not in (None, "auto", "none"):
        errors.append("color.correct must be 'auto' or 'none'")
    return errors


def _parse_value(raw: str):
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def save_style(name: str, base: str | None, sets: list[str], description: str | None) -> dict:
    if not _NAME_RE.match(name):
        raise EngineError("Style names use lowercase letters, digits, _ and - (e.g. my_reel)")
    style = copy.deepcopy(load_style(base)) if base else {}
    for item in sets:
        if "=" not in item:
            raise EngineError(f"--set needs section.key=value (got {item})")
        key, raw = item.split("=", 1)
        parts = key.strip().split(".")
        if len(parts) != 2:
            raise EngineError(f"--set key must be section.key, e.g. captions.uppercase (got {key})")
        style.setdefault(parts[0], {})[parts[1]] = _parse_value(raw.strip())
    style["name"] = name
    style["description"] = description or (f"Based on {base}" if base else style.get("description", ""))
    errors = validate_style(style)
    if errors:
        raise EngineError("Style is invalid:\n  - " + "\n  - ".join(errors))
    out = USER_DIR / f"{name}.json"
    if (BUILTIN_DIR / f"{name}.json").is_file():
        log.warning("Your style '%s' overrides the built-in preset with the same name", name)
    save_json(style, out)
    log.info("Style saved: %s", rel(out))
    return style


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    s = sub.add_parser("show")
    s.add_argument("name")
    v = sub.add_parser("validate")
    v.add_argument("name")
    sv = sub.add_parser("save")
    sv.add_argument("name")
    sv.add_argument("--from", dest="base", help="style to start from")
    sv.add_argument("--set", action="append", default=[], help="section.key=value (repeatable)")
    sv.add_argument("--description")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "list":
            for name, info in style_paths().items():
                st = load_json(info["path"])
                aspect = (st.get("format") or {}).get("aspect") or "source"
                print(f"{name:<22} {info['origin']:<9} {aspect:<7} {st.get('description', '')}")
        elif a.cmd == "show":
            print(json.dumps(load_style(a.name), indent=2))
        elif a.cmd == "validate":
            load_style(a.name)
            print(f"Style '{a.name}' is valid.")
        else:
            st = save_style(a.name, a.base, a.set, a.description)
            print(json.dumps(st, indent=2))
            print(f"Saved styles/{a.name}.json")
        return 0
    except EngineError as exc:
        log.error(str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
