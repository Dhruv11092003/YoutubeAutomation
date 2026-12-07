# Clay-diorama 3D test (prototype, not used by the daily runs yet)

A Three.js scene rendered frame by frame in headless Chromium (software WebGL) and piped to FFmpeg.
Free and fully scriptable; no GPU needed.

```
cd tools/clay3d
npm pack three@0.160.0 && tar xzf three-0.160.0.tgz && cp package/build/three.module.js . && rm -rf package three-0.160.0.tgz
node render.js 60 test.mp4        # needs: npm i playwright (and npx playwright install chromium) + ffmpeg
```

Measured on 2026-12-07 (4 CPU cores): 283 ms per 1080x1920 frame, about 4 minutes per 30-second Short.
GitHub's private-repo runner has fewer cores, so expect roughly 8 minutes. Free CC0 models (Poly Pizza,
Kenney, Quaternius, as .glb) would look far better than the primitive shapes used here.
