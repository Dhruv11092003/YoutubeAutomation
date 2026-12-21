"""One-time installs inside the Kaggle session (never run by --dry-run or on GitHub Actions).

System packages: espeak-ng (Kokoro's phonemiser fallback), libpango1.0-dev (to build manimpango),
fonts. Blender is NOT installed here: blender_renderer downloads the official tarball into /tmp.
"""
from __future__ import annotations

import shutil
import subprocess
import sys

PIP = ["kokoro>=0.9.4", "misaki[en]", "faster-whisper", "pyloudnorm", "soundfile", "manim", "PyYAML", "requests"]
APT = ["espeak-ng", "libpango1.0-dev", "libcairo2-dev", "pkg-config", "ffmpeg", "fonts-dejavu-core"]


def run(cmd: list[str], timeout: int = 1800) -> None:
    print("[setup] " + " ".join(cmd[:6]) + (" ..." if len(cmd) > 6 else ""), flush=True)
    subprocess.run(cmd, check=True, timeout=timeout)


def setup(need_blender: bool, need_manim: bool, need_kokoro: bool) -> None:
    apt = [p for p in APT if (need_manim or "pango" not in p and "cairo" not in p)]
    if shutil.which("apt-get"):
        try:
            run(["apt-get", "update", "-qq"], 600)
            run(["apt-get", "install", "-y", "-qq", *apt], 1200)
        except subprocess.SubprocessError as exc:
            print(f"[setup] apt-get failed ({exc}); continuing with what is installed")
    pkgs = [p for p in PIP if (need_manim or p != "manim") and (need_kokoro or not p.startswith(("kokoro", "misaki")))]
    run([sys.executable, "-m", "pip", "install", "-q", *pkgs], 2400)
