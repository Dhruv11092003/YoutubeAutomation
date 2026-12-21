"""Small numpy/wave/ffmpeg audio helpers shared by TTS, captions and the compositor."""
from __future__ import annotations

import json
import shutil
import subprocess
import wave
from pathlib import Path

import numpy as np


def write_wav(path: Path, audio: np.ndarray, sr: int) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.clip(np.asarray(audio, dtype=np.float32), -1.0, 1.0)
    if pcm.ndim == 1:
        pcm = pcm[:, None]
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(pcm.shape[1])
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes((pcm * 32767).astype("<i2").tobytes())
    return path


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as wf:
        sr, n, ch, width = wf.getframerate(), wf.getnframes(), wf.getnchannels(), wf.getsampwidth()
        raw = wf.readframes(n)
    if width != 2:
        raise ValueError(f"{path}: only 16-bit WAV is supported")
    data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if ch > 1:
        data = data.reshape(-1, ch).mean(axis=1)
    return data, sr


def duration(path: Path) -> float:
    path = Path(path)
    if path.suffix.lower() == ".wav":
        with wave.open(str(path), "rb") as wf:
            return wf.getnframes() / float(wf.getframerate())
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return float(json.loads(out)["format"]["duration"])


def resample(audio: np.ndarray, sr_in: int, sr_out: int) -> np.ndarray:
    if sr_in == sr_out:
        return audio
    n_out = int(round(len(audio) * sr_out / sr_in))
    x_old = np.linspace(0.0, 1.0, num=len(audio), endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=n_out, endpoint=False)
    return np.interp(x_new, x_old, audio).astype(np.float32)


def trim_silence(audio: np.ndarray, sr: int, threshold: float = 0.01, pad: float = 0.04) -> np.ndarray:
    """Trim leading/trailing silence so beat gaps are controlled by us, not the TTS model."""
    if audio.size == 0:
        return audio
    frame = max(1, int(sr * 0.01))
    env = np.sqrt(np.convolve(audio ** 2, np.ones(frame) / frame, mode="same"))
    idx = np.where(env > threshold)[0]
    if idx.size == 0:
        return audio
    a = max(0, idx[0] - int(pad * sr))
    b = min(len(audio), idx[-1] + int(pad * sr))
    return audio[a:b]


def normalise_lufs(audio: np.ndarray, sr: int, target: float = -14.0, peak_db: float = -1.5) -> np.ndarray:
    """Integrated-loudness normalisation (pyloudnorm when installed, RMS estimate otherwise)."""
    if audio.size == 0:
        return audio
    try:
        import pyloudnorm as pyln  # type: ignore
        loud = pyln.Meter(sr).integrated_loudness(audio.astype(np.float64))
        if np.isfinite(loud):
            audio = audio * (10 ** ((target - loud) / 20.0))
    except Exception:
        rms = float(np.sqrt(np.mean(audio ** 2))) or 1e-6
        audio = audio * (10 ** ((target + 3.0) / 20.0) / rms)  # speech: LUFS ~ RMS dBFS - 3
    peak = float(np.max(np.abs(audio))) or 1.0
    limit = 10 ** (peak_db / 20.0)
    if peak > limit:
        audio = audio * (limit / peak)
    return audio.astype(np.float32)


def have_ffmpeg() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
