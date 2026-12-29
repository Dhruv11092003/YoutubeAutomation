"""Narration: Kokoro-82M (English, Apache-2.0), Indic Parler-TTS (Hindi, Apache-2.0), optional IndicF5 (MIT).

Non-commercial models (XTTS-v2, Meta MMS-TTS) are deliberately not supported.

Output for every item:
  narration.wav            mono 24 kHz, normalised to -14 LUFS
  timing.json              {"duration", "segments": [{index,start,end,text}], "words": [{word,start,end,segment}]}

Dead air (retention_guard): every Short part has its leading/trailing silence trimmed and any
pause inside it longer than 0.25 s squeezed; gaps between beats stay at or under that cap.

Each beat/segment is synthesised separately and joined with controlled gaps, so we know exactly
where every beat starts (camera cuts, SFX hits, Manim segment lengths). Word timings come from
faster-whisper and are mapped back onto the script's own words, which keeps captions spelled
exactly as written (important for Hindi).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

from . import audio_utils, gpu, retention_guard, secret_store

SR = 24000
FORBIDDEN_ENGINES = ("xtts", "mms")
REVEAL_BEATS = {"breaks", "intuition", "solution", "takeaway", "twist", "payoff", "how", "numbers"}
INDIC_VENV = Path(os.environ.get("FACTORY_INDIC_VENV", "/tmp/venv_indic"))


UNITS = {"GHz": "gigahertz", "MHz": "megahertz", "kHz": "kilohertz", "Hz": "hertz", "km/h": "kilometres per hour",
         "mph": "miles per hour", "km": "kilometres", "cm": "centimetres", "mm": "millimetres", "m": "metres",
         "kg": "kilograms", "g": "grams", "kW": "kilowatts", "MW": "megawatts", "GW": "gigawatts", "W": "watts",
         "kV": "kilovolts", "V": "volts", "mAh": "milliamp hours", "kWh": "kilowatt hours", "Wh": "watt hours",
         "L": "litres", "ml": "millilitres", "atm": "atmospheres", "°C": "degrees Celsius", "°F": "degrees Fahrenheit",
         "%": "percent"}
_UNIT_RE = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)(?:\s*(?:-|–|to)\s*(\d[\d,]*(?:\.\d+)?))?\s?("
                      + "|".join(re.escape(u) for u in sorted(UNITS, key=len, reverse=True)) + r")(?![\w])")
_RANGE_RE = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)\s*[-–]\s*(\d[\d,]*(?:\.\d+)?)(?![\w.])")


def speakable(text: str, language: str = "en") -> str:
    """What the English voice is given: units and ranges as words ("700-1200 W" -> "700 to 1200 watts"), so the
    G2P never spells "GHz" or "W" letter by letter. Captions and word timing keep the script's own text."""
    if language != "en":
        return text

    def unit(m: re.Match) -> str:
        rng = f"{m.group(1)} to {m.group(2)}" if m.group(2) else m.group(1)
        return f"{rng} {UNITS[m.group(3)]}"
    text = _UNIT_RE.sub(unit, text)
    text = _RANGE_RE.sub(r"\1 to \2", text)
    return re.sub(r"(?<![\w.])[-−](\d)", r"minus \1", text)


def segment_texts(script: dict[str, Any]) -> list[dict[str, str]]:
    if "beats" in script:
        return [{"text": b["text"], "role": b["role"]} for b in script["beats"]]
    return [{"text": s["narration"], "role": s["beat"]} for s in script["segments"]]


def gap_before(role: str, index: int, channel: dict[str, Any], kind: str = "short",
               retention: dict[str, Any] | None = None) -> float:
    r = retention_guard.settings({"retention": retention or {}})
    if channel["renderer"] in ("manim", "object3d"):
        if index == 0:
            return 0.15
        gap = float(channel["script"].get("pause_before_reveal", 0.6)) if role in REVEAL_BEATS else 0.35
        return min(gap, float(r["study_short_max_pause_seconds"])) if kind == "short" else gap
    if index == 0:
        return float(r["edge_silence_seconds"])
    gap = 0.18 if role in ("payoff", "twist", "loop", "cta") else 0.1
    return min(gap, float(r["max_pause_seconds"]))


# ------------------------------------------------------------------ engines

class KokoroEngine:
    def __init__(self, voice_cfg: dict[str, Any]):
        from kokoro import KPipeline  # pip install kokoro misaki[en]; needs espeak-ng
        self.pipe = KPipeline(lang_code=voice_cfg.get("lang_code", "a"), repo_id="hexgrad/Kokoro-82M")
        self.voice = voice_cfg.get("voice", "am_michael")
        self.speed = float(voice_cfg.get("speed", 1.0))

    def synth(self, texts: list[str]) -> list[np.ndarray]:
        out = []
        for text in texts:
            chunks = [np.asarray(audio, dtype=np.float32).reshape(-1)
                      for _, _, audio in self.pipe(text, voice=self.voice, speed=self.speed) if audio is not None]
            out.append(np.concatenate(chunks) if chunks else np.zeros(int(SR * 0.3), np.float32))
        return out


class SubprocessIndicEngine:
    """Indic Parler-TTS / IndicF5 in their own venv: their transformers pins clash with Kokoro's stack."""

    def __init__(self, voice_cfg: dict[str, Any], work: Path):
        self.cfg, self.work = voice_cfg, Path(work)
        self.python = ensure_indic_venv()

    def synth(self, texts: list[str], engine: str | None = None) -> list[np.ndarray]:
        job = {"engine": engine or self.cfg["engine"], "texts": texts, "out_dir": str(self.work / "tts_parts"),
               "description": self.cfg.get("description", ""), "speaker": self.cfg.get("speaker", ""),
               "seed": int(self.cfg.get("seed", 1234)), "ref_audio": self.cfg.get("indicf5_ref_audio", ""),
               "ref_text": self.cfg.get("indicf5_ref_text", "")}
        job_path = self.work / f"tts_job_{job['engine']}.json"
        job_path.parent.mkdir(parents=True, exist_ok=True)
        job_path.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
        env = dict(os.environ)
        token = secret_store.get("HF_TOKEN")
        if token:
            env["HF_TOKEN"] = token
        worker = Path(__file__).with_name("hindi_tts_worker.py")
        proc = subprocess.run([str(self.python), str(worker), str(job_path)], env=env, timeout=3 * 3600,
                              capture_output=True, text=True)
        if proc.returncode:
            # the worker's own error, so the Drive log says why (not just "exit status 1")
            lines = [ln for ln in (proc.stderr or proc.stdout or "").strip().splitlines() if ln.strip()]
            last = lines[-1].strip() if lines else "no output"   # the exception itself, first: logs cut long lines
            where = " | ".join(ln.strip() for ln in lines[-8:-1] if ln.strip().startswith("File "))
            raise RuntimeError(f"Hindi voice worker exit {proc.returncode}: {last[:300]} (at: {where[-600:]})")
        result = json.loads((Path(job["out_dir"]) / f"result_{job['engine']}.json").read_text(encoding="utf-8"))
        parts = []
        for path in result["files"]:
            audio, sr = audio_utils.read_wav(Path(path))
            parts.append(audio_utils.resample(audio, sr, SR))
        return parts


def ensure_indic_venv() -> Path:
    py = INDIC_VENV / "bin" / "python"
    marker = INDIC_VENV / ".ready"
    if marker.exists():
        return py
    if os.environ.get("FACTORY_UV"):
        # own pinned 3.12 venv: parler-tts pins an older transformers than kokoro needs
        from .pyenv import make_venv
        return make_venv(INDIC_VENV, ["git+https://github.com/huggingface/parler-tts.git", "soundfile",
                                      "sentencepiece", "numpy<2.4"])
    subprocess.run([sys.executable, "-m", "venv", "--system-site-packages", str(INDIC_VENV)], check=True)
    pip = [str(py), "-m", "pip", "install", "-q"]
    subprocess.run(pip + ["git+https://github.com/huggingface/parler-tts.git"], check=True, timeout=1800)
    subprocess.run(pip + ["soundfile", "sentencepiece"], check=True, timeout=600)
    marker.write_text("ok")
    return py


def make_engine(channel: dict[str, Any], work: Path):
    engine = channel["voice"]["engine"].lower()
    if any(f in engine for f in FORBIDDEN_ENGINES):
        raise ValueError(f"TTS engine {engine!r} has a non-commercial licence and is not allowed")
    if engine == "kokoro":
        return KokoroEngine(channel["voice"])
    if engine in ("indic_parler", "indicf5"):
        return SubprocessIndicEngine(channel["voice"], work)
    raise ValueError(f"unknown TTS engine {engine!r}")


# ------------------------------------------------------------------ assembly

def assemble(parts: list[np.ndarray], roles: list[str], texts: list[str], channel: dict[str, Any],
             target_lufs: float, peak_db: float, kind: str = "short",
             retention: dict[str, Any] | None = None) -> tuple[np.ndarray, list[dict[str, Any]]]:
    r = retention_guard.settings({"retention": retention or {}})
    shorts_rules = kind == "short"
    max_pause = float(r["max_pause_seconds"] if channel["renderer"] not in ("manim", "object3d") else r["study_short_max_pause_seconds"])
    audio_chunks, segments, t = [], [], 0.0
    for i, (part, role, text) in enumerate(zip(parts, roles, texts)):
        gap = gap_before(role, i, channel, kind, retention)
        audio_chunks.append(np.zeros(int(gap * SR), np.float32))
        t += gap
        if shorts_rules:   # no dead air inside a line either
            part, _ = retention_guard.compress_dead_air(part, SR, max_pause=max_pause, edge=0.02)
        else:
            part = audio_utils.trim_silence(part, SR)
        dur = len(part) / SR
        segments.append({"index": i, "role": role, "text": text, "start": round(t, 3), "end": round(t + dur, 3)})
        audio_chunks.append(part)
        t += dur
    tail = 0.6 if channel["renderer"] in ("manim", "object3d") else 0.35
    if shorts_rules:
        tail = min(tail, 0.12 if channel["renderer"] not in ("manim", "object3d") else 0.3)
    audio_chunks.append(np.zeros(int(tail * SR), np.float32))
    audio = np.concatenate(audio_chunks)
    if shorts_rules:
        # Each line was squeezed against its own loudness; the render check measures pauses against
        # the whole narration, where a quiet line's soft tail counts as silence. Squeeze once more
        # on the whole thing (same measure as the check) and move the line timings with it.
        audio, cuts = retention_guard.compress_dead_air(audio, SR, max_pause=max_pause, edge=0.02)
        if cuts:
            segments = [{**sg, "start": round(retention_guard.remap_time(sg["start"], cuts), 3),
                         "end": round(retention_guard.remap_time(sg["end"], cuts), 3)} for sg in segments]
        audio = np.concatenate([audio, np.zeros(int(tail * SR), np.float32)])   # keep the short tail
    return audio_utils.normalise_lufs(audio, SR, target_lufs, peak_db), segments


def placeholder_parts(texts: list[str], wps: float, seed: int = 0) -> list[np.ndarray]:
    """Dry-run stand-in for speech: amplitude-modulated tones with the expected spoken length."""
    rng = np.random.default_rng(seed)
    parts = []
    for text in texts:
        n_words = max(1, len(text.split()))
        dur = n_words / wps
        t = np.arange(int(dur * SR)) / SR
        syll = 0.5 + 0.5 * np.sin(2 * np.pi * 3.2 * t + rng.uniform(0, 6.28)) ** 2
        tone = 0.2 * np.sin(2 * np.pi * (140 + 30 * np.sin(2 * np.pi * 0.7 * t)) * t)
        parts.append((tone * syll).astype(np.float32))
    return parts


# ------------------------------------------------------------------ word timing

def _load_whisper():
    from faster_whisper import WhisperModel
    try:
        return WhisperModel("small", device="cuda", compute_type="float16")   # fp16: T4 has no bf16
    except Exception:
        return WhisperModel("small", device="cpu", compute_type="int8")


def _whisper():
    return gpu.SLOT.get("whisper", _load_whisper, heavy=False)


def audio_16k(wav: Path):
    """The WAV as 16 kHz mono float32 for faster-whisper. Decoding it ourselves avoids PyAV, whose newer releases
    reject the options faster-whisper passes (on GitHub runners every file then fell back to proportional timing)."""
    import numpy as np
    import soundfile as sf
    audio, sr = sf.read(str(wav), dtype="float32", always_2d=True)
    audio = audio.mean(axis=1)
    if sr != 16000 and len(audio):
        n = int(round(len(audio) * 16000 / sr))
        audio = np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio).astype("float32")
    return audio


def transcribe_words(wav: Path, language: str) -> list[dict[str, Any]]:
    try:
        segs, _ = _whisper().transcribe(audio_16k(wav), language=language, word_timestamps=True, vad_filter=False,
                                        beam_size=1)
        return [{"word": w.word.strip(), "start": float(w.start), "end": float(w.end)}
                for s in segs for w in (s.words or []) if w.word.strip()]
    except Exception as exc:
        print(f"[tts] faster-whisper unavailable ({type(exc).__name__}); proportional word timing")
        return []


def split_words(text: str) -> list[str]:
    return [w for w in re.split(r"\s+", text.strip()) if w]


def map_words(text: str, start: float, end: float, spoken: list[dict[str, Any]], seg_index: int) -> list[dict[str, Any]]:
    """Place the script's words on the timeline using recognised speech inside [start, end]."""
    words = split_words(text)
    if not words:
        return []
    inside = [w for w in spoken if w["end"] > start - 0.05 and w["start"] < end + 0.05]
    lengths = np.array([len(w) + 1 for w in words], dtype=float)
    g = np.concatenate([[0.0], np.cumsum(lengths)]) / lengths.sum()  # script char fractions (word edges)
    if len(inside) >= 2:
        sl = np.array([len(w["word"]) + 1 for w in inside], dtype=float)
        f = np.concatenate([[0.0], np.cumsum(sl)]) / sl.sum()
        t = np.array([w["start"] for w in inside] + [inside[-1]["end"]])
        t = np.maximum.accumulate(np.clip(t, start, end))
        edges = np.interp(g, f, t)
    else:
        lo, hi = start + 0.03, max(start + 0.1, end - 0.03)
        edges = lo + g * (hi - lo)
    return [{"word": w, "start": round(float(edges[i]), 3), "end": round(float(max(edges[i + 1], edges[i] + 0.06)), 3),
             "segment": seg_index} for i, w in enumerate(words)]


# ------------------------------------------------------------------ entry point

def synthesize(script: dict[str, Any], channel: dict[str, Any], factory: dict[str, Any], out_dir: Path, *,
               dry_run: bool = False, engine=None) -> dict[str, Any]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    segs = segment_texts(script)
    texts, roles = [s["text"] for s in segs], [s["role"] for s in segs]
    t0 = time.time()
    if dry_run:
        parts = placeholder_parts(texts, float(channel["script"]["words_per_second"]))
    else:
        engine = engine or make_engine(channel, out_dir)
        parts = engine.synth([speakable(t, channel.get("language", "en")) for t in texts])
    audio, segments = assemble(parts, roles, texts, channel, factory["audio"]["target_lufs"],
                               factory["audio"]["true_peak_db"], kind=script.get("kind", "short"),
                               retention=factory.get("retention"))
    wav = audio_utils.write_wav(out_dir / "narration.wav", audio, SR)
    spoken = [] if dry_run else transcribe_words(wav, channel["language"])
    words = []
    for seg in segments:
        words += map_words(seg["text"], seg["start"], seg["end"], spoken, seg["index"])
    timing = {"duration": round(len(audio) / SR, 3), "sample_rate": SR, "segments": segments, "words": words,
              "engine": "placeholder" if dry_run else channel["voice"]["engine"], "seconds": round(time.time() - t0, 1)}
    (out_dir / "timing.json").write_text(json.dumps(timing, ensure_ascii=False, indent=1), encoding="utf-8")
    if not dry_run and channel["voice"].get("benchmark_indicf5") and isinstance(engine, SubprocessIndicEngine):
        benchmark_indicf5(engine, texts, segments, out_dir, wav)
    return timing


def speed_up(out_dir: Path, timing: dict[str, Any], factor: float) -> dict[str, Any]:
    """Fit a Short that is slightly long or short: pitch-preserving tempo change (atempo), at most 8%
    faster (factor > 1) or 8% slower (factor < 1)."""
    factor = max(0.92, min(1.08, float(factor)))
    wav = Path(out_dir) / "narration.wav"
    tmp = wav.with_name("narration_fast.wav")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(wav), "-filter:a", f"atempo={factor:.4f}",
                    "-ar", str(SR), "-ac", "1", str(tmp)], check=True)
    tmp.replace(wav)

    def scale(x: float) -> float:
        return round(x / factor, 3)
    timing = {**timing, "duration": round(audio_utils.duration(wav), 3), "tempo": round(factor, 4),
              "segments": [{**s, "start": scale(s["start"]), "end": scale(s["end"])} for s in timing["segments"]],
              "words": [{**w, "start": scale(w["start"]), "end": scale(w["end"])} for w in timing["words"]]}
    (Path(out_dir) / "timing.json").write_text(json.dumps(timing, ensure_ascii=False, indent=1), encoding="utf-8")
    return timing


def benchmark_indicf5(engine: SubprocessIndicEngine, texts: list[str], segments: list[dict[str, Any]],
                      out_dir: Path, parler_wav: Path) -> None:
    """Optional A/B: synthesise the same lines with IndicF5 and log speed + length (not used in the video)."""
    try:
        if not engine.cfg.get("indicf5_ref_audio"):  # use Parler's first line as the voice reference
            ref = out_dir / "indicf5_ref.wav"
            audio, sr = audio_utils.read_wav(parler_wav)
            s = segments[0]
            audio_utils.write_wav(ref, audio[int(s["start"] * sr):int(s["end"] * sr)], sr)
            engine.cfg = {**engine.cfg, "indicf5_ref_audio": str(ref), "indicf5_ref_text": texts[0]}
        t0 = time.time()
        parts = engine.synth(texts, engine="indicf5")
        secs = sum(len(p) for p in parts) / SR
        report = {"indicf5_seconds_audio": round(secs, 2), "indicf5_wall_seconds": round(time.time() - t0, 1)}
        (out_dir / "indicf5_benchmark.json").write_text(json.dumps(report), encoding="utf-8")
        print(f"[tts] IndicF5 benchmark: {report}")
    except Exception as exc:
        print(f"[tts] IndicF5 benchmark skipped: {type(exc).__name__}: {str(exc)[:200]}")
