"""Project defaults shared by every engine script and every IDE agent (project_files/config.json).

  py engine/config.py show                      # effective settings (defaults + config.json)
  py engine/config.py init                      # write config.json with all defaults
  py engine/config.py set style fast_reel       # change one value (dotted keys for nested values)
  py engine/config.py set whisper.model small
  py engine/config.py set aspect 9:16
  py engine/config.py set aspect null           # back to "use the source footage's shape"
  py engine/config.py set mix.preset voice_first     # default audio balance for every edit
  py engine/config.py set mix.music_db -20           # music 20 dB under the voice
  py engine/config.py set color.look warm            # default grade

Command-line options always win over config.json; config.json wins over built-in defaults.
Everything here is free and local: no API keys are read or stored.
"""
from __future__ import annotations

import argparse
import copy
import json
import sys

from common import PROJECT_FILES, EngineError, get_logger, load_json, rel, save_json

log = get_logger("config")
CONFIG_JSON = PROJECT_FILES / "config.json"

DEFAULTS: dict = {
    "style": None,              # default style preset for generate_timeline (None = no style)
    "aspect": None,             # "9:16" | "16:9" | "1:1" | "4:5" | None (= keep source shape)
    "whisper": {"model": "base", "language": None, "device": "auto"},
    "voice": {"engine": "kokoro", "voice": None, "speed": 1.0},   # used from Phase 4 (AI voice)
    "music": {"volume": 0.12, "duck": True},        # legacy (only with --legacy-volumes)
    "mix": {"preset": None},                         # e.g. {"preset": "voice_first", "music_db": -20}
    "color": {"correct": None, "look": None},        # e.g. {"correct": "auto", "look": "warm"}
    "loudness": -14,
}


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config() -> dict:
    """Built-in defaults overlaid with project_files/config.json (if present)."""
    user = load_json(CONFIG_JSON) if CONFIG_JSON.is_file() else {}
    if not isinstance(user, dict):
        raise EngineError(f"{rel(CONFIG_JSON)} must contain a JSON object")
    return _merge(DEFAULTS, user)


def get(key: str, default=None):
    node = load_config()
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def _parse_value(raw: str):
    try:
        return json.loads(raw)          # numbers, true/false, null, lists, objects
    except json.JSONDecodeError:
        return raw                      # plain strings (fast_reel, 9:16, small)


def set_value(key: str, raw: str) -> dict:
    cfg = load_json(CONFIG_JSON) if CONFIG_JSON.is_file() else copy.deepcopy(DEFAULTS)
    parts = key.split(".")
    node = cfg
    for part in parts[:-1]:
        node = node.setdefault(part, {})
        if not isinstance(node, dict):
            raise EngineError(f"'{part}' is not a group of settings")
    node[parts[-1]] = _parse_value(raw)
    save_json(cfg, CONFIG_JSON)
    log.info("config: %s = %r", key, node[parts[-1]])
    return cfg


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show")
    sub.add_parser("init")
    s = sub.add_parser("set")
    s.add_argument("key")
    s.add_argument("value")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "show":
            print(json.dumps(load_config(), indent=2))
            print(f"(source: {rel(CONFIG_JSON) if CONFIG_JSON.is_file() else 'built-in defaults'})")
        elif a.cmd == "init":
            if CONFIG_JSON.is_file():
                print(f"{rel(CONFIG_JSON)} already exists; use 'set' to change values.")
            else:
                save_json(DEFAULTS, CONFIG_JSON)
                print(f"Written {rel(CONFIG_JSON)}")
        else:
            set_value(a.key, a.value)
            print(json.dumps(load_config(), indent=2))
        return 0
    except EngineError as exc:
        log.error(str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
