"""Licence-free background music and sound effects, synthesised with numpy.

Everything here is generated from scratch at render time, so there is no Content ID or licence
risk. Moods map to chord progressions and textures; SFX are short procedural hits and whooshes.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from .audio_utils import write_wav

SR = 44100
NOTE = {"C": 0, "C#": 1, "D": 2, "D#": 3, "E": 4, "F": 5, "F#": 6, "G": 7, "G#": 8, "A": 9, "A#": 10, "B": 11}

MOODS = {
    # (chords as (root, quality), seconds per chord, pluck pattern density, brightness)
    "ambient_tension": ([("A", "m"), ("F", ""), ("C", ""), ("G", "")], 4.0, 0.0, 0.35),
    "warm_playful": ([("C", ""), ("G", ""), ("A", "m"), ("F", "")], 2.0, 0.5, 0.6),
    "calm_focus": ([("D", "m"), ("A#", ""), ("F", ""), ("C", "")], 5.0, 0.25, 0.3),
}


def _freq(name: str, octave: int) -> float:
    return 440.0 * 2 ** ((NOTE[name] - 9) / 12 + (octave - 4))


def _chord(root: str, quality: str, octave: int = 3) -> list[float]:
    base = _freq(root, octave)
    third = 3 if quality == "m" else 4
    return [base, base * 2 ** (third / 12), base * 2 ** (7 / 12), base * 2]


def _lowpass(x: np.ndarray, alpha: float) -> np.ndarray:
    """One-pole low-pass via exponential smoothing in the frequency domain (fast for long signals)."""
    spec = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(len(x), 1 / SR)
    cutoff = 300 + 3500 * alpha
    spec *= 1 / np.sqrt(1 + (freqs / cutoff) ** 4)
    return np.fft.irfft(spec, n=len(x)).astype(np.float32)


def bgm(duration: float, mood: str, seed: int = 7) -> np.ndarray:
    """Stereo pad (+ optional soft plucks) that loops its chord cycle; returns float32 (n, 2)."""
    chords, seconds, pluck, bright = MOODS.get(mood, MOODS["ambient_tension"])
    rng = np.random.default_rng(seed)
    n = int((duration + 1.0) * SR)
    t = np.arange(n) / SR
    left = np.zeros(n, np.float32)
    right = np.zeros(n, np.float32)
    seg = int(seconds * SR)
    fade = int(0.8 * SR)
    for i, start in enumerate(range(0, n, seg)):
        root, q = chords[i % len(chords)]
        end = min(n, start + seg + fade)
        tt = t[start:end] - t[start]
        env = np.minimum(1.0, tt / 0.8) * np.minimum(1.0, (end - start - np.arange(end - start)) / fade)
        for k, f in enumerate(_chord(root, q)):
            for det, side in ((0.997, left), (1.003, right)):
                ph = rng.uniform(0, 2 * np.pi)
                wave = np.sin(2 * np.pi * f * det * tt + ph) + 0.25 * np.sin(4 * np.pi * f * det * tt + ph)
                side[start:end] += (0.06 / (1 + 0.4 * k)) * env * wave
        if pluck:
            step = 0.5 if pluck >= 0.5 else 1.0
            notes = _chord(root, q, 4)
            for j, p0 in enumerate(np.arange(0, seconds, step)):
                if rng.random() > pluck + 0.3:
                    continue
                s0 = start + int(p0 * SR)
                ln = min(n - s0, int(1.2 * SR))
                if ln <= 0:
                    continue
                tp = np.arange(ln) / SR
                f = notes[(j * 2 + i) % len(notes)]
                tone = np.sin(2 * np.pi * f * tp) * np.exp(-tp * 5.0) * 0.08
                pan = 0.5 + 0.3 * np.sin(j)
                left[s0:s0 + ln] += tone * (1 - pan)
                right[s0:s0 + ln] += tone * pan
    breath = 0.85 + 0.15 * np.sin(2 * np.pi * t / 8.0)
    left = _lowpass(left * breath, bright)
    right = _lowpass(right * breath, bright)
    out = np.stack([left, right], axis=1)
    out /= max(1e-6, float(np.max(np.abs(out)))) / 0.5
    return out.astype(np.float32)


def sfx(kind: str, seed: int = 3) -> np.ndarray:
    rng = np.random.default_rng(seed)
    if kind == "whoosh":
        n = int(0.55 * SR)
        t = np.arange(n) / SR
        noise = rng.standard_normal(n).astype(np.float32)
        env = np.sin(np.pi * t / t[-1]) ** 2
        sweep = _lowpass(noise, 0.2) * 0.6 + _lowpass(noise, 0.8) * 0.4 * (t / t[-1])
        out = sweep * env * 0.5
    elif kind == "hit":
        n = int(0.6 * SR)
        t = np.arange(n) / SR
        thump = np.sin(2 * np.pi * (90 * np.exp(-t * 8) + 45) * t) * np.exp(-t * 7)
        click = rng.standard_normal(n) * np.exp(-t * 60) * 0.3
        out = (thump * 0.9 + click).astype(np.float32)
    elif kind == "rise":
        n = int(1.1 * SR)
        t = np.arange(n) / SR
        f = 200 + 900 * (t / t[-1]) ** 2
        tone = np.sin(2 * np.pi * np.cumsum(f) / SR) * 0.25
        noise = _lowpass(rng.standard_normal(n).astype(np.float32), 0.5) * 0.25
        out = (tone + noise) * (t / t[-1]) ** 1.5
    elif kind == "pop":
        n = int(0.18 * SR)
        t = np.arange(n) / SR
        out = np.sin(2 * np.pi * (900 - 2500 * t) * t) * np.exp(-t * 30) * 0.6
    else:
        return np.zeros((1, 2), np.float32)
    out = np.asarray(out, np.float32)
    out /= max(1e-6, float(np.max(np.abs(out)))) / 0.8
    return np.stack([out, out], axis=1)


def write_bgm(path: Path, duration: float, mood: str) -> Path:
    return write_wav(path, bgm(duration, mood), SR)


def write_sfx_track(path: Path, duration: float, cues: list[tuple[float, str]]) -> Path:
    """One stereo track with every SFX placed at its cue time (simpler than one ffmpeg input per hit)."""
    n = int((duration + 0.5) * SR)
    track = np.zeros((n, 2), np.float32)
    for i, (at, kind) in enumerate(cues):
        clip = sfx(kind, seed=i + 3)
        s = max(0, int((at - (0.25 if kind == "whoosh" else 0.0)) * SR))
        e = min(n, s + len(clip))
        if e > s:
            track[s:e] += clip[: e - s] * 0.45
    return write_wav(path, track, SR)
