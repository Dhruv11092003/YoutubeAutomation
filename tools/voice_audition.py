#!/usr/bin/env python3
"""Voice audition: the same documentary passage read by each candidate voice, fully processed
(narration chain + loudness), so you can choose the channel's voice by ear.

    python tools/voice_audition.py
Output: output/voice_audition/*.wav and output/voice_audition/AUDITION.md (objective stats).
Record your choice in channel.json -> voice.primary / voice.fallback. Changing the voice later is a
Level-2 experiment (between approved voices) or a Level-3 decision (adding a new voice).
No candidate clones or imitates a real person.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline import audio_processor as A, log, voice  # noqa: E402
from pipeline.settings import ROOT  # noqa: E402

PASSAGE = [
    {"scene": 1, "narration": "Walk into a room with a coffee stain on your shirt, and it can feel like every eye in the room is on you."},
    {"scene": 2, "narration": "In 2000, psychologist Thomas Gilovich tested that feeling at Cornell. [pause] "
                              "Students wore an embarrassing T-shirt into a room of peers, then guessed how many people noticed."},
    {"scene": 3, "narration": "They overestimated it. Your brain anchors on your own experience, and adjusts too little for everyone else's."},
]
CANDIDATES = [("kokoro:am_michael", 160), ("kokoro:am_michael", 150), ("kokoro:am_fenrir", 160), ("kokoro:am_puck", 160),
              ("kokoro:af_heart", 160), ("kokoro:af_bella", 160), ("edge:en-US-AndrewNeural", 160), ("edge:en-US-AvaNeural", 160),
              ("edge:en-US-BrianNeural", 160)]


def main() -> int:
    log.setup(level="WARNING", json_lines=False)
    out = ROOT / "output" / "voice_audition"
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for vid, wpm in CANDIDATES:
        name = f"{vid.replace(':', '_')}_{wpm}wpm"
        work = out / "tmp" / name
        try:
            nar, _ = voice.narrate(PASSAGE, work, ROOT / ".cache" / "models", vid, wpm, fallback=vid)
            if nar.voice != vid:
                raise RuntimeError("engine fell back")
            final = A.process_narration(nar.path, out / f"{name}.wav")
            loud = A.measure_loudness(final)
            speech = sum(s.end - s.start for s in nar.sentences)
            rows.append(f"| {vid} | {wpm} | {nar.wpm:.0f} | {nar.duration:.1f}s | {1 - speech / nar.duration:.0%} | "
                        f"{loud['integrated']:.1f} LUFS | `{name}.wav` |")
            print("ok", name)
        except Exception as exc:
            rows.append(f"| {vid} | {wpm} | — | — | — | — | unavailable: {str(exc)[:60]} |")
            print("skip", name, exc)
    (out / "AUDITION.md").write_text(
        "# Voice audition\n\nListen to each file with headphones. Judge: natural American delivery, documentary calm, "
        "clear names (Gilovich, Cornell), pauses that feel human, no robotic stress.\n\n"
        "| Voice | Target wpm | Measured wpm | Length | Pause share | Loudness | File |\n|---|---|---|---|---|---|---|\n"
        + "\n".join(rows) + "\n\nRecord your choice in `channel.json` -> `voice.primary` and `voice.fallback`.\n", encoding="utf-8")
    print(out / "AUDITION.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
