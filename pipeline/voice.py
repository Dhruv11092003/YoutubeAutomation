"""Narration: one consistent, natural American voice.

Primary  : Kokoro-82M (Apache-2.0) via kokoro-onnx, runs locally on CPU, deterministic,
           no account, no terms-of-service risk. Default voice `am_michael`.
Fallback : Microsoft Edge TTS (`en-US-AndrewNeural`) via the unofficial edge-tts
           package. Free but unofficial and occasionally blocked, so it is the fallback.
Neither clones or imitates a real person's voice.

Features: pronunciation dictionary (respelling), sentence-level synthesis with
controlled pauses, speed calibrated to a target words-per-minute, and exact
sentence timings + estimated word timings for subtitle sync.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import wave
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import log, net
from .settings import ROOT

L = log.get(__name__)
SR = 24000
KOKORO_FILES = {
    "kokoro-v1.0.int8.onnx": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.int8.onnx",
    "voices-v1.0.bin": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin",
}
KOKORO_BASE_WPM = 176.0   # measured on trimmed speech: am_michael at speed 1.0 ~ 184 wpm
PAUSES = {"sentence": 0.30, "comma_heavy": 0.18, "scene": 0.45, "explicit": 0.60}
DEFAULT_VOICE = "edge:en-US-AndrewNeural"
FALLBACK_VOICE = "kokoro:am_michael"


@dataclass
class Word:
    text: str
    start: float
    end: float


@dataclass
class Sentence:
    text: str
    start: float
    end: float
    words: list[Word] = field(default_factory=list)


@dataclass
class Narration:
    path: Path
    duration: float
    sentences: list[Sentence]
    voice: str
    wpm: float

    def to_json(self) -> dict:
        return {"path": str(self.path), "duration": self.duration, "voice": self.voice, "wpm": round(self.wpm, 1),
                "sentences": [{"text": s.text, "start": round(s.start, 3), "end": round(s.end, 3),
                               "words": [[w.text, round(w.start, 3), round(w.end, 3)] for w in s.words]}
                              for s in self.sentences]}


# ------------------------------------------------------------ text handling
def load_pronunciations() -> dict[str, str]:
    p = ROOT / "data" / "pronunciation.json"
    d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    return {k: v for k, v in d.items() if not k.startswith("_")}


def apply_pronunciation(text: str, table: dict[str, str] | None = None) -> str:
    table = table if table is not None else load_pronunciations()
    for term in sorted(table, key=len, reverse=True):
        text = re.sub(r"(?<![\w-])" + re.escape(term) + r"(?![\w-])", table[term], text, flags=re.I)
    return text


def speakable(text: str) -> str:
    """Normalise symbols so TTS reads them naturally (subtitles keep the original)."""
    from . import lang
    if not lang.is_english():
        return re.sub(r"\s+", " ", text.replace("%", " प्रतिशत").replace("—", ", ").replace("–", " से ")).strip()
    t = text.replace("%", " percent").replace("&", " and ").replace("—", ", ").replace("–", " to ")
    t = re.sub(r"\$(\d+)", r"\1 dollars", t)
    t = re.sub(r"\b(\d{4})s\b", r"\1s", t)
    return re.sub(r"\s+", " ", t).strip()


def split_sentences(text: str) -> list[str]:
    """Sentences; a sentence followed by an explicit [pause] marker ends with the marker kept as '⏸'."""
    out = []
    for chunk_i, chunk in enumerate(text.split("[pause]")):
        parts = [p.strip() for p in re.split(r"(?<=[.!?।])\s+(?=[A-Z0-9\"“\u0900-\u097F])", chunk.strip()) if p.strip()]
        if out and chunk_i > 0:
            out[-1] = out[-1] + "⏸"
        out.extend(parts)
    return out


def _synth(eng, text: str, vname: str, wpm: int):
    if hasattr(eng, "synth_words"):
        return eng.synth_words(text, vname, wpm)
    return eng.synth(text, vname, wpm), None


def merge_short(sentences: list[str], min_words: int = 4) -> list[str]:
    """Join very short sentences ("By a lot.") onto a neighbour: some TTS services return no audio for them,
    and a fragment read on its own sounds clipped anyway."""
    out: list[str] = []
    for s in sentences:
        if out and len(s.rstrip("⏸").split()) < min_words and not out[-1].endswith("⏸"):
            out[-1] = out[-1] + " " + s
        else:
            out.append(s)
    if len(out) > 1 and len(out[0].rstrip("⏸").split()) < min_words and not out[0].endswith("⏸"):
        out[1] = out[0] + " " + out[1]
        out.pop(0)
    return out


def _syllables(word: str) -> int:
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return 1
    groups = re.findall(r"[aeiouy]+", w)
    n = len(groups) - (1 if w.endswith("e") and len(groups) > 1 else 0)
    return max(1, n)


def _word_times(sentence: str, start: float, end: float) -> list[Word]:
    words = sentence.split()
    weights = [_syllables(w) + (0.6 if re.search(r"[,;:]$", w) else 0) for w in words]
    tot = sum(weights) or 1
    t, out = start, []
    for w, wt in zip(words, weights):
        d = (end - start) * wt / tot
        out.append(Word(w, t, t + d))
        t += d
    return out


def _trim(audio: np.ndarray, thresh: float = 0.01) -> np.ndarray:
    idx = np.where(np.abs(audio) > thresh)[0]
    if not len(idx):
        return audio
    a, b = max(0, idx[0] - int(0.02 * SR)), min(len(audio), idx[-1] + int(0.06 * SR))
    return audio[a:b]


# ------------------------------------------------------------ engines
class KokoroEngine:
    name = "kokoro"

    def __init__(self, models_dir: Path):
        from kokoro_onnx import Kokoro  # lazy: heavy import
        models_dir.mkdir(parents=True, exist_ok=True)
        for fn, url in KOKORO_FILES.items():
            net.download(url, models_dir / fn, timeout=600)
        self.k = Kokoro(str(models_dir / "kokoro-v1.0.int8.onnx"), str(models_dir / "voices-v1.0.bin"))

    def voices(self) -> list[str]:
        return [v for v in self.k.get_voices() if v.startswith(("am_", "af_"))]

    def synth(self, text: str, voice: str, wpm: float) -> np.ndarray:
        speed = float(np.clip(wpm / KOKORO_BASE_WPM, 0.85, 1.25))
        audio, sr = self.k.create(text, voice=voice, speed=speed, lang="en-us")
        if sr != SR:
            raise RuntimeError(f"unexpected sample rate {sr}")
        return np.asarray(audio, dtype=np.float32)


class EdgeEngine:
    name = "edge"

    def __init__(self, tmp: Path):
        import edge_tts  # noqa: F401
        self.tmp = tmp
        tmp.mkdir(parents=True, exist_ok=True)

    def synth(self, text: str, voice: str, wpm: float) -> np.ndarray:
        return self.synth_words(text, voice, wpm)[0]

    def synth_words(self, text: str, voice: str, wpm: float) -> tuple[np.ndarray, list[tuple[float, float]]]:
        """Audio plus EXACT word timings [(start_s, end_s)] reported by the service (WordBoundary events).
        The free service occasionally returns no audio from datacenter IPs: retried with backoff."""
        import time as _t
        import edge_tts
        rate = int(round((wpm / 165.0 - 1) * 100))
        last = None
        for attempt in range(6):
            audio, bounds = bytearray(), []
            # the service sometimes returns nothing for one exact (text, rate) pair and works at a rate 1% away
            # (reproduced Dec 8 with 'ताकि साफ दिखे।' at -3%): nudge the rate on each retry, inaudible to a viewer
            r = rate + (0, 1, -1, 2, -2, 0)[attempt]
            async def run():
                name, _, pitch = voice.partition("|")  # "hi-IN-MadhurNeural|+15Hz" = same voice, higher pitch
                c = edge_tts.Communicate(text, name, rate=f"{r:+d}%", pitch=pitch or "+0Hz",
                                         proxy=os.environ.get("HTTPS_PROXY"), boundary="WordBoundary")
                async for ch in c.stream():
                    if ch["type"] == "audio":
                        audio.extend(ch["data"])
                    elif ch["type"] == "WordBoundary":
                        bounds.append((ch["offset"] / 1e7, (ch["offset"] + ch["duration"]) / 1e7))
            try:
                asyncio.run(run())
                if audio:
                    break
            except Exception as exc:
                last = exc
            _t.sleep(1.5 * (attempt + 1))
        else:
            raise RuntimeError(f"Edge TTS returned no audio: {last}")
        out = self.tmp / f"edge_{abs(hash((text, voice, rate)))}.mp3"
        out.write_bytes(bytes(audio))
        pcm = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(out), "-f", "f32le", "-ac", "1", "-ar", str(SR), "-"],
                             capture_output=True, check=True).stdout
        return np.frombuffer(pcm, dtype=np.float32).copy(), bounds


def _engine_for(voice_id: str, models_dir: Path, tmp: Path):
    engine, _, name = voice_id.partition(":")
    if engine == "kokoro":
        return KokoroEngine(models_dir), name
    if engine == "edge":
        return EdgeEngine(tmp), name
    raise ValueError(f"unknown voice engine in {voice_id!r}")


def write_wav(path: Path, audio: np.ndarray, sr: int = SR) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def narrate(scenes: list[dict], out_dir: Path, models_dir: Path, voice: str = DEFAULT_VOICE, wpm: float = 160,
            fallback: str = FALLBACK_VOICE, pause_style: str = "natural") -> tuple[Narration, list[dict]]:
    """Synthesize every scene's narration into one track. Returns the narration and per-scene timing.

    pause_style: "natural" (default pauses) | "measured" (+25% pauses) | "brisk" (-25%).
    """
    scale = {"natural": 1.0, "measured": 1.25, "brisk": 0.75, "tight": 0.5}.get(pause_style, 1.0)
    from . import lang
    table = load_pronunciations() if lang.is_english() else {}
    try:
        eng, vname = _engine_for(voice, models_dir, out_dir / "tmp")
        used = voice
    except Exception as exc:  # model download or import failure -> fallback voice
        L.warning(f"primary voice {voice} unavailable ({exc}); using fallback {fallback}")
        eng, vname = _engine_for(fallback, models_dir, out_dir / "tmp")
        used = fallback
    chunks: list[np.ndarray] = []
    sentences: list[Sentence] = []
    scene_times: list[dict] = []
    t = 0.0
    lead = np.zeros(int(0.15 * SR), dtype=np.float32)
    chunks.append(lead)
    t += len(lead) / SR
    for si, scene in enumerate(scenes):
        s_start = t
        for sent in merge_short(split_sentences(scene["narration"])):
            explicit = sent.endswith("⏸")
            sent = sent.rstrip("⏸")
            spoken = apply_pronunciation(speakable(sent), table)
            if not re.search(r"\w", spoken):  # punctuation only ("!", "—", "।"): nothing to say; sending it to a TTS
                continue                       # service returns no audio and failed a whole Hindi Short (Dec 8)
            sv = scene.get("voice") or ""
            vn = sv.partition(":")[2] if sv.partition(":")[0] == used.partition(":")[0] and sv else vname
            sw = wpm * float(scene.get("speed", 1.0))
            try:
                audio, bounds = _synth(eng, spoken, vn, sw)
            except Exception as exc:
                plain = re.sub(r"\s+", " ", re.sub(r"[^\w\s.,!?'\u0900-\u0963\u0966-\u097F-]", " ", spoken)).strip()
                try:  # once more as plain words and basic punctuation before changing the narrator's voice
                    if not plain or plain == spoken:
                        raise
                    audio, bounds = _synth(eng, plain, vn, sw)
                    if bounds and len(bounds) != len(sent.split()):
                        bounds = None
                except Exception:
                    if used == fallback:
                        raise exc
                    L.warning(f"{used} failed on a sentence ({exc}) {spoken[:120]!r}; "
                              f"switching whole narration to {fallback}")
                    return narrate(scenes, out_dir, models_dir, fallback, wpm, fallback, pause_style)
            written = sent.split()
            if bounds and len(bounds) == len(written):
                # exact timings: trim only to just before the first word so offsets stay valid
                lead = max(0, int((bounds[0][0] - 0.03) * SR))
                audio = audio[lead:]
                tail = int((bounds[-1][1] - lead / SR + 0.12) * SR)
                audio = audio[:max(tail, 1)]
                start = t
                words = [Word(w, start + b0 - lead / SR, start + b1 - lead / SR) for w, (b0, b1) in zip(written, bounds)]
                chunks.append(audio)
                t += len(audio) / SR
                sentences.append(Sentence(sent, start, t, words))
            else:
                audio = _trim(audio)
                start = t
                chunks.append(audio)
                t += len(audio) / SR
                sentences.append(Sentence(sent, start, t, _word_times(sent, start, t)))
            gap = PAUSES["sentence"] * scale
            if sent.rstrip().endswith("?"):
                gap += 0.08
            if explicit:
                gap = max(gap, PAUSES["explicit"] * scale)
            chunks.append(np.zeros(int(gap * SR), dtype=np.float32))
            t += gap
        extra = (PAUSES["scene"] - PAUSES["sentence"]) * scale
        if si < len(scenes) - 1 and extra > 0:
            chunks.append(np.zeros(int(extra * SR), dtype=np.float32))
            t += extra
        scene_times.append({"scene": scene.get("scene", si + 1), "start": round(s_start, 3), "end": round(t, 3)})
    tail = np.zeros(int(0.5 * SR), dtype=np.float32)
    chunks.append(tail)
    t += len(tail) / SR
    full = np.concatenate(chunks)
    peak = float(np.max(np.abs(full))) or 1.0
    full = full / peak * 0.89
    path = out_dir / "narration_raw.wav"
    write_wav(path, full)
    n_words = sum(len(s.words) for s in sentences)
    speech_time = sum(s.end - s.start for s in sentences) or 1
    nar = Narration(path, t, sentences, used, n_words / speech_time * 60)
    (out_dir / "narration.json").write_text(json.dumps(nar.to_json(), indent=1), encoding="utf-8")
    return nar, scene_times
