"""Retention guard: hard rules every Short must pass before it is rendered or uploaded.

Runs twice:
  * after script_engine (``check_script`` / ``enforce``): length, hook, on-screen hook text,
    loop bridge, title and description rules. Deterministic fixes are applied where they
    are safe; anything else goes back to the writer as revision notes, or rejects the script.
  * in the compositor stage (``check_render``): the real narration length, dead air in the
    voice track, and a visual change every 2-3 s in the shot plan.

Audio helpers (``compress_dead_air``, ``pause_report``) are numpy-only so they also run in
dry runs and tests.
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np

DEFAULT_FILLERS = ["hello", "hi everyone", "hey guys", "hey everyone", "welcome", "today we'll", "today we will",
                   "today i", "in this video", "did you know", "let's talk", "so today",
                   "नमस्ते", "नमस्कार", "स्वागत", "आज हम", "क्या आप जानते हैं", "क्या आपको पता है", "दोस्तों आज"]
GREETINGS = ("hello", "hi ", "hi,", "hey", "welcome", "नमस्ते", "नमस्कार", "स्वागत")
# What is left after a filler like "Today we'll ..." is still an intro, not a hook.
INTRO_VERBS = re.compile(r"^(learn|see|talk|explore|discover|look|find|understand|be|dive|answer|show|explain)\b", re.I)
VAGUE_TITLE_OPENERS = re.compile(r"^(this|these|you won'?t believe|watch|amazing|incredible|wait|omg|why this)\b", re.I)
PUNCT = ".,!?;:।…-—–\"'“”‘’()"
SENTENCE_END = re.compile(r"(?<=[.!?।])\s+")


@dataclass
class GuardResult:
    script: dict[str, Any]
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    fixes: list[str] = field(default_factory=list)
    estimate: float = 0.0

    @property
    def ok(self) -> bool:
        return not self.errors


# ------------------------------------------------------------------ settings

def settings(factory: dict[str, Any] | None) -> dict[str, Any]:
    r = dict((factory or {}).get("retention") or {})
    r.setdefault("hook_text_max_words", 6)
    r.setdefault("filler_openers", DEFAULT_FILLERS)
    r.setdefault("max_pause_seconds", 0.25)
    r.setdefault("edge_silence_seconds", 0.05)
    r.setdefault("study_short_max_pause_seconds", 0.4)
    r.setdefault("shot_seconds", [2.0, 3.0])
    r.setdefault("title_max_chars", 60)
    r.setdefault("title_keyword_window", 40)
    return r


def limits(channel: dict[str, Any], kind: str) -> tuple[float, float, float]:
    """(min, max, hard_max) seconds for one kind of video on one channel."""
    video = channel["video"]
    spec = video[kind] if isinstance(video.get(kind), dict) else video
    lo, hi = float(spec["min_seconds"]), float(spec["max_seconds"])
    return lo, hi, float(spec.get("hard_max_seconds", hi + 2))


def is_short_channel(channel: dict[str, Any]) -> bool:
    return channel.get("renderer") not in ("manim", "object3d")   # the Study channel has a long-form too


# ------------------------------------------------------------------ text helpers

def words(text: str) -> list[str]:
    return [w for w in re.split(r"\s+", str(text).strip()) if w]


def lines(script: dict[str, Any]) -> list[dict[str, str]]:
    if "beats" in script:
        return [{"role": b["role"], "text": b["text"]} for b in script["beats"]]
    return [{"role": s["beat"], "text": s["narration"]} for s in script.get("segments", [])]


def estimate_seconds(script: dict[str, Any], channel: dict[str, Any], factory: dict[str, Any] | None = None) -> float:
    """Spoken length plus the gaps the TTS stage will insert (tight gaps for Shorts)."""
    wps = float(channel["script"]["words_per_second"])
    ls = lines(script)
    spoken = sum(len(words(x["text"])) for x in ls) / wps
    if is_short_channel(channel):
        gaps = 0.05 + 0.15 * max(0, len(ls) - 1) + 0.1
    else:
        pause = float(channel["script"].get("pause_before_reveal", 0.6))
        if script.get("kind") == "short":
            pause = min(pause, float(settings(factory)["study_short_max_pause_seconds"]))
        gaps = pause * len(ls)
    return round(spoken + gaps, 2)


def filler_opener(text: str, fillers: list[str]) -> str | None:
    low = str(text).strip().lower().lstrip(PUNCT + " ")
    for f in sorted(fillers, key=len, reverse=True):
        f = f.lower()
        if low.startswith(f) and (len(low) == len(f) or not low[len(f)].isalnum() or not f[-1].isalnum()):
            return f
    return None


def strip_filler(text: str, fillers: list[str]) -> str | None:
    """Remove a filler opener. Returns None when what is left is still an intro, not a hook."""
    filler = filler_opener(text, fillers)
    if not filler:
        return text
    body = str(text).strip().lstrip(PUNCT + " ")
    if filler.startswith(GREETINGS) or filler in ("नमस्ते", "नमस्कार", "स्वागत"):
        parts = re.split(r"(?<=[.!?।,])\s+", body, maxsplit=1)   # drop the whole greeting clause
        rest = parts[1] if len(parts) > 1 else ""
    else:
        rest = body[len(filler):]
    rest = rest.lstrip(PUNCT + " ")
    rest = re.sub(r"^(that|ki|कि)\s+", "", rest, flags=re.I)
    if len(words(rest)) < 2 or INTRO_VERBS.match(rest) or filler_opener(rest, fillers):
        return None
    return rest[0].upper() + rest[1:] if rest[0].isalpha() and rest[0].isascii() else rest


def derive_hook_text(script: dict[str, Any], max_words: int) -> str:
    first = lines(script)[0]["text"] if lines(script) else script.get("title", "")
    first = SENTENCE_END.split(first.strip())[0]
    ws = [w.strip(PUNCT) for w in words(first)]
    ws = [w for w in ws if w]
    return " ".join(ws[:max_words])


def contains(haystack: str, needle: str) -> bool:
    return bool(needle) and needle.lower().strip() in str(haystack).lower()


def first_sentence(text: str) -> str:
    return SENTENCE_END.split(str(text).strip(), maxsplit=1)[0]


# ------------------------------------------------------------------ script checks

def check_script(script: dict[str, Any], channel: dict[str, Any], factory: dict[str, Any] | None = None) -> GuardResult:
    """Report every rule the script breaks (nothing is changed)."""
    cfg = settings(factory)
    res = GuardResult(script=script)
    kind = script.get("kind", "short")
    if kind != "short":
        return res  # long-form: the study flow checks in script_engine apply instead
    lo, hi, hard = limits(channel, kind)
    est = estimate_seconds(script, channel, factory)
    res.estimate = est
    if est > hard:
        res.errors.append(f"Too long: about {est:.0f}s; Shorts must be {lo:.0f}-{hi:.0f}s (hard cap {hard:.0f}s).")
    elif est > hi:
        res.warnings.append(f"About {est:.0f}s, over the {hi:.0f}s target; tighten or the voice is sped up.")
    elif est < lo - 2:
        res.errors.append(f"Too short: about {est:.0f}s; Shorts must be {lo:.0f}-{hi:.0f}s.")

    ls = lines(script)
    if ls:
        f = filler_opener(ls[0]["text"], cfg["filler_openers"])
        if f:
            res.errors.append(f"First line opens with filler ('{f}'): open on the surprising image or claim.")
    hook_text = str(script.get("on_screen_hook_text") or "").strip()
    if not hook_text:
        res.errors.append("Missing on_screen_hook_text (bold text for the first 2 seconds, max "
                          f"{cfg['hook_text_max_words']} words).")
    elif len(words(hook_text)) > int(cfg["hook_text_max_words"]):
        res.errors.append(f"on_screen_hook_text has {len(words(hook_text))} words; max {cfg['hook_text_max_words']}.")

    if is_short_channel(channel):
        bridge = str(script.get("loop_bridge") or "").strip()
        if not bridge:
            res.errors.append("Missing loop_bridge: the last line must run straight back into the first line.")
        elif ls and not contains(ls[-1]["text"], bridge) and not contains(bridge, ls[-1]["text"]):
            res.warnings.append("loop_bridge is not spoken in the last line.")

    title = str(script.get("title", ""))
    keyword = str(script.get("keyword") or "").strip()
    if len(title) > int(cfg["title_max_chars"]):
        res.errors.append(f"Title is {len(title)} characters; keep it under {cfg['title_max_chars']}.")
    if VAGUE_TITLE_OPENERS.match(title):
        res.errors.append("Title opens vaguely ('This...', 'Watch...'); front-load the specific subject.")
    if not keyword:
        res.warnings.append("No keyword field; title/description keyword rules were skipped.")
    else:
        pos = title.lower().find(keyword.lower())
        if pos < 0 or pos > int(cfg["title_keyword_window"]):
            res.errors.append(f"Title must front-load the keyword '{keyword}' (within the first "
                              f"{cfg['title_keyword_window']} characters).")
        if not contains(first_sentence(script.get("description", "")), keyword):
            res.errors.append(f"The description's first sentence must contain the exact keyword '{keyword}'.")
    return res


def tighten(script: dict[str, Any], channel: dict[str, Any], target: float,
            factory: dict[str, Any] | None = None) -> tuple[dict[str, Any], list[str]]:
    """Drop the longest middle beats (never hook, stakes, payoff or loop) until under target."""
    s = copy.deepcopy(script)
    fixes = []
    key, role_key = ("beats", "role") if "beats" in s else ("segments", "beat")
    keep_roles = {"hook", "stakes", "payoff", "twist", "loop", "cta", "problem", "solution", "takeaway"}
    floor = limits(channel, s.get("kind", "short"))[0]
    while estimate_seconds(s, channel, factory) > target:
        items = s[key]
        middle = [i for i, b in enumerate(items) if b[role_key] not in keep_roles]
        same = [i for i in middle if items[i][role_key] in ("curiosity", "intuition", "breaks", "naive", "tradeoffs")]
        if len(same) <= 2 and key == "beats":
            break
        if not middle or len(items) <= (5 if key == "beats" else 4):
            break
        drop = max(middle, key=lambda i: len(words(items[i]["text" if key == "beats" else "narration"])))
        trial = copy.deepcopy(s)
        del trial[key][drop]
        if estimate_seconds(trial, channel, factory) < floor:
            break   # dropping it would make the Short too short (the narration is then rejected)
        fixes.append(f"dropped {items[drop][role_key]} beat {drop} to tighten")
        del items[drop]
    return s, fixes


def enforce(script: dict[str, Any], channel: dict[str, Any], factory: dict[str, Any] | None = None,
            tighten_fn: Callable[[dict[str, Any], float], dict[str, Any] | None] | None = None,
            log: Callable[[str], None] = print) -> GuardResult:
    """Apply safe fixes, then re-check. Errors left in the result mean: reject or rewrite."""
    cfg = settings(factory)
    s = copy.deepcopy(script)
    fixes: list[str] = []
    if s.get("kind", "short") != "short":
        return check_script(s, channel, factory)
    lo, hi, hard = limits(channel, s.get("kind", "short"))

    if estimate_seconds(s, channel, factory) > hi and tighten_fn is not None:
        tighter = tighten_fn(s, hi)
        if tighter and estimate_seconds(tighter, channel, factory) < estimate_seconds(s, channel, factory):
            s = tighter
            fixes.append("writer tightened the script")
    if estimate_seconds(s, channel, factory) > hi:
        s, f = tighten(s, channel, hi, factory)
        fixes += f

    key, text_key = ("beats", "text") if "beats" in s else ("segments", "narration")
    if s.get(key):
        first = s[key][0][text_key]
        if filler_opener(first, cfg["filler_openers"]):
            fixed = strip_filler(first, cfg["filler_openers"])
            if fixed:
                s[key][0][text_key] = fixed
                fixes.append("removed the filler opener from the first line")

    max_words = int(cfg["hook_text_max_words"])
    hook_text = str(s.get("on_screen_hook_text") or "").strip()
    if not hook_text:
        s["on_screen_hook_text"] = derive_hook_text(s, max_words)
        fixes.append("derived on_screen_hook_text from the hook line")
    elif len(words(hook_text)) > max_words:
        s["on_screen_hook_text"] = " ".join(w.strip(PUNCT) for w in words(hook_text)[:max_words]).strip()
        fixes.append("cut on_screen_hook_text to the word limit")

    if is_short_channel(channel) and not str(s.get("loop_bridge") or "").strip() and s.get(key):
        last = s[key][-1]
        if last.get("role", last.get("beat")) in ("loop", "cta"):
            s["loop_bridge"] = last[text_key]
            fixes.append("used the last line as loop_bridge")

    keyword = str(s.get("keyword") or "").strip()
    if keyword and s.get("description") and not contains(first_sentence(s["description"]), keyword):
        s["description"] = f"{keyword[0].upper() + keyword[1:]}: {s['description']}"
        fixes.append("put the keyword in the description's first sentence")

    res = check_script(s, channel, factory)
    res.fixes = fixes
    for f in fixes:
        log(f"[retention] {s.get('id', '?')}: {f}")
    return res


# ------------------------------------------------------------------ audio

def _frame_rms(audio: np.ndarray, sr: int, win: float = 0.01) -> tuple[np.ndarray, int]:
    hop = max(1, int(sr * win))
    n = len(audio) // hop
    if n == 0:
        return np.zeros(0, np.float32), hop
    frames = audio[: n * hop].reshape(n, hop).astype(np.float64)
    return np.sqrt((frames ** 2).mean(axis=1)), hop


def silence_threshold(audio: np.ndarray, floor: float = 0.004, rel: float = 0.04) -> float:
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    return max(floor, rel * peak)


def _silent_runs(audio: np.ndarray, sr: int, threshold: float | None) -> tuple[list[tuple[int, int]], int, int]:
    """Silent runs as (start_frame, end_frame) in 10 ms frames, plus the hop and frame count."""
    rms, hop = _frame_rms(audio, sr)
    thr = silence_threshold(audio) if threshold is None else threshold
    silent = rms < thr
    runs, start = [], None
    for i, s in enumerate(silent):
        if s and start is None:
            start = i
        elif not s and start is not None:
            runs.append((start, i))
            start = None
    if start is not None:
        runs.append((start, len(silent)))
    return runs, hop, len(silent)


def pause_report(audio: np.ndarray, sr: int, threshold: float | None = None) -> dict[str, float]:
    """Leading/trailing silence and the longest internal pause, in seconds."""
    runs, hop, n = _silent_runs(audio, sr, threshold)
    if n == 0:
        return {"leading": 0.0, "trailing": 0.0, "longest_pause": 0.0}
    lead = trail = 0.0
    inner = []
    for a, b in runs:
        dur = (b - a) * hop / sr
        if a == 0:
            lead = dur
        elif b == n:
            trail = dur
        else:
            inner.append(dur)
    return {"leading": round(lead, 3), "trailing": round(trail, 3), "longest_pause": round(max(inner, default=0.0), 3)}


def compress_dead_air(audio: np.ndarray, sr: int, max_pause: float = 0.25, edge: float = 0.05,
                      threshold: float | None = None) -> tuple[np.ndarray, list[tuple[float, float]]]:
    """Trim leading/trailing silence to `edge` and squeeze inner pauses longer than `max_pause`.

    Returns the new audio and the cuts as (time in the ORIGINAL audio, seconds removed), so
    timestamps can be moved with ``remap_time``.
    """
    if audio.size == 0:
        return audio, []
    runs, hop, n = _silent_runs(audio, sr, threshold)
    keep_edge, keep_pause = int(edge * sr), int(max_pause * sr)
    cuts: list[tuple[int, int]] = []   # sample ranges to delete
    for a, b in runs:
        s0, s1 = a * hop, min(len(audio), b * hop)
        if b >= n:
            s1 = len(audio)
        length = s1 - s0
        if a == 0:
            if length > keep_edge:
                cuts.append((0, length - keep_edge))
        elif b >= n:
            if length > keep_edge:
                cuts.append((s0 + keep_edge, s1))
        elif length > keep_pause:
            mid = s0 + keep_pause // 2
            cuts.append((mid, mid + (length - keep_pause)))
    if not cuts:
        return audio, []
    pieces, pos = [], 0
    for c0, c1 in cuts:
        pieces.append(audio[pos:c0])
        pos = c1
    pieces.append(audio[pos:])
    out = np.concatenate(pieces).astype(audio.dtype)
    return out, [(c0 / sr, (c1 - c0) / sr) for c0, c1 in cuts]


def remap_time(t: float, cuts: list[tuple[float, float]]) -> float:
    """Where time t of the original audio lands after ``compress_dead_air``."""
    shift = 0.0
    for at, removed in cuts:
        if t >= at + removed:
            shift += removed
        elif t > at:
            shift += t - at
    return max(0.0, t - shift)


# ------------------------------------------------------------------ render-time checks

def check_shots(shots: list[dict[str, Any]], shot_seconds: tuple[float, float] | list[float] = (2.0, 3.0),
                total: float | None = None) -> list[str]:
    """A visual change every 2-3 s: no shot longer than the upper bound, none uselessly short."""
    lo, hi = float(shot_seconds[0]), float(shot_seconds[1])
    errors = []
    for i, s in enumerate(shots):
        dur = float(s["end"]) - float(s["start"])
        if dur > hi + 0.05:
            errors.append(f"shot {i} holds {dur:.2f}s; the picture must change every {lo:g}-{hi:g}s")
        if dur < 0.5 and 0 < i < len(shots) - 1:
            errors.append(f"shot {i} lasts only {dur:.2f}s (flicker)")
    if total is not None and shots and abs(float(shots[-1]["end"]) - total) > 0.1:
        errors.append(f"shots end at {shots[-1]['end']:.2f}s but the narration lasts {total:.2f}s")
    return errors


def check_render(script: dict[str, Any], timing: dict[str, Any], channel: dict[str, Any],
                 factory: dict[str, Any] | None = None, *, audio: np.ndarray | None = None, sr: int = 24000,
                 shots: list[dict[str, Any]] | None = None) -> GuardResult:
    """Compositor-stage gate on the real narration and shot plan (Shorts only)."""
    cfg = settings(factory)
    res = GuardResult(script=script)
    kind = script.get("kind", "short")
    if kind != "short":
        return res
    lo, hi, hard = limits(channel, kind)
    dur = float(timing["duration"])
    res.estimate = dur
    if dur > hard:
        res.errors.append(f"narration is {dur:.1f}s; over the {hard:.0f}s hard cap")
    elif dur < lo - 1.0:
        res.errors.append(f"narration is {dur:.1f}s; under {lo:.0f}s")
    if not str(script.get("on_screen_hook_text") or "").strip():
        res.errors.append("no on_screen_hook_text to show in the first 2 seconds")
    if is_short_channel(channel) and not str(script.get("loop_bridge") or "").strip():
        res.errors.append("no loop_bridge")
    if audio is not None and audio.size:
        rep = pause_report(audio, sr)
        limit = float(cfg["max_pause_seconds"] if is_short_channel(channel) else cfg["study_short_max_pause_seconds"])
        if rep["longest_pause"] > limit + 0.08:
            res.errors.append(f"dead air: a {rep['longest_pause']:.2f}s pause (max {limit:.2f}s)")
        if rep["leading"] > 0.3:
            res.errors.append(f"dead air: {rep['leading']:.2f}s of silence before the first word")
    if shots is not None:
        res.errors += check_shots(shots, cfg["shot_seconds"], total=dur)
    return res
