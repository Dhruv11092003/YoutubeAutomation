"""Automated quality control. A successful render is not a successful video.

Each check has a weight and a severity. Any CRITICAL failure, or a score below
READY_SCORE, sends the video to HiddenMind/needs_review/ — it is never delivered
as production-ready.
"""
from __future__ import annotations

import json
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from . import audio_processor as A
from .video_editor import probe

READY_SCORE = 85.0


@dataclass
class Check:
    group: str
    name: str
    passed: bool
    detail: str
    weight: float = 1.0
    critical: bool = False


def _ff_stderr(args: list[str]) -> str:
    return subprocess.run(["ffmpeg", "-hide_banner", "-nostats", *args], capture_output=True, text=True).stderr


def script_checks(script: dict, fact: dict, editorial: dict, plan: dict) -> list[Check]:
    text = " ".join(s["narration"] for s in script["scenes"])
    words = text.split()
    out = [Check("script", "evidence", fact.get("verdict") == "pass", f"fact-check verdict: {fact.get('verdict')}", 3, True),
           Check("script", "claim_accuracy", all(c["status"] in ("supported",) for c in fact.get("checks", []) if c["status"] != "contested_needs_caveat")
                 or fact.get("verdict") == "pass", f"{sum(c['status'] == 'supported' for c in fact.get('checks', []))}/{len(fact.get('checks', []))} claims supported", 2, True),
           Check("script", "originality", not editorial.get("similarity", {}).get("duplicates"),
                 "; ".join(editorial.get("similarity", {}).get("duplicates", [])) or "no near-duplicate of past videos", 2, True),
           Check("script", "storytelling", editorial.get("average", 0) >= 3.8, f"editor rubric average {editorial.get('average')}", 2),
           Check("script", "editorial_gate", editorial.get("passed", False), editorial.get("biggest_problem") or "passed", 2, True)]
    lo, hi = plan.get("target_duration_range", [38, 58])
    wpm = plan.get("narration_target_wpm", 160)
    out.append(Check("script", "word_count", lo * wpm * 0.8 / 60 <= len(words) <= hi * wpm * 1.0 / 60,
                     f"{len(words)} words", 1))
    toks = [re.sub(r"[^\w\u0900-\u097F']", "", t) for t in text.lower().split()]  # whole words, Devanagari-safe
    dup = [a for a, b in zip(toks, toks[1:]) if a and a == b]
    tri = [" ".join(words[i:i + 3]).lower() for i in range(len(words) - 2)]
    rep = {t for t in tri if tri.count(t) > 2 and not re.match(r"^(the|a|of|to|in|and) ", t)
           and not (script.get("story_format") == "build_chain" and re.match(r"^(this is|so you|that's called)", t))}
    out.append(Check("script", "repetition", not dup and not rep, f"doubled words {dup[:3]}, repeated phrases {sorted(rep)[:3]}", 1))
    grammar = [s for s in re.split(r"(?<=[.!?])\s+", text) if s and s[0].isascii() and s[0].isalpha() and s[0].islower()]
    out.append(Check("script", "grammar_basics", not grammar and "  " not in text, f"sentence-case issues: {grammar[:2]}", 0.5))
    return out


def visual_checks(video: Path, scenes: list[dict], assets: list[dict], duration: float) -> list[Check]:
    out = []
    p = probe(video)
    v = next((s for s in p["streams"] if s["codec_type"] == "video"), {})
    out.append(Check("visual", "resolution", (v.get("width"), v.get("height")) == (1080, 1920), f"{v.get('width')}x{v.get('height')}", 2, True))
    out.append(Check("visual", "aspect_ratio", v.get("width") and abs(v["width"] / v["height"] - 9 / 16) < 0.01, "9:16", 1, True))
    err = _ff_stderr(["-i", str(video), "-vf", "blackdetect=d=0.4:pix_th=0.06", "-an", "-f", "null", "-"])
    blacks = re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", err)
    out.append(Check("visual", "black_frames", not blacks, f"black segments: {blacks[:3]}", 2, True))
    err = _ff_stderr(["-i", str(video), "-vf", "freezedetect=n=0.002:d=3.5", "-an", "-f", "null", "-"])
    frozen = re.findall(r"freeze_start: ([\d.]+)", err)
    out.append(Check("visual", "frozen_video", not frozen, f"frozen from {frozen[:3]}", 1))
    ids = [a["asset_id"] for a in assets if a.get("source") not in ("original",)]
    out.append(Check("visual", "repeated_clips", len(ids) == len(set(ids)), f"{len(ids)} stock assets, {len(set(ids))} unique", 1.5, True))
    missing = [s["scene"] for s in scenes if not s.get("rendered")]
    out.append(Check("visual", "missing_footage", not missing, f"unrendered scenes {missing}", 2, True))
    low_rel = [a["asset_id"] for a in assets if a.get("source") in ("pexels", "pixabay", "wikimedia") and (a.get("relevance") or 0) < 5]
    out.append(Check("visual", "asset_relevance", not low_rel, f"low-relevance assets {low_rel}", 1.5))
    durs = [s.get("duration", 0) for s in scenes]
    bad = [round(d, 1) for d in durs if d < 1.2 or d > 14]
    out.append(Check("visual", "scene_duration", not bad, f"out-of-range scene durations {bad}", 1))
    stock_share = sum(1 for s in scenes if s.get("visual_type") == "stock") / max(1, len(scenes))
    out.append(Check("visual", "not_a_slideshow", stock_share <= 0.75 and len(scenes) >= 6,
                     f"{len(scenes)} scenes, stock share {stock_share:.0%}", 1))
    cuts = sum(max(1, int(s.get("cuts") or 1)) for s in scenes)  # a scene may cut between several pictures
    avg = (sum(durs) / cuts) if durs else 99
    out.append(Check("visual", "visual_pace", avg <= 6.0, f"a new picture every {avg:.1f}s on average (target <= 6s)", 1.5))
    return out


def audio_checks(final_audio: Path, narration: dict, video_duration: float, audio_report: dict, unknown_terms: list[str]) -> list[Check]:
    out = []
    loud = audio_report.get("loudness", {})
    out.append(Check("audio", "narration_present", narration.get("duration", 0) > 5 and len(narration.get("sentences", [])) > 2,
                     f"{narration.get('duration', 0):.1f}s narration", 3, True))
    clip = A.clipping_ratio(final_audio)
    out.append(Check("audio", "clipping", clip < 1e-5, f"clipped sample ratio {clip:.2e}", 2, True))
    out.append(Check("audio", "distortion_true_peak", loud.get("true_peak", 0) <= -1.0, f"true peak {loud.get('true_peak')} dBTP", 1.5))
    out.append(Check("audio", "loudness", abs(loud.get("integrated", 0) - A.TARGET_LUFS) <= 1.0, f"{loud.get('integrated')} LUFS", 1.5))
    sil = [(s, e) for s, e in A.silence_report(final_audio, -45, 1.5) if s > 0.5 and (e or video_duration) < video_duration - 0.8]
    out.append(Check("audio", "excessive_silence", not sil, f"silences {sil[:3]}", 1.5, True))
    margin = audio_report.get("voice_music_margin_db", 99)
    out.append(Check("audio", "music_balance", margin >= 12, f"voice over music ~{margin} dB", 1))
    last = max((s["end"] for s in narration.get("sentences", [])), default=0)
    out.append(Check("audio", "sync", last <= video_duration + 0.05, f"narration ends {last:.2f}s / video {video_duration:.2f}s", 2, True))
    out.append(Check("audio", "pronunciation_watchlist", True,
                     f"terms not in pronunciation dictionary (listen for these): {unknown_terms[:8]}" if unknown_terms else "none", 0.0))
    return out


def file_checks(video: Path, ass_path: Path, duration_range=(15.0, 120.0)) -> list[Check]:  # Shorts allow 3 min
    out = []
    err = _ff_stderr(["-v", "error", "-i", str(video), "-f", "null", "-"])
    out.append(Check("final", "file_integrity", not err.strip(), err.strip()[:200] or "decodes cleanly", 3, True))
    p = probe(video)
    v = next((s for s in p["streams"] if s["codec_type"] == "video"), {})
    a = next((s for s in p["streams"] if s["codec_type"] == "audio"), {})
    out.append(Check("final", "codec", v.get("codec_name") == "h264" and a.get("codec_name") == "aac",
                     f"{v.get('codec_name')}/{a.get('codec_name')}", 2, True))
    out.append(Check("final", "frame_rate", v.get("r_frame_rate") in ("30/1", "30000/1001"), v.get("r_frame_rate", ""), 1))
    dur = float(p["format"].get("duration", 0))
    out.append(Check("final", "duration", duration_range[0] <= dur <= duration_range[1], f"{dur:.1f}s", 2, True))
    out.append(Check("final", "audio_present", bool(a), "AAC track" if a else "missing", 3, True))
    vlen = float(v.get("duration") or 0)
    alen = float(a.get("duration") or 0) if a else 0.0
    out.append(Check("final", "video_audio_length_match", a and abs(vlen - alen) <= 0.3,
                     f"video track {vlen:.2f}s vs audio track {alen:.2f}s", 3, True))
    events = ass_path.read_text(encoding="utf-8").count("\nDialogue:") if ass_path.exists() else 0
    out.append(Check("final", "subtitles_present", events >= 5, f"{events} subtitle events", 2, True))
    return out


def unknown_terms(text: str, pron: dict) -> list[str]:
    caps = set(re.findall(r"(?<![.!?]\s)(?<!^)\b([A-Z][a-z]{3,})\b", text))
    common = {"The", "This", "That", "When", "What", "They", "Then", "Your", "Most", "Some", "Even", "Next", "Imagine", "People",
              "Researchers", "University", "Study", "American", "Americans", "Monday", "Friday"}
    return sorted(t for t in caps if t not in common and t.lower() not in {k.lower() for k in pron})


def evaluate(checks: list[Check]) -> dict:
    total = sum(c.weight for c in checks) or 1
    got = sum(c.weight for c in checks if c.passed)
    score = round(100 * got / total, 1)
    crit = [c for c in checks if c.critical and not c.passed]
    status = "ready_to_upload" if not crit and score >= READY_SCORE else "needs_review"
    return {"score": score, "status": status, "critical_failures": [f"{c.group}/{c.name}: {c.detail}" for c in crit],
            "checks": [asdict(c) for c in checks]}


def report_markdown(qc: dict, title: str) -> str:
    L = [f"# Quality-control report — {title}", "", f"**Score:** {qc['score']}/100 · **Status:** `{qc['status']}`", ""]
    if qc["critical_failures"]:
        L += ["## Critical failures", ""] + [f"- {x}" for x in qc["critical_failures"]] + [""]
    for g in ("script", "visual", "audio", "final"):
        L += [f"## {g.title()}", "", "| Check | Result | Detail |", "|---|---|---|"]
        for c in qc["checks"]:
            if c["group"] == g:
                L.append(f"| {c['name']}{' (critical)' if c['critical'] else ''} | {'✅' if c['passed'] else '❌'} | {c['detail']} |")
        L.append("")
    return "\n".join(L)


def save(qc: dict, path: Path, title: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.with_suffix(".json").write_text(json.dumps(qc, indent=2), encoding="utf-8")
    path.with_suffix(".md").write_text(report_markdown(qc, title), encoding="utf-8")
