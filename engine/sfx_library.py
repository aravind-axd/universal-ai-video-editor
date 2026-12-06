"""Index and search the local sound_effects/ folder, and list sync points for SFX.

  py engine/sfx_library.py index                         # scan sound_effects/ -> project_files/sfx_index.json
  py engine/sfx_library.py search whoosh transition      # ranked matches by filename/folder tags
  py engine/sfx_library.py cues                          # candidate SFX sync points in timeline.json

Tags come from file and folder names (e.g. sound_effects/transitions/Whoosh_Fast_01.wav
-> transitions, whoosh, fast). Name your files descriptively for good matches.
Cues are timeline moments (cuts, transitions, zooms, emphasised caption words).
Choosing the right sound is the editor's job: this tool only finds what exists.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from common import (AUDIO_EXTS, DIRS, PROJECT_FILES, EngineError, fmt_ts, get_logger, load_json,
                    now_iso, probe_media, rel, resolve_path, save_json)

log = get_logger("sfx_library")
INDEX_JSON = PROJECT_FILES / "sfx_index.json"

SYNONYMS = {
    "whoosh": {"swoosh", "swish", "woosh", "transition", "swipe"},
    "impact": {"hit", "boom", "thud", "punch", "slam"},
    "pop": {"click", "bubble", "blip", "tick"},
    "riser": {"rise", "build", "uplifter", "tension"},
    "ding": {"bell", "chime", "notification", "success"},
    "glitch": {"digital", "error", "static"},
    "downlifter": {"drop", "fall", "down", "downer"},
    "reverse": {"suction", "rewind", "reversed"},
}


def _tags(path: Path, root: Path) -> list[str]:
    parts = list(path.relative_to(root).parent.parts) + [path.stem]
    words = []
    for p in parts:
        p = re.sub(r"([a-z])([A-Z])", r"\1 \2", p)
        words += [w.lower() for w in re.split(r"[^A-Za-z]+", p) if len(w) > 1]
    return sorted(set(words))


def build_index() -> dict:
    root = DIRS["sound_effects"]
    if not root.is_dir():
        raise EngineError(f"Folder not found: {root}")
    items = []
    for f in sorted(x for x in root.rglob("*") if x.suffix.lower() in AUDIO_EXTS):
        try:
            meta = probe_media(f, log)
        except EngineError as exc:
            log.warning("Skipping unreadable file %s: %s", f, exc)
            continue
        items.append({"file": rel(f), "name": f.stem, "tags": _tags(f, root),
                      "duration": round(meta["duration"] or 0, 3),
                      "channels": meta["audio"][0]["channels"] if meta["audio"] else None})
    index = {"generated_at": now_iso(), "count": len(items), "items": items}
    save_json(index, INDEX_JSON)
    log.info("Indexed %d sound effects -> %s", len(items), rel(INDEX_JSON))
    return index


def search(terms: list[str], limit: int = 10, max_duration: float | None = None) -> list[dict]:
    index = load_json(INDEX_JSON) if INDEX_JSON.is_file() else build_index()
    wanted = {t.lower() for t in terms}
    expanded = set(wanted)
    for t in wanted:
        for k, syns in SYNONYMS.items():
            if t == k or t in syns:
                expanded |= {k} | syns
    results = []
    for it in index["items"]:
        if max_duration and it["duration"] > max_duration:
            continue
        tags = set(it["tags"])
        score = 2 * len(tags & wanted) + len(tags & (expanded - wanted))
        if score:
            results.append({**it, "score": score})
    return sorted(results, key=lambda r: (-r["score"], r["duration"]))[:limit]


def timeline_cues(timeline: str | Path) -> list[dict]:
    from generate_timeline import compute_layout
    tl = load_json(timeline)
    layout = compute_layout(tl)
    cues = []
    for c in layout["clips"][1:]:
        if c["transition"] == "cut":
            cues.append({"time": round(c["start"], 3), "type": "cut", "suggest": "subtle whoosh/pop only if the cut is a scene or topic change"})
        else:
            mid = c["start"] + c["transition_duration"] / 2
            cues.append({"time": round(c["start"], 3), "type": f"transition:{c['transition']}",
                         "suggest": f"whoosh peaking near {fmt_ts(mid)}"})
    for c in layout["clips"]:
        z = c["clip"].get("zoom", {})
        if z.get("type") == "punch_in":
            cues.append({"time": round(c["start"], 3), "type": "punch_in", "suggest": "soft impact / pop"})
        elif z.get("type") in ("zoom_in", "zoom_out"):
            cues.append({"time": round(c["start"], 3), "type": z["type"], "suggest": "riser / swell under the move (optional)"})
    cap = tl.get("captions", {})
    if cap.get("enabled") and cap.get("style", {}).get("highlight_words"):
        from captions import load_words, map_to_timeline
        words, _ = load_words(load_json(cap["transcript"]))
        keys = {w.lower().strip(".,!?") for w in cap["style"]["highlight_words"]}
        for w in map_to_timeline(words, tl, layout):
            if w["word"].lower().strip(".,!?") in keys:
                cues.append({"time": round(w["start"], 3), "type": "emphasis_word", "word": w["word"],
                             "suggest": "pop / ding accent"})
    return sorted(cues, key=lambda c: c["time"])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("index")
    s = sub.add_parser("search")
    s.add_argument("terms", nargs="+")
    s.add_argument("--limit", type=int, default=10)
    s.add_argument("--max-duration", type=float)
    c = sub.add_parser("cues")
    c.add_argument("--timeline", default=str(PROJECT_FILES / "timeline.json"))
    a = ap.parse_args(argv)
    try:
        if a.cmd == "index":
            idx = build_index()
            print(f"{idx['count']} sound effects indexed -> {rel(INDEX_JSON)}")
        elif a.cmd == "search":
            res = search(a.terms, a.limit, a.max_duration)
            if not res:
                print("No matching sound effects. Check sound_effects/ file names, or run 'index' again.")
            for r in res:
                print(f"{r['score']:>2}  {r['duration']:>6.2f}s  {r['file']}  tags={','.join(r['tags'])}")
        else:
            for cue in timeline_cues(resolve_path(a.timeline)):
                print(f"{fmt_ts(cue['time'])}  {cue['type']:<22} {cue.get('word', '')}  {cue['suggest']}")
        return 0
    except EngineError as exc:
        log.error(str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
