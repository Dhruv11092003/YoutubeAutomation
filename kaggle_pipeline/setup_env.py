"""One-time installs inside the Kaggle session (never run by --dry-run or on GitHub Actions).

System packages: espeak-ng (Kokoro's phonemiser fallback), libpango1.0-dev (to build manimpango),
fonts. Blender is NOT installed here: blender_renderer downloads the official tarball into /tmp.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time

PIP = ["kokoro>=0.9.4", "misaki[en]", "transformers<5", "faster-whisper", "pyloudnorm", "soundfile", "manim", "PyYAML", "requests",
       "pillow"]   # always: the Hindi stick figures, picture checks and thumbnails draw with it
PARALLAX_PIP = ["opencv-python-headless", "pillow"]          # Depth Anything V2 Small runs via transformers
AI_VIDEO_PIP = ["diffusers>=0.34", "accelerate", "sentencepiece", "imageio", "imageio-ffmpeg", "ftfy"]
APT = ["espeak-ng", "libfribidi0", "libpango1.0-dev", "libcairo2-dev", "pkg-config", "ffmpeg", "fonts-dejavu-core"]


LOG = print   # replaced by the runner's logger, so install steps reach run.log (and Drive)


def run(cmd: list[str], timeout: int = 1800) -> None:
    """Run one install step non-interactively; on failure the error carries the end of its output."""
    label = " ".join(cmd[:6]) + (" ..." if len(cmd) > 6 else "")
    LOG(f"[setup] {label}")
    t0 = time.time()
    env = {**os.environ, "DEBIAN_FRONTEND": "noninteractive", "PIP_NO_INPUT": "1"}
    try:
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout or ""
        out = out.decode(errors="replace") if isinstance(out, bytes) else out
        raise RuntimeError(f"[setup] timed out after {timeout}s: {label}\n{out[-1500:]}") from None
    LOG(f"[setup]   done in {time.time() - t0:.0f}s (exit {proc.returncode})")
    if proc.returncode != 0:
        raise RuntimeError(f"[setup] exit {proc.returncode}: {label}\n{(proc.stdout + proc.stderr)[-2000:]}")


def setup(need_blender: bool, need_manim: bool, need_kokoro: bool, need_parallax: bool = False,
          need_ai_video: bool = False) -> None:
    apt = [p for p in APT if (need_manim or "pango" not in p and "cairo" not in p)]
    if shutil.which("apt-get"):
        try:
            run(["apt-get", "update", "-qq"], 600)
            run(["apt-get", "install", "-y", "-qq", *apt], 1200)
        except (subprocess.SubprocessError, RuntimeError) as exc:
            LOG(f"[setup] apt-get failed ({str(exc)[-600:]}); continuing with what is installed")
    pkgs = [p for p in PIP if (need_manim or p != "manim") and (need_kokoro or not p.startswith(("kokoro", "misaki")))]
    pkgs += PARALLAX_PIP if need_parallax else []
    pkgs += AI_VIDEO_PIP if need_ai_video else []
    from .pyenv import pip_install
    run(pip_install(pkgs), 2400)
