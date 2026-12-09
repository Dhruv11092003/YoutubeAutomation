"""Professional kinetic subtitles (ASS, burned in by libass).

Styles (an experiment variable — Level 2):
  phrase_based      short phrases (<= 5 words / 2 lines) at lower-centre; each word
                    fills from muted to white as it is spoken (karaoke fill).
  keyword_emphasis  1-3 word cards; storyboard keywords appear larger, uppercase,
                    in the video's accent colour with a gentle scale-in.
Placement stays inside the Shorts safe area (above the caption/UI zone).
"""
from __future__ import annotations

import re
from pathlib import Path

from .brand_system import H, PAPER, W, Look


def _ass_color(rgb, alpha: int = 0) -> str:
    r, g, b = rgb
    return f"&H{alpha:02X}{b:02X}{g:02X}{r:02X}"


def _ts(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _clean(word: str) -> str:
    return re.sub(r"[^\w'%$-]", "", word.lower())


def group_words(words: list[tuple[str, float, float]], max_words: int = 5, max_chars: int = 30) -> list[list]:
    groups, cur = [], []
    for w in words:
        cur.append(w)
        text = " ".join(x[0] for x in cur)
        if len(cur) >= max_words or len(text) >= max_chars or re.search(r"[.?!,;:—]$", w[0]):
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    return groups


def build_ass(words: list[tuple[str, float, float]], look: Look, keywords: set[str] | None = None,
              style: str | None = None, y_margin: int = 640, max_words: int = 3) -> str:
    style = style or look.subtitle_style
    keywords = {_clean(k) for k in (keywords or set())}
    acc = _ass_color(look.accent)
    white = _ass_color((255, 255, 255))
    yellow = _ass_color((255, 214, 10))
    muted = _ass_color((150, 155, 165))
    # y_margin 640 = centre-low: above the Shorts UI and the bottom vignette (the comedy channel uses the floor area)
    from . import lang
    font = lang.caption_font()
    spacing = 1 if lang.is_english() else 0  # letter spacing breaks Devanagari shaping (matras, conjuncts)
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Phrase,{font},112,{yellow},{white},&H00000000,&H99000000,0,0,0,0,100,100,{spacing},0,1,9,5,2,60,60,{y_margin},1
Style: Card,{font},92,{white},{white},&H00000000,&H99000000,0,0,0,0,100,100,{spacing},0,1,7,4,2,80,80,{y_margin},1
Style: Key,{font},108,{yellow},{yellow},&H00000000,&H99000000,0,0,0,0,100,100,{spacing},0,1,8,4,2,70,70,{y_margin},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    if style == "keyword_emphasis":
        for g in group_words(words, max_words=3, max_chars=18):
            start, end = g[0][1], g[-1][2] + 0.08
            parts, is_key = [], False
            for w, _, _ in g:
                if _clean(w) in keywords:
                    is_key = True
                    parts.append(f"{{\\fn{font}\\c{acc}\\fs104}}{w.upper()}{{\\r}}")
                else:
                    parts.append(w)
            anim = "{\\fscx86\\fscy86\\t(0,140,\\fscx100\\fscy100)\\fad(60,60)}"
            lines.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},{'Key' if is_key else 'Card'},,0,0,0,,{anim}{' '.join(parts)}")
    else:  # bold karaoke: 2-3 words at a time, each word turns yellow as it is spoken, small pop on entry
        groups = group_words(words, max_words=max_words, max_chars=16 if max_words >= 3 else 14)
        for gi, g in enumerate(groups):
            start = g[0][1]
            nxt = groups[gi + 1][0][1] if gi + 1 < len(groups) else g[-1][2] + 0.25
            end = max(g[-1][2] + 0.05, min(nxt, g[-1][2] + 0.6))  # no gap and no overlap between groups
            parts = []
            for w, ws, we in g:
                k = max(1, int(round((we - ws) * 100)))
                txt = w if _clean(w) not in keywords else f"{{\\c{acc}}}{w}{{\\r}}"
                parts.append(f"{{\\kf{k}}}{txt}")
            pop = "{\\fscx88\\fscy88\\t(0,90,\\fscx100\\fscy100)}"
            lines.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},Phrase,,0,0,0,,{pop}{' '.join(parts)}")
    return header + "\n".join(lines) + "\n"


def write_ass(path: Path, words, look: Look, keywords=None, style=None, y_margin: int = 640,
              max_words: int = 3) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(build_ass(words, look, keywords, style, y_margin, max_words), encoding="utf-8")
    return path


def write_srt(path: Path, words) -> Path:
    """Plain SRT (uploaded alongside the video as a closed-caption file for accessibility)."""
    out = []
    for i, g in enumerate(group_words(words, 7, 42), 1):
        def f(t):
            ms = int(round(t * 1000))
            return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
        out.append(f"{i}\n{f(g[0][1])} --> {f(g[-1][2])}\n{' '.join(w[0] for w in g)}\n")
    path.write_text("\n".join(out), encoding="utf-8")
    return path
