"""Weekly content factory that runs on Kaggle GPUs.

Heavy work (LLM scripts, TTS, Blender, Manim, FFmpeg) happens in the Kaggle kernel built by
kaggle_kernel/build_kernel.py. Finished MP4s and weekly_manifest.json go to Google Drive,
and publisher/youtube_publisher.py (GitHub Actions) uploads due videos to YouTube.

Every module keeps heavy imports (torch, kokoro, manim, bpy) inside functions, so the
package imports cleanly on a small CPU runner and under --dry-run.
"""

__version__ = "1.0.0"
