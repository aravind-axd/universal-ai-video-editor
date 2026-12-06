"""Generate animated ASS captions from a Faster-Whisper transcript.

The renderer calls this automatically when timeline.captions.enabled is true.
Run it directly to preview the caption file:

  py engine/captions.py --timeline project_files/timeline.json
  py engine/captions.py --transcript project_files/transcripts/vo.json --width 1080 --height 1920 \
      --animation pop --highlight-words "free,today"

Animations:
  static          one phrase at a time
  word_highlight  phrase stays on screen, the spoken word is coloured (karaoke style)
  pop             words appear one by one with a scale-up pop

Transcript times are mapped onto the edited timeline: words inside removed
sections are dropped and the rest are shifted to where the clip now sits.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from common import (PROJECT_FILES, EngineError, assert_safe_output, get_logger, load_json,
                    parse_time, rel, resolve_path)

log = get_logger("captions")

ALIGN = {"bottom": 2, "center": 5, "top": 8}


def hex_to_ass(colour: str, alpha: int = 0) -> str:
    c = colour.strip().lstrip("#")
    if not re.fullmatch(r"[0-9A-Fa-f]{6}", c):
        raise EngineError(f"Colour must be #RRGGBB, got {colour!r}")
    r, g, b = c[0:2], c[2:4], c[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def ass_time(sec: float) -> str:
    cs = int(round(max(0.0, sec) * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def ass_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "(").replace("}", ")").replace("\n", " ")


def load_words(transcript: dict) -> tuple[list[dict], bool]:
    """Flatten to [{word,start,end}]. Falls back to evenly split segments (approximate)."""
    words, approximate = [], False
    for seg in transcript.get("segments", []):
        if seg.get("words"):
            words += [{"word": w["word"], "start": float(w["start"]), "end": float(w["end"])}
                      for w in seg["words"] if w["word"].strip()]
        else:
            toks = seg["text"].split()
            if not toks:
                continue
            approximate = True
            step = (seg["end"] - seg["start"]) / len(toks)
            words += [{"word": t, "start": seg["start"] + i * step, "end": seg["start"] + (i + 1) * step}
                      for i, t in enumerate(toks)]
    return words, approximate


def map_to_timeline(words: list[dict], tl: dict, layout: dict) -> list[dict]:
    cap = tl.get("captions", {})
    media = rel(resolve_path(cap["media"])) if cap.get("media") else None
    offset = float(cap.get("offset", 0) or 0)
    total = layout["total"]
    mapped: list[dict] = []

    track = next((t for t in tl.get("audio_tracks", []) if media and t["source"] == media), None)
    clip_hits = [c for c in layout["clips"] if media and c["source"] == media]
    if track:
        shift = parse_time(track.get("start", 0)) - parse_time(track.get("in", 0)) + offset
        tin = parse_time(track.get("in", 0))
        tout = parse_time(track["out"]) if track.get("out") is not None else float("inf")
        mapped = [{**w, "start": w["start"] + shift, "end": w["end"] + shift}
                  for w in words if tin <= w["start"] < tout]
    elif clip_hits:
        for c in clip_hits:
            for w in words:
                if c["in"] <= w["start"] < c["out"]:
                    s = c["start"] + (w["start"] - c["in"]) + offset
                    e = c["start"] + (min(w["end"], c["out"]) - c["in"]) + offset
                    mapped.append({**w, "start": s, "end": max(e, s + 0.05)})
    else:
        mapped = [{**w, "start": w["start"] + offset, "end": w["end"] + offset} for w in words]
    mapped = [w for w in mapped if w["start"] < total]
    for w in mapped:
        w["end"] = min(w["end"], total)
    return sorted(mapped, key=lambda w: w["start"])


def chunk_words(words: list[dict], max_words: int, max_chars: int, gap: float = 0.6) -> list[list[dict]]:
    chunks, cur = [], []
    for w in words:
        if cur:
            text_len = len(" ".join(x["word"] for x in cur + [w]))
            if (len(cur) >= max_words or text_len > max_chars or w["start"] - cur[-1]["end"] > gap
                    or re.search(r"[.?!]$", cur[-1]["word"])):
                chunks.append(cur)
                cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)
    return chunks


def _norm(word: str) -> str:
    return re.sub(r"[^\w%$€£']", "", word.lower())


def build_ass(words: list[dict], width: int, height: int, style: dict) -> tuple[str, int]:
    st = {**style}
    primary = hex_to_ass(st.get("primary_colour", "#FFFFFF"))
    hl = hex_to_ass(st.get("highlight_colour", "#FFD400"))
    emph = hex_to_ass(st.get("emphasis_colour", "#00E5FF"))
    outline_c = hex_to_ass(st.get("outline_colour", "#000000"))
    back = hex_to_ass(st.get("outline_colour", "#000000"), 0x80)
    align = ALIGN.get(st.get("position", "bottom"), 2)
    margin_v = int(st.get("margin_v", round(height * 0.1)))
    margin_lr = round(width * 0.06)
    anim = st.get("animation", "word_highlight")
    upper = bool(st.get("uppercase"))
    emph_words = {_norm(w) for w in st.get("highlight_words", [])}
    emph_numbers = bool(st.get("emphasize_numbers", True))

    header = "\n".join([
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {width}", f"PlayResY: {height}",
        "WrapStyle: 0", "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,{st.get('font', 'Arial')},{int(st.get('font_size', 60))},{primary},{primary},"
        f"{outline_c},{back},{-1 if st.get('bold', True) else 0},0,0,0,100,100,0,0,1,"
        f"{st.get('outline', 4)},{st.get('shadow', 1)},{align},{margin_lr},{margin_lr},{margin_v},1",
        "", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text", ""])

    def label(w):
        t = ass_escape(w["word"])
        return t.upper() if upper else t

    def is_emph(w):
        n = _norm(w["word"])
        return n in emph_words or (emph_numbers and bool(re.search(r"\d", n)))

    def styled(w, colour=None, extra=""):
        colour = colour or (emph if is_emph(w) else None)
        if not colour and not extra:
            return label(w)
        return "{" + (f"\\c{colour}" if colour else "") + extra + "}" + label(w) + "{\\r}"

    events = []
    chunks = chunk_words(words, int(st.get("max_words_per_line", 4)), int(st.get("max_chars_per_line", 28)))
    for ci, chunk in enumerate(chunks):
        nxt = chunks[ci + 1][0]["start"] if ci + 1 < len(chunks) else None
        chunk_end = chunk[-1]["end"] + 0.25
        if nxt is not None:
            chunk_end = min(chunk_end, nxt)
        chunk_end = max(chunk_end, chunk[-1]["start"] + 0.1)
        if anim == "static":
            text = " ".join(styled(w) for w in chunk)
            events.append((chunk[0]["start"], chunk_end, text))
            continue
        for k, w in enumerate(chunk):
            start = w["start"] if k else chunk[0]["start"]
            end = chunk[k + 1]["start"] if k + 1 < len(chunk) else chunk_end
            if end - start < 0.02:
                continue
            if anim == "word_highlight":
                text = " ".join(styled(x, hl, "\\fscx108\\fscy108") if j == k else styled(x)
                                for j, x in enumerate(chunk))
            else:  # pop
                shown = [styled(x) for x in chunk[:k]]
                shown.append(styled(w, hl, "\\fscx70\\fscy70\\t(0,90,\\fscx100\\fscy100)"))
                text = " ".join(shown)
            events.append((start, end, text))

    body = "\n".join(f"Dialogue: 0,{ass_time(s)},{ass_time(e)},Default,,0,0,0,,{t}" for s, e, t in events)
    return header + body + "\n", len(events)


def write_captions_for_timeline(tl: dict, layout: dict, out_path: Path) -> dict:
    cap = tl["captions"]
    transcript = load_json(cap["transcript"])
    words, approximate = load_words(transcript)
    if approximate:
        log.warning("Transcript has no word timestamps; caption timing is approximate")
    mapped = map_to_timeline(words, tl, layout)
    if not mapped:
        raise EngineError("No transcript words fall inside the edited timeline; check captions.media/offset")
    p = tl["project"]
    text, n = build_ass(mapped, int(p["width"]), int(p["height"]), cap.get("style", {}))
    assert_safe_output(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")
    log.info("Captions: %d words, %d events -> %s", len(mapped), n, rel(out_path))
    return {"path": out_path, "words": len(mapped), "events": n, "approximate": approximate}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--timeline")
    ap.add_argument("--transcript")
    ap.add_argument("--width", type=int, default=1920)
    ap.add_argument("--height", type=int, default=1080)
    ap.add_argument("--animation", choices=["static", "word_highlight", "pop"])
    ap.add_argument("--highlight-words")
    ap.add_argument("--out", default=str(PROJECT_FILES / "captions.ass"))
    a = ap.parse_args(argv)
    try:
        from generate_timeline import compute_layout, default_caption_style, new_timeline, require_valid
        if a.timeline:
            tl = load_json(a.timeline)
            if not tl.get("captions", {}).get("enabled"):
                raise EngineError("captions.enabled is false in this timeline")
            require_valid(tl)
        elif a.transcript:
            tl = new_timeline(a.width, a.height)
            tl["captions"].update({"enabled": True, "transcript": a.transcript})
            tr = load_json(a.transcript)
            tl["clips"] = [{"id": "c", "source": "", "in": 0, "out": max(tr.get("duration", 0), 0.1), "order": 1}]
        else:
            raise EngineError("Give --timeline or --transcript")
        st = tl["captions"].setdefault("style", default_caption_style(int(tl["project"]["height"])))
        if a.animation:
            st["animation"] = a.animation
        if a.highlight_words:
            st["highlight_words"] = [w.strip() for w in a.highlight_words.split(",")]
        res = write_captions_for_timeline(tl, compute_layout(tl), resolve_path(a.out))
        print(f"{res['events']} caption events -> {rel(res['path'])}")
        return 0
    except EngineError as exc:
        log.error(str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
