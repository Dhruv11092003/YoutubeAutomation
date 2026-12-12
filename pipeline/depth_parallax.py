"""2.5D depth parallax: makes a still 3D render move like a real camera dolly.

A small free depth model (Depth Anything V2 small, quantized ONNX, ~27 MB, CPU) estimates how far each pixel
is from the camera. While the camera pushes in or pans, near pixels shift a little more than far ones, so the
foreground separates from the background (the "parallax" look used by professional Shorts channels).

This only ADDS depth to the existing camera moves. If the model or onnxruntime is unavailable, or anything
fails, ``DepthCamera`` returns None and the caller keeps its normal flat camera move.
"""
from __future__ import annotations

import os

import numpy as np
from PIL import Image, ImageFilter

from . import log, net
from .settings import ROOT

L = log.get(__name__)
MODEL_URL = ("https://huggingface.co/onnx-community/depth-anything-v2-small/resolve/main/"
             "onnx/model_quantized.onnx")
MODEL_PATH = ROOT / ".cache" / "models" / "depth_anything_v2_small_q.onnx"
MODEL_MIN_BYTES = 20_000_000
IN_W, IN_H = 364, 644          # portrait input, multiples of 14 (the model's patch size)
MEAN = np.array([0.485, 0.456, 0.406], np.float32)
STD = np.array([0.229, 0.224, 0.225], np.float32)
AMP = 0.035                    # strongest shift as a share of frame width (~25 px at 720 wide)

_session = None
_failed = False


def _load():
    global _session, _failed
    if _session is not None or _failed:
        return _session
    try:
        import onnxruntime as ort
        if not MODEL_PATH.exists() or MODEL_PATH.stat().st_size < MODEL_MIN_BYTES:
            if os.environ.get("HIDDEN_MIND_OFFLINE") == "1":
                raise FileNotFoundError("offline and the depth model is not cached")
            MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
            MODEL_PATH.unlink(missing_ok=True)  # a cut-off earlier download
            net.download(MODEL_URL, MODEL_PATH, timeout=300)
        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        _session = ort.InferenceSession(str(MODEL_PATH), opts, providers=["CPUExecutionProvider"])
    except Exception as e:  # missing package, blocked download, corrupt file: fall back to flat moves
        L.warning("depth parallax unavailable (%s); using flat camera moves", e)
        _failed = True
    return _session


def depth_map(img: Image.Image) -> np.ndarray | None:
    """Depth for ``img`` at its own size, 0 = far .. 1 = near, smoothed so edges do not tear. None on failure."""
    sess = _load()
    if sess is None:
        return None
    try:
        x = np.asarray(img.convert("RGB").resize((IN_W, IN_H), Image.BICUBIC), np.float32) / 255.0
        x = ((x - MEAN) / STD).transpose(2, 0, 1)[None]
        name = sess.get_inputs()[0].name
        d = np.asarray(sess.run(None, {name: x.astype(np.float32)})[0], np.float32).squeeze()
        lo, hi = np.percentile(d, 2), np.percentile(d, 98)
        if not np.isfinite(hi - lo) or hi - lo < 1e-6:
            return None
        d = np.clip((d - lo) / (hi - lo), 0, 1)
        dm = Image.fromarray((d * 255).astype(np.uint8)).resize(img.size, Image.BILINEAR)
        dm = dm.filter(ImageFilter.GaussianBlur(max(2, img.width // 160)))
        return np.asarray(dm, np.float32) / 255.0
    except Exception as e:
        L.warning("depth estimate failed (%s); using a flat camera move", e)
        return None


class DepthCamera:
    """Warps already-cropped frames of one shot by its depth map. Build with ``DepthCamera.for_image``."""

    def __init__(self, depth: np.ndarray):
        self.depth = depth  # depth of the source image (same size as the image the crops are taken from)
        self._grid = None

    def _xy(self, W: int, H: int):
        if self._grid is None or self._grid[0].shape != (H, W):
            yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
            self._grid = (xx, yy)
        return self._grid

    @classmethod
    def for_image(cls, img: Image.Image) -> "DepthCamera | None":
        d = depth_map(img)
        return cls(d) if d is not None else None

    def warp(self, frame: Image.Image, box: tuple, e: float, move: str) -> Image.Image:
        """Shift near pixels more than far ones. ``box`` is the crop of the source image this frame shows,
        ``e`` the eased progress 0..1 of the shot. Direction follows the camera move."""
        W, H = frame.size
        dimg = Image.fromarray(self.depth, mode="F").resize((W, H), Image.BILINEAR, box=box)
        d = np.asarray(dimg, np.float32) - 0.35          # mid-depth stays still, near and far move opposite
        s = (e - 0.5) * 2.0                                # -1 .. 1 across the shot
        sx, sy = {"pan_left": (-1.0, 0.0), "tilt_up": (0.0, -1.0)}.get(move, (1.0, 0.35))
        amp = AMP * W
        if move.startswith("push_in") or move == "pull_out":
            # dolly: near things grow out from the centre faster than far things
            k = (1.0 if move != "pull_out" else -1.0) * amp * 0.9 * e / max(W, H) * 2
            xx, yy = self._xy(W, H)
            cx, cy = W / 2.0, H / 2.0
            src_x = xx - (xx - cx) * k * d
            src_y = yy - (yy - cy) * k * d
            src_x -= amp * 0.25 * s * d   # plus a gentle sideways drift so the push is never static
        else:
            xx, yy = self._xy(W, H)
            src_x = xx - amp * s * sx * d
            src_y = yy - amp * s * sy * d
        xi = np.clip(np.rint(src_x), 0, W - 1).astype(np.intp)
        yi = np.clip(np.rint(src_y), 0, H - 1).astype(np.intp)
        return Image.fromarray(np.asarray(frame)[yi, xi])
