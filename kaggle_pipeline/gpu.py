"""GPU hygiene for the Kaggle T4s: one heavy model in VRAM at a time, fp16 only.

T4 (Turing, sm_75) has no bf16 or FP8 tensor cores, so every model here loads in float16.
Heavy models (video diffusion, TripoSR) evict everything else before they load; light
models (Kokoro, faster-whisper, Depth Anything V2 Small) may share the card but are evicted
by a heavy one. Between stages: ``del model; torch.cuda.empty_cache(); gc.collect()``.
"""
from __future__ import annotations

import gc
import time
from typing import Any, Callable

DTYPE_NAME = "float16"   # never bfloat16 / fp8 on a T4


def torch_or_none():
    try:
        import torch  # type: ignore
        return torch
    except Exception:
        return None


def cuda_available() -> bool:
    torch = torch_or_none()
    return bool(torch is not None and torch.cuda.is_available())


def dtype():
    torch = torch_or_none()
    return getattr(torch, DTYPE_NAME) if torch is not None else None


def free_gpu() -> None:
    """Release cached VRAM after a model has been deleted."""
    gc.collect()
    torch = torch_or_none()
    if torch is not None and torch.cuda.is_available():
        torch.cuda.empty_cache()
        try:
            torch.cuda.ipc_collect()
        except Exception:
            pass


def vram_used_mb() -> float:
    torch = torch_or_none()
    if torch is None or not torch.cuda.is_available():
        return 0.0
    return sum(torch.cuda.memory_allocated(i) for i in range(torch.cuda.device_count())) / 2 ** 20


class ModelSlot:
    """Holds loaded models by name; loading a heavy model unloads every other model first."""

    def __init__(self, log: Callable[[str], None] = print):
        self.models: dict[str, Any] = {}
        self.heavy: set[str] = set()
        self.log = log

    def get(self, name: str, loader: Callable[[], Any], heavy: bool = False) -> Any:
        if name in self.models:
            return self.models[name]
        if heavy:
            self.release_all()
        elif self.heavy:
            for other in list(self.heavy):
                self.release(other)
        t0 = time.time()
        model = loader()
        self.models[name] = model
        if heavy:
            self.heavy.add(name)
        self.log(f"[gpu] loaded {name} in {time.time() - t0:.0f}s ({'heavy' if heavy else 'light'}, "
                 f"{vram_used_mb():.0f} MB allocated)")
        return model

    def release(self, name: str) -> None:
        model = self.models.pop(name, None)
        self.heavy.discard(name)
        if model is not None:
            del model
            free_gpu()
            self.log(f"[gpu] released {name} ({vram_used_mb():.0f} MB still allocated)")

    def release_all(self) -> None:
        for name in list(self.models):
            self.release(name)


SLOT = ModelSlot()
