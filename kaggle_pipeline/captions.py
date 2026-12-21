"""Styled word-by-word (karaoke) captions as an ASS file for FFmpeg's libass.

libass shapes text with HarfBuzz, so Devanagari conjuncts and matras render correctly with
Noto Sans Devanagari. Cards hold a few words; the spoken word is highlighted and pops slightly.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

DEVANAGARI_RANGE = ("\u0900", "\u097F")
PUNCT_BREAK = (".", "?", "!", "।", ",", ";", ":", "…")


def _ts(seconds: float) -> str:
    seconds = max(0.0, seconds)
    h = int(seconds // 3600)
    m = int(seconds % 3600 // 60)
    s = seconds % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _clean(word: str, upper: bool) -> str:
    word = word.replace("{", "(").replace("}", ")").replace("\\", "/")
    return word.upper() if upper else word


def _ovr(colour: str) -> str:
    """Style colours are &HAABBGGRR; override tags want &HBBGGRR&."""
    hexpart = colour.upper().replace("&H", "").replace("&", "")
    return "&H" + hexpart[-6:].rjust(6, "0") + "&"


def cards(words: list[dict[str, Any]], per_card: int) -> list[list[dict[str, Any]]]:
    out: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    for w in words:
        if cur and (w.get("segment") != cur[-1].get("segment") or len(cur) >= per_card):
            out.append(cur)
            cur = []
        cur.append(w)
        if w["word"].endswith(PUNCT_BREAK) and len(cur) >= 2:
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def caption_style(cfg: dict[str, Any], kind: str) -> dict[str, Any]:
    size = cfg.get(f"size_{kind}", cfg.get("size", 80))
    margin = cfg.get(f"margin_v_{kind}", cfg.get("margin_v", 400))
    return {"font": cfg["font"], "size": int(size), "primary": cfg.get("primary", "&H00FFFFFF"),
            "highlight": cfg.get("highlight", "&H0000E5FF"), "outline": int(cfg.get("outline", 5)),
            "margin_v": int(margin), "per_card": int(cfg.get("words_per_card", 3)),
            "upper": bool(cfg.get("uppercase", False)), "spacing": float(cfg.get("letter_spacing", 0))}


def build_ass(words: list[dict[str, Any]], cfg: dict[str, Any], width: int, height: int, kind: str = "short",
              end_time: float | None = None) -> str:
    st = caption_style(cfg, kind)
    if any(DEVANAGARI_RANGE[0] <= ch <= DEVANAGARI_RANGE[1] for w in words for ch in w["word"]):
        st["spacing"] = 0  # libass shapes letter-spaced text glyph by glyph: matras would detach
    header = (
        "[Script Info]\nScriptType: v4.00+\nWrapStyle: 0\nScaledBorderAndShadow: yes\n"
        f"PlayResX: {width}\nPlayResY: {height}\nYCbCr Matrix: TV.709\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding\n"
        f"Style: Cap,{st['font']},{st['size']},{st['primary']},&H000000FF,&H00000000,&H96000000,-1,0,0,0,100,100,{st['spacing']:g},0,"
        f"1,{st['outline']},3,2,{int(width * 0.08)},{int(width * 0.08)},{st['margin_v']},1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    events = []
    groups = cards(words, st["per_card"])
    for gi, card in enumerate(groups):
        nxt = groups[gi + 1][0]["start"] if gi + 1 < len(groups) else (end_time or card[-1]["end"] + 0.4)
        card_end = min(nxt, card[-1]["end"] + 0.45)
        for wi, w in enumerate(card):
            start = w["start"]
            end = card[wi + 1]["start"] if wi + 1 < len(card) else card_end
            if end <= start:
                continue
            parts = []
            for j, other in enumerate(card):
                txt = _clean(other["word"], st["upper"])
                if j == wi:
                    parts.append(r"{\c" + _ovr(st["highlight"]) + r"\fscx108\fscy108}" + txt + r"{\c"
                                 + _ovr(st["primary"]) + r"\fscx100\fscy100}")
                else:
                    parts.append(txt)
            intro = r"{\fad(40,0)\fscx88\fscy88\t(0,90,\fscx100\fscy100)}" if wi == 0 else ""
            events.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},Cap,,0,0,0,,{intro}{' '.join(parts)}")
    return header + "\n".join(events) + "\n"


def write_ass(path: Path, words: list[dict[str, Any]], cfg: dict[str, Any], width: int, height: int,
              kind: str = "short", end_time: float | None = None) -> Path:
    path = Path(path)
    path.write_text(build_ass(words, cfg, width, height, kind, end_time), encoding="utf-8")
    return path
