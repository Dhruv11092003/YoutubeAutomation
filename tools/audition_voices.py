#!/usr/bin/env python3
"""Voice audition for the three channels: the same line read by each candidate voice, scored, so the owner picks by ear.

    python tools/audition_voices.py --channel english|study|hindi [--out output/voice_audition]

Every candidate is a free voice whose licence allows commercial use: Kokoro-82M (Apache-2.0) for English and Study,
Indic Parler-TTS (Apache-2.0) for Hindi. Kokoro "blends" (two built-in voices averaged, e.g. "am_puck,am_echo")
give the channel a voice that is not one of the stock voices heard on many other channels. Nothing is cloned and no
real person's voice is imitated.

Output per channel: <out>/<channel>/NN_<label>.mp3 (loudness-normalised to -14 LUFS), scores.json and AUDITION.md:
  * clarity  - share of the script's words that Whisper (faster-whisper small) hears back, 0-100
  * wps      - spoken words per second (speech only, silence trimmed)
  * pitch    - median voice pitch in Hz (lower = deeper), a rough guide to how different two voices sound
The winner is chosen by ear; the numbers only rule out voices that are hard to understand.
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

LINES = {
    "english": ("Why don't you fall out of a roller coaster loop, even upside down? At the top, the track pushes you "
                "into your seat harder than gravity pulls you out. Watch the arrows."),
    "study": ("This is a microwave oven, cut open. Inside, a magnetron turns electricity into waves that flip back and "
              "forth two point four five billion times a second. Water molecules try to follow them, and that "
              "jostling is heat."),
    "hindi": ("सोचो यार, मम्मी ने पूरी गरम तेल में डाली और वो गुब्बारे जैसी फूल गई! असल में अंदर का पानी भाप बनकर "
              "बाहर निकलना चाहता है, और वही भाप पूरी को फुला देती है।"),
}

_PARLER_TAIL = "The recording is very clear with no background noise, close to the microphone."


def _parler(name: str, manner: str) -> dict:
    return {"engine": "indic_parler", "speaker": name, "seed": 1234, "description": f"{name} {manner} {_PARLER_TAIL}"}


CANDIDATES: dict[str, list[tuple[str, dict]]] = {
    # English Shorts (Dhruv11): quick, curious, American. am_michael is the current voice (baseline).
    "english": [
        ("current_am_michael", {"engine": "kokoro", "voice": "am_michael", "speed": 1.05, "lang_code": "a"}),
        ("am_puck", {"engine": "kokoro", "voice": "am_puck", "speed": 1.05, "lang_code": "a"}),
        ("am_fenrir", {"engine": "kokoro", "voice": "am_fenrir", "speed": 1.05, "lang_code": "a"}),
        ("am_echo", {"engine": "kokoro", "voice": "am_echo", "speed": 1.05, "lang_code": "a"}),
        ("am_liam", {"engine": "kokoro", "voice": "am_liam", "speed": 1.05, "lang_code": "a"}),
        ("af_heart", {"engine": "kokoro", "voice": "af_heart", "speed": 1.05, "lang_code": "a"}),
        ("af_nicole", {"engine": "kokoro", "voice": "af_nicole", "speed": 1.05, "lang_code": "a"}),
        ("blend_puck_echo", {"engine": "kokoro", "voice": "am_puck,am_echo", "speed": 1.05, "lang_code": "a"}),
        ("blend_michael_fenrir", {"engine": "kokoro", "voice": "am_michael,am_fenrir", "speed": 1.05, "lang_code": "a"}),
        ("blend_heart_nicole", {"engine": "kokoro", "voice": "af_heart,af_nicole", "speed": 1.05, "lang_code": "a"}),
    ],
    # Study / real-objects 3D: calm documentary narrator, distinct from the English channel (British set).
    "study": [
        ("current_bm_george", {"engine": "kokoro", "voice": "bm_george", "speed": 0.95, "lang_code": "b"}),
        ("bm_fable", {"engine": "kokoro", "voice": "bm_fable", "speed": 0.95, "lang_code": "b"}),
        ("bm_lewis", {"engine": "kokoro", "voice": "bm_lewis", "speed": 0.95, "lang_code": "b"}),
        ("bm_daniel", {"engine": "kokoro", "voice": "bm_daniel", "speed": 0.95, "lang_code": "b"}),
        ("bf_emma", {"engine": "kokoro", "voice": "bf_emma", "speed": 0.95, "lang_code": "b"}),
        ("bf_isabella", {"engine": "kokoro", "voice": "bf_isabella", "speed": 0.95, "lang_code": "b"}),
        ("blend_george_lewis", {"engine": "kokoro", "voice": "bm_george,bm_lewis", "speed": 0.95, "lang_code": "b"}),
        ("blend_fable_daniel", {"engine": "kokoro", "voice": "bm_fable,bm_daniel", "speed": 0.95, "lang_code": "b"}),
        ("blend_emma_isabella", {"engine": "kokoro", "voice": "bf_emma,bf_isabella", "speed": 0.95, "lang_code": "b"}),
    ],
    # Hindi (ChintuKaGyaan): warm storyteller. Rohit with the current description is the baseline.
    "hindi": [
        ("current_rohit", _parler("Rohit", "speaks in a warm, friendly, storytelling tone at a moderate pace with clear "
                                           "pronunciation and gentle expressiveness.")),
        ("rohit_lively", _parler("Rohit", "speaks in a lively, playful, expressive tone at a slightly fast pace with "
                                          "clear pronunciation.")),
        ("divya", _parler("Divya", "speaks in a warm, friendly, storytelling tone at a moderate pace with clear "
                                   "pronunciation and gentle expressiveness.")),
        ("divya_lively", _parler("Divya", "speaks in a lively, playful, expressive tone at a slightly fast pace with "
                                          "clear pronunciation.")),
        ("aman", _parler("Aman", "speaks in a warm, friendly, storytelling tone at a moderate pace with clear "
                                 "pronunciation and gentle expressiveness.")),
        ("rani", _parler("Rani", "speaks in a warm, friendly, storytelling tone at a moderate pace with clear "
                                 "pronunciation and gentle expressiveness.")),
    ],
}

WHISPER_LANG = {"english": "en", "study": "en", "hindi": "hi"}


def words(text: str) -> list[str]:
    """Lower-case words without punctuation (Latin and Devanagari letters, digits)."""
    text = re.sub(r"[^\w\s]", " ", text.lower().replace("’", "'").replace("'", ""))
    return text.split()


def clarity(script: str, heard: str) -> float:
    """Share (0-100) of the script's words matched, in order, by what was heard."""
    a, b = words(script), words(heard)
    if not a:
        return 0.0
    m = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    return round(100.0 * sum(blk.size for blk in m.get_matching_blocks()) / len(a), 1)


def validate() -> list[str]:
    """Every candidate uses an allowed engine, and labels are unique per channel."""
    from kaggle_pipeline.tts_engine import FORBIDDEN_ENGINES
    errors = []
    for ch, cands in CANDIDATES.items():
        labels = [label for label, _ in cands]
        if len(set(labels)) != len(labels):
            errors.append(f"{ch}: duplicate labels")
        for label, cfg in cands:
            if any(f in cfg["engine"] for f in FORBIDDEN_ENGINES) or cfg["engine"] not in ("kokoro", "indic_parler"):
                errors.append(f"{ch}/{label}: engine {cfg['engine']!r} not allowed")
    return errors


def median_pitch(audio, sr: int) -> float | None:
    try:
        import librosa
        import numpy as np
        f0, voiced, _ = librosa.pyin(audio.astype("float32"), fmin=60, fmax=400, sr=sr, frame_length=1024)
        f0 = f0[voiced] if voiced is not None else f0
        f0 = f0[~np.isnan(f0)]
        return round(float(np.median(f0)), 1) if len(f0) else None
    except Exception:
        return None


def run(channel: str, out: Path) -> list[dict]:
    import numpy as np
    from kaggle_pipeline import audio_utils, tts_engine

    line = LINES[channel]
    folder = out / channel
    folder.mkdir(parents=True, exist_ok=True)
    whisper = tts_engine._load_whisper()
    rows = []
    for n, (label, cfg) in enumerate(CANDIDATES[channel], 1):
        t0 = time.time()
        try:
            if cfg["engine"] == "kokoro":
                parts = tts_engine.KokoroEngine(cfg).synth([line])
            else:
                parts = tts_engine.SubprocessIndicEngine(cfg, folder / f"work_{label}").synth([line])
        except Exception as exc:  # one bad candidate must not end the audition
            rows.append({"n": n, "label": label, "voice": cfg, "error": str(exc)[:300]})
            print(f"{channel} {label}: FAILED {str(exc)[:200]}", flush=True)
            continue
        audio = audio_utils.trim_silence(np.concatenate(parts), tts_engine.SR)
        audio = audio_utils.normalise_lufs(audio, tts_engine.SR)
        wav = folder / f"{n:02d}_{label}.wav"
        audio_utils.write_wav(wav, audio, tts_engine.SR)
        segs, _ = whisper.transcribe(tts_engine.audio_16k(wav), language=WHISPER_LANG[channel], beam_size=5)
        heard = " ".join(s.text.strip() for s in segs)
        secs = len(audio) / tts_engine.SR
        mp3 = wav.with_suffix(".mp3")
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(wav), "-b:a", "128k", str(mp3)], check=True)
        wav.unlink()
        row = {"n": n, "label": label, "voice": cfg, "file": mp3.name, "seconds": round(secs, 2),
               "wps": round(len(words(line)) / secs, 2) if secs else None, "clarity": clarity(line, heard),
               "pitch_hz": median_pitch(audio, tts_engine.SR), "heard": heard, "render_s": round(time.time() - t0, 1)}
        rows.append(row)
        print(f"{channel} {label}: clarity {row['clarity']}  {row['wps']} w/s  pitch {row['pitch_hz']}  "
              f"({row['render_s']}s)", flush=True)
    (folder / "scores.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")
    md = [f"# {channel} voice audition", "", f"Line: {line}", "",
          "| # | voice | clarity | words/s | pitch Hz | file |", "|---|---|---|---|---|---|"]
    for r in rows:
        if "error" in r:
            md.append(f"| {r['n']} | {r['label']} | failed: {r['error'][:80]} | | | |")
        else:
            md.append(f"| {r['n']} | {r['label']} | {r['clarity']} | {r['wps']} | {r['pitch_hz']} | {r['file']} |")
    (folder / "AUDITION.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--channel", choices=sorted(CANDIDATES), required=True)
    ap.add_argument("--out", default="output/voice_audition")
    a = ap.parse_args(argv)
    errors = validate()
    if errors:
        print("\n".join(errors))
        return 2
    rows = run(a.channel, Path(a.out))
    return 0 if any("error" not in r for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
