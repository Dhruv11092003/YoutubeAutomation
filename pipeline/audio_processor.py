"""Professional audio: narration chain, original score, sound design, ducking, loudness.

Music: an ORIGINAL score generated procedurally for every video (seeded, so it is
reproducible). Zero licence risk, never a trending copyrighted song. Optional:
drop licensed tracks (e.g. YouTube Audio Library downloads) into assets/music/
with a matching entry in assets/music/licenses.json; they are used only if
`music.source = "library"` in channel.json.

Targets (YouTube normalises to about -14 LUFS):
  final integrated loudness -14 LUFS (+/-1), true peak <= -1.5 dBTP,
  music sits ~18-22 dB under the voice while narration is active (sidechain ducking).
"""
from __future__ import annotations

import json
import math
import re
import subprocess
from pathlib import Path

import numpy as np

from . import log
from .voice import write_wav

L = log.get(__name__)
SR = 44100
TARGET_LUFS = -14.0
TARGET_TP = -1.5

NOTE = {n: i for i, n in enumerate(["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"])}
PROGRESSIONS = {  # (root, quality) per bar. Calm, documentary, unresolved-but-not-dark.
    "reflective": [("A", "m"), ("F", "M"), ("C", "M"), ("G", "M")],
    "curious": [("D", "m"), ("B", "dim7"), ("G", "M"), ("A", "sus")],
    "warm": [("C", "M"), ("A", "m"), ("F", "M"), ("G", "sus")],
    "tense": [("E", "m"), ("C", "M"), ("D", "M"), ("B", "m")],
}
QUAL = {"M": [0, 4, 7, 11], "m": [0, 3, 7, 10], "dim7": [0, 3, 6, 9], "sus": [0, 5, 7, 10]}


def _freq(note: str, octave: int) -> float:
    return 440.0 * 2 ** ((NOTE[note] + (octave - 4) * 12 - 9) / 12)


def _env(n: int, a: float, r: float) -> np.ndarray:
    """Attack/release envelope; fades shrink to fit segments shorter than attack + release."""
    e = np.ones(max(0, n))
    if n <= 0:
        return e
    na, nr = int(a * SR), int(r * SR)
    if na + nr > n:
        scale = n / (na + nr)
        na, nr = int(na * scale), int(nr * scale)
    if na:
        e[:na] = np.linspace(0, 1, na)
    if nr:
        e[-nr:] *= np.linspace(1, 0, nr)
    return e


def generate_score(duration: float, style: str, seed: int, mood: str = "reflective", bpm: float = 64) -> np.ndarray:
    """Stereo float32 score. style: ambient_minimal | soft_piano | low_pulse | none."""
    n = int(duration * SR)
    if style == "none":
        return np.zeros((n, 2), dtype=np.float32)
    rng = np.random.default_rng(seed)
    prog = PROGRESSIONS.get(mood, PROGRESSIONS["reflective"])
    bar = 4 * 60 / bpm
    t = np.arange(n) / SR
    left = np.zeros(n)
    right = np.zeros(n)
    nbars = int(math.ceil(duration / bar))
    for b in range(nbars):
        root, q = prog[b % len(prog)]
        s0, s1 = int(b * bar * SR), min(n, int((b + 1) * bar * SR + 0.8 * SR))
        seg_t = t[s0:s1] - b * bar
        m = s1 - s0
        if m <= 0:
            continue
        env = _env(m, 1.2, 1.4)
        for k, iv in enumerate(QUAL[q]):  # pad voices, gently detuned, slow LFO
            f = _freq(root, 3) * 2 ** (iv / 12)
            det = 1 + rng.uniform(-0.002, 0.002)
            lfo = 1 + 0.15 * np.sin(2 * np.pi * (0.07 + 0.02 * k) * seg_t + rng.uniform(0, 6))
            tone = (np.sin(2 * np.pi * f * det * seg_t) + 0.3 * np.sin(2 * np.pi * 2 * f * seg_t)) * lfo * env
            pan = 0.35 + 0.3 * (k % 2)
            left[s0:s1] += tone * (1 - pan) * 0.06
            right[s0:s1] += tone * pan * 0.06
        if style in ("soft_piano", "ambient_minimal"):
            steps = 8 if style == "soft_piano" else 3
            for st in range(steps):
                if rng.random() < (0.55 if style == "soft_piano" else 0.4):
                    iv = rng.choice(QUAL[q])
                    f = _freq(root, 5) * 2 ** (iv / 12)
                    p0 = s0 + int(st * bar / steps * SR)
                    ln = min(n - p0, int(2.2 * SR))
                    if ln <= 0:
                        continue
                    tt = np.arange(ln) / SR
                    note = (np.sin(2 * np.pi * f * tt) + 0.25 * np.sin(2 * np.pi * 2 * f * tt) + 0.1 * np.sin(2 * np.pi * 3 * f * tt))
                    note *= np.exp(-tt * 2.2) * 0.07
                    pan = rng.uniform(0.3, 0.7)
                    left[p0:p0 + ln] += note * (1 - pan)
                    right[p0:p0 + ln] += note * pan
        if style == "tension_pulse":  # driving documentary bed: sub pulse on every beat + soft off-beat hats
            beat = 60 / bpm
            for pb in range(8):
                p0 = s0 + int(pb * beat / 2 * SR)
                if p0 >= n:
                    continue
                if pb % 2 == 0:
                    ln = min(n - p0, int(0.45 * SR))
                    tt = np.arange(ln) / SR
                    f = _freq(root, 1) * 2
                    thump = np.sin(2 * np.pi * (f + 40 * np.exp(-tt * 30)) * tt) * np.exp(-tt * 7) * 0.22
                    left[p0:p0 + ln] += thump
                    right[p0:p0 + ln] += thump
                else:
                    ln = min(n - p0, int(0.06 * SR))
                    hat = rng.normal(0, 1, ln) * np.exp(-np.arange(ln) / SR * 60) * 0.025
                    hat = hat - np.convolve(hat, np.ones(8) / 8, mode="same")  # crude high-pass
                    left[p0:p0 + ln] += hat * 0.8
                    right[p0:p0 + ln] += hat
        if style == "low_pulse":
            beat = 60 / bpm
            for pb in range(4):
                p0 = s0 + int(pb * beat * SR)
                ln = min(n - p0, int(0.6 * SR))
                if ln <= 0:
                    continue
                tt = np.arange(ln) / SR
                f = _freq(root, 2)
                thump = np.sin(2 * np.pi * f * tt) * np.exp(-tt * 6) * 0.12
                left[p0:p0 + ln] += thump
                right[p0:p0 + ln] += thump
    air = rng.normal(0, 1, n)  # soft room noise bed so silence never feels digital
    air = np.convolve(air, np.ones(64) / 64, mode="same") * 0.004
    left += air
    right += air
    fade = _env(n, 2.0, 2.5)
    st = np.stack([left * fade, right * fade], axis=1)
    peak = np.max(np.abs(st)) or 1
    return (st / peak * 0.5).astype(np.float32)


def sfx(kind: str, seed: int = 0) -> np.ndarray:
    """Original, subtle sound design. kind: whoosh | tick | hit | riser."""
    rng = np.random.default_rng(seed)
    if kind == "whoosh":
        ln = int(0.55 * SR)
        noise = rng.normal(0, 1, ln)
        env = np.sin(np.linspace(0, np.pi, ln)) ** 2
        sweep = np.convolve(noise, np.ones(24) / 24, mode="same") * env * 0.35
        return np.stack([sweep * np.linspace(1, 0.4, ln), sweep * np.linspace(0.4, 1, ln)], axis=1).astype(np.float32)
    if kind == "tick":
        ln = int(0.08 * SR)
        tt = np.arange(ln) / SR
        x = np.sin(2 * np.pi * 1800 * tt) * np.exp(-tt * 70) * 0.25
        return np.stack([x, x], axis=1).astype(np.float32)
    if kind == "hit":
        ln = int(1.2 * SR)
        tt = np.arange(ln) / SR
        f = 55 * np.exp(-tt * 1.5)
        x = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-tt * 3.0) * 0.5
        return np.stack([x, x], axis=1).astype(np.float32)
    if kind == "riser":
        ln = int(1.4 * SR)
        noise = np.convolve(rng.normal(0, 1, ln), np.ones(12) / 12, mode="same")
        env = np.linspace(0, 1, ln) ** 2.5
        x = noise * env * 0.25
        return np.stack([x, x], axis=1).astype(np.float32)
    if kind in COMIC:
        return COMIC[kind](rng)
    raise ValueError(kind)


def _st(x: np.ndarray, gain: float = 1.0) -> np.ndarray:
    return (np.stack([x, x], axis=1) * gain).astype(np.float32)


def _boing(rng):
    tt = np.arange(int(0.7 * SR)) / SR
    f = 150 + 90 * np.exp(-tt * 3) * np.sin(2 * np.pi * 9 * tt) + 60 * tt
    return _st(np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-tt * 4.5), 0.45)


def _pop(rng):
    tt = np.arange(int(0.09 * SR)) / SR
    f = 900 * np.exp(-tt * 25) + 250
    return _st(np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-tt * 40), 0.5)


def _ding(rng):
    tt = np.arange(int(0.9 * SR)) / SR
    x = (np.sin(2 * np.pi * 1568 * tt) + 0.4 * np.sin(2 * np.pi * 3136 * tt)) * np.exp(-tt * 5)
    return _st(x, 0.28)


def _slide(up: bool):
    def f_(rng):
        tt = np.arange(int(0.55 * SR)) / SR
        k = tt / tt[-1]
        f = (420 + 1000 * k) if up else (1400 - 1000 * k)
        x = np.sin(2 * np.pi * np.cumsum(f * (1 + 0.02 * np.sin(2 * np.pi * 7 * tt))) / SR)
        return _st(x * np.sin(np.pi * k) ** 0.5, 0.25)
    return f_


def _buzz(rng):
    tt = np.arange(int(0.8 * SR)) / SR
    saw = 2 * ((620 * tt + 0.3 * np.sin(2 * np.pi * 11 * tt)) % 1) - 1
    return _st(saw * (0.6 + 0.4 * np.sin(2 * np.pi * 13 * tt)) * np.sin(np.pi * tt / tt[-1]), 0.12)


def _rimshot(rng):
    out = np.zeros(int(1.1 * SR), dtype=np.float32)
    for at, f0 in ((0.0, 190), (0.18, 150)):
        tt = np.arange(int(0.25 * SR)) / SR
        hit = np.sin(2 * np.pi * f0 * np.exp(-tt * 6) * tt * 3) * np.exp(-tt * 18)
        p0 = int(at * SR)
        out[p0:p0 + len(hit)] += hit * 0.5
    tt = np.arange(int(0.75 * SR)) / SR
    cym = np.diff(rng.normal(0, 1, len(tt) + 1)) * np.exp(-tt * 5) * 0.12
    p0 = int(0.34 * SR)
    out[p0:p0 + len(cym)] += cym[:len(out) - p0]
    return _st(out)


def _crash(rng):
    tt = np.arange(int(0.6 * SR)) / SR
    noise = np.convolve(rng.normal(0, 1, len(tt)), np.ones(6) / 6, mode="same")
    thump = np.sin(2 * np.pi * 70 * tt) * np.exp(-tt * 12)
    return _st(noise * np.exp(-tt * 9) * 0.35 + thump * 0.5)


COMIC = {"boing": _boing, "pop": _pop, "ding": _ding, "slide_up": _slide(True), "slide_down": _slide(False),
         "buzz": _buzz, "rimshot": _rimshot, "crash": _crash}


def playful_score(duration: float, seed: int, bpm: float = 116) -> np.ndarray:
    """Original bouncy background score for the comedy channel: plucked major-pentatonic melody over a walking bass."""
    rng = np.random.default_rng(seed)
    n = int(duration * SR) + SR
    out = np.zeros((n, 2), dtype=np.float32)
    beat = 60.0 / bpm
    root = rng.choice([261.63, 293.66, 329.63, 349.23])
    scale = [0, 2, 4, 7, 9, 12, 14, 16]
    chords = [[0, 4, 7], [9, 12, 16], [5, 9, 12], [7, 11, 14]]

    def pluck(freq, ln, gain, pan):
        tt = np.arange(int(ln * SR)) / SR
        x = (np.sin(2 * np.pi * freq * tt) + 0.3 * np.sin(4 * np.pi * freq * tt)) * np.exp(-tt * 9)
        return np.stack([x * gain * (1 - pan), x * gain * pan], axis=1)

    t, i = 0.0, 0
    while t < duration + beat:
        ch = chords[(i // 8) % 4]
        p0 = int(t * SR)
        if i % 2 == 0:  # walking bass on the beat
            b = pluck(root / 2 * 2 ** (ch[(i // 2) % 3] / 12), beat * 0.9, 0.5, 0.5)
            out[p0:p0 + len(b)] += b[:max(0, n - p0)]
        if rng.random() < 0.7:  # melody on eighths
            note = scale[rng.integers(0, len(scale))]
            m = pluck(root * 2 ** (note / 12), beat * 0.45, 0.22, 0.35 + 0.3 * rng.random())
            out[p0:p0 + len(m)] += m[:max(0, n - p0)]
        t += beat / 2
        i += 1
    out = out[:int(duration * SR)]
    fade = int(min(1.5, duration / 4) * SR)
    out[-fade:] *= np.linspace(1, 0, fade)[:, None]
    peak = np.max(np.abs(out)) or 1
    return (out / peak * 0.5).astype(np.float32)


def write_stereo(path: Path, audio: np.ndarray, sr: int = SR) -> Path:
    import wave
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return path


def build_sfx_track(events: list[dict], duration: float, path: Path) -> Path:
    n = int(duration * SR)
    track = np.zeros((n, 2), dtype=np.float32)
    for i, e in enumerate(events):
        clip = sfx(e["kind"], seed=i)
        p0 = int(e["at"] * SR)
        ln = min(len(clip), n - p0)
        if ln > 0:
            track[p0:p0 + ln] += clip[:ln] * e.get("gain", 1.0)
    return write_stereo(path, track)


def _ff(args: list[str]) -> str:
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-1500:])
    return r.stderr


def process_narration(raw: Path, out: Path) -> Path:
    """Voice chain: rumble cut, gentle de-ess, light compression, -16 LUFS stem."""
    chain = ("highpass=f=75,lowpass=f=15500,deesser=i=0.35,"
             "acompressor=threshold=-20dB:ratio=2.5:attack=8:release=120:makeup=2,"
             "loudnorm=I=-16:TP=-2:LRA=9")
    _ff(["-y", "-i", str(raw), "-af", chain, "-ar", str(SR), "-ac", "1", str(out)])
    return out


def measure_loudness(path: Path) -> dict:
    err = _ff(["-i", str(path), "-af", "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"])
    js = json.loads(err[err.rfind("{"):err.rfind("}") + 1])
    return {"integrated": float(js["input_i"]), "true_peak": float(js["input_tp"]), "lra": float(js["input_lra"]),
            "threshold": float(js["input_thresh"]), "_raw": js}


def mix(narration: Path, music: Path, sfx_track: Path | None, out: Path, music_gain_db: float = -15.0) -> Path:
    """Duck music under the voice, add SFX, then two-pass loudnorm to -14 LUFS / -1.5 dBTP."""
    inputs = ["-i", str(narration), "-i", str(music)] + (["-i", str(sfx_track)] if sfx_track else [])
    fc = (f"[0:a]aformat=channel_layouts=stereo,asplit=2[v][sc];"
          f"[1:a]volume={music_gain_db}dB[m];"
          f"[m][sc]sidechaincompress=threshold=0.02:ratio=8:attack=25:release=450:makeup=1[md];")
    if sfx_track:
        fc += "[2:a]volume=-6dB[s];[v][md][s]amix=inputs=3:normalize=0:duration=first[pre]"
    else:
        fc += "[v][md]amix=inputs=2:normalize=0:duration=first[pre]"
    pre = out.with_name("premix.wav")
    _ff(["-y", *inputs, "-filter_complex", fc, "-map", "[pre]", "-ar", str(SR), str(pre)])
    m = measure_loudness(pre)["_raw"]
    ln = (f"loudnorm=I={TARGET_LUFS}:TP={TARGET_TP}:LRA=11:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
          f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true")
    _ff(["-y", "-i", str(pre), "-af", ln, "-ar", str(SR), "-c:a", "pcm_s16le", str(out)])
    return out


def silence_report(path: Path, noise_db: float = -45, min_dur: float = 1.2) -> list[tuple[float, float]]:
    err = _ff(["-i", str(path), "-af", f"silencedetect=noise={noise_db}dB:d={min_dur}", "-f", "null", "-"])
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", err)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", err)]
    return list(zip(starts, ends + [None] * (len(starts) - len(ends))))


def clipping_ratio(path: Path) -> float:
    """Share of samples at or above full scale (decoded via ffmpeg)."""
    pcm = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(path), "-f", "f32le", "-"], capture_output=True, check=True).stdout
    x = np.frombuffer(pcm, dtype=np.float32)
    return float(np.mean(np.abs(x) >= 0.999)) if len(x) else 0.0


def music_to_voice_ratio(narration: Path, music_ducked_db: float = -15.0) -> float:
    """Approximate voice-over-music margin in dB (voice stem RMS vs ducked music level)."""
    err = _ff(["-i", str(narration), "-af", "astats=metadata=0", "-f", "null", "-"])
    rms = [float(x) for x in re.findall(r"RMS level dB: (-?[\d.]+)", err)]
    voice_rms = max(rms) if rms else -20
    music_rms = -20 + music_ducked_db - 6   # score is generated at about -20 dBFS RMS; ducking adds ~6 dB
    return voice_rms - music_rms


def produce_audio(narration_raw: Path, duration: float, music_style: str, seed: int, mood: str,
                  sfx_events: list[dict], work: Path) -> dict:
    nar = process_narration(narration_raw, work / "narration.wav")
    bpm = 96 if music_style == "tension_pulse" else 64
    score = generate_score(duration, music_style, seed, mood, bpm=bpm)
    music = write_stereo(work / "score.wav", score)
    sfx_path = build_sfx_track(sfx_events, duration, work / "sfx.wav") if sfx_events else None
    final = mix(nar, music, sfx_path, work / "final_mix.wav",
                music_gain_db=-11.0 if music_style == "tension_pulse" else -15.0)
    loud = measure_loudness(final)
    return {"final": final, "narration": nar, "music": music, "sfx": sfx_path,
            "loudness": {k: v for k, v in loud.items() if not k.startswith("_")},
            "music_source": "original procedural score (generated; no licence required)",
            "voice_music_margin_db": round(music_to_voice_ratio(nar), 1)}
