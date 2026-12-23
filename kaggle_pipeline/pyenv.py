"""Pinned Python environments for the Kaggle session.

Kaggle's image moves to new Python versions (3.13 in December 2026) before the voice stack does
(kokoro and misaki declare Python < 3.13). So the batch never depends on the image's Python: the
kernel creates a Python 3.12 environment with uv, installs a CUDA 12.6 build of torch (Turing T4
supported, older drivers fine) and re-runs itself there. The Indic voice gets its own 3.12
environment because parler-tts pins an older transformers than kokoro needs; uv's cache makes the
second torch install a few seconds of hard links.

Standard library only: this runs before anything else is installed.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

PYTHON = "3.12"
TORCH = ["torch==2.7.1", "torchaudio==2.7.1"]
TORCH_INDEX = "https://download.pytorch.org/whl/cu126"
MAIN_VENV = Path(os.environ.get("FACTORY_VENV_DIR", "/tmp/factory_venv"))
BASE_PACKAGES = ["PyYAML", "requests", "numpy<2.4"]
SECRET_NAMES = ["GOOGLE_DRIVE_TOKEN", "GDRIVE_TOKEN_JSON", "GOOGLE_DRIVE_CLIENT_SECRET", "NVIDIA_API_KEY", "GEMINI_API_KEY",
                "GROQ_API_KEY", "OPENROUTER_API_KEY", "CEREBRAS_API_KEY", "HF_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN",
                "CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN", "POLLINATIONS_TOKEN"]


def _run(cmd: list[str], timeout: int) -> None:
    label = " ".join(str(c) for c in cmd[:7])
    print(f"[pyenv] {label}", flush=True)
    t0 = time.time()
    proc = subprocess.run([str(c) for c in cmd], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=timeout)
    print(f"[pyenv]   done in {time.time() - t0:.0f}s (exit {proc.returncode})", flush=True)
    if proc.returncode != 0:
        raise RuntimeError(f"[pyenv] exit {proc.returncode}: {label}\n{(proc.stdout + proc.stderr)[-2000:]}")


def uv() -> str:
    """Path to uv, installed with the running interpreter's pip when missing."""
    found = os.environ.get("FACTORY_UV") or shutil.which("uv")
    if found:
        return found
    _run([sys.executable, "-m", "pip", "install", "-q", "uv"], 600)
    found = shutil.which("uv") or str(Path(sys.executable).parent / "uv")
    if not Path(found).exists():
        out = subprocess.run([sys.executable, "-c", "import uv, sys; sys.stdout.write(uv.find_uv_bin())"],
                             capture_output=True, text=True)
        found = out.stdout.strip()
    return found


def make_venv(path: Path, packages: list[str], with_torch: bool = True) -> Path:
    """Create (or reuse) a Python 3.12 venv with torch and the given packages. Returns its python."""
    py = path / "bin" / "python"
    marker = path / ".ready"
    if marker.exists():
        return py
    u = uv()
    _run([u, "venv", "--python", PYTHON, "--seed", "--allow-existing", path], 900)
    if with_torch:
        _run([u, "pip", "install", "--python", py, "--index-url", TORCH_INDEX, *TORCH], 2400)
    if packages:
        _run([u, "pip", "install", "--python", py, *packages], 2400)
    marker.write_text("ok")
    return py


def pip_install(packages: list[str], timeout: int = 2400) -> list[str]:
    """The install command for the running interpreter (uv when available: much faster than pip)."""
    u = os.environ.get("FACTORY_UV") or shutil.which("uv")
    if u:
        return [u, "pip", "install", "--python", sys.executable, *packages]
    return [sys.executable, "-m", "pip", "install", "-q", *packages]


def reexec_runner(args: list[str]) -> int | None:
    """On Kaggle, run kaggle_pipeline.runner inside the pinned 3.12 venv and return its exit code.

    Returns None when already inside it or not on Kaggle, so the caller runs the batch itself."""
    wanted = os.environ.get("FACTORY_USE_VENV", "1" if Path("/kaggle").exists() else "0") == "1"
    if os.environ.get("FACTORY_IN_VENV") == "1" or not wanted:
        return None
    py = make_venv(MAIN_VENV, BASE_PACKAGES, with_torch=os.environ.get("FACTORY_VENV_TORCH", "1") == "1")
    # Kaggle notebook secrets are only readable from the image's own Python: hand them to the child as env vars
    from . import secret_store
    secret_store.export_to_env(*SECRET_NAMES)
    src = os.environ.get("FACTORY_ROOT", str(Path(__file__).resolve().parent.parent))
    env = {**os.environ, "FACTORY_IN_VENV": "1", "FACTORY_UV": uv(), "PYTHONUNBUFFERED": "1",
           "PYTHONPATH": src + os.pathsep + os.environ.get("PYTHONPATH", "")}
    print(f"[pyenv] running the batch with {py}", flush=True)
    return subprocess.run([str(py), "-m", "kaggle_pipeline.runner", *args], env=env, cwd=src).returncode
