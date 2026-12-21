"""Optional prop helper: TripoSR (MIT licence) turns one image into a mesh for the Blender template.

    python -m kaggle_pipeline.prop_generator --generate-prop path/to/kettle.png --name kettle

Runs TripoSR in a subprocess on the GPU (so its VRAM is freed when it exits), writes
/tmp/factory_props/<name>/mesh.obj and prints the path. Put that path under
visuals.prop_meshes.<hero> in the channel yaml (or pass it in the plan) and the scene builder
imports it in place of the procedural hero. Nothing here runs unless it is called.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

from . import gpu

REPO = "https://github.com/VAST-AI-Research/TripoSR.git"
HOME = Path("/tmp/TripoSR")
OUT = Path("/tmp/factory_props")


def ensure_triposr(log=print) -> Path:
    if (HOME / "run.py").exists():
        return HOME
    log("[prop] cloning TripoSR")
    subprocess.run(["git", "clone", "--depth", "1", REPO, str(HOME)], check=True, timeout=600)
    reqs = [r.strip() for r in (HOME / "requirements.txt").read_text().splitlines()
            if r.strip() and not r.startswith("#") and "gradio" not in r]
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", *reqs], check=True, timeout=1800)
    return HOME


def generate_prop(image: Path, name: str, out_root: Path = OUT, resolution: int = 256, log=print) -> Path:
    """image -> <out_root>/<name>/mesh.obj (background removed, mesh centred)."""
    if not gpu.cuda_available():
        raise RuntimeError("TripoSR needs a CUDA GPU")
    gpu.SLOT.release_all()   # heavy: nothing else may sit in VRAM
    home = ensure_triposr(log)
    out = out_root / name
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    subprocess.run([sys.executable, "run.py", str(Path(image).resolve()), "--output-dir", str(out),
                    "--model-save-format", "obj", "--mc-resolution", str(resolution)],
                   cwd=home, check=True, timeout=1800)
    mesh = next(out.rglob("mesh.obj"), None)
    if mesh is None:
        raise RuntimeError(f"TripoSR wrote no mesh for {image}")
    final = out / "mesh.obj"
    if mesh != final:
        shutil.move(str(mesh), final)
    gpu.free_gpu()
    log(f"[prop] {name}: {final}")
    return final


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--generate-prop", required=True, metavar="IMAGE", help="input image (object on a plain background)")
    ap.add_argument("--name", required=True, help="hero name the mesh replaces, e.g. bulb")
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--resolution", type=int, default=256, help="marching-cubes resolution")
    args = ap.parse_args(argv)
    print(generate_prop(Path(args.generate_prop), args.name, Path(args.out), args.resolution))
    return 0


if __name__ == "__main__":
    sys.exit(main())
