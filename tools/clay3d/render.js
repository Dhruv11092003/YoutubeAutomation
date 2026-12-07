// Render the clay scene frame by frame in headless Chromium and pipe JPEG frames to FFmpeg.
// usage: node render.js <frames> <out.mp4>
const { chromium } = require('playwright');
const { spawn } = require('child_process');
const http = require('http');
const fs = require('fs');
const path = require('path');

const frames = parseInt(process.argv[2] || '60', 10);
const out = process.argv[3] || 'out.mp4';
const dir = __dirname;

(async () => {
  const srv = http.createServer((req, res) => {
    const f = path.join(dir, decodeURIComponent(req.url.split('?')[0]).replace(/^\/+/, ''));
    if (!f.startsWith(dir) || !fs.existsSync(f)) { res.writeHead(404); return res.end(); }
    res.writeHead(200, { 'Content-Type': f.endsWith('.js') ? 'text/javascript' : 'text/html' });
    fs.createReadStream(f).pipe(res);
  }).listen(0);
  const port = srv.address().port;
  const browser = await chromium.launch({ args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'] });
  const page = await browser.newPage({ viewport: { width: 1080, height: 1920 } });
  page.on('console', m => { if (m.type() === 'error') console.error('page:', m.text()); });
  await page.goto(`http://127.0.0.1:${port}/scene.html`);
  await page.waitForFunction('window.ready === true', null, { timeout: 30000 });
  const ff = spawn('ffmpeg', ['-y', '-loglevel', 'error', '-f', 'image2pipe', '-framerate', '30', '-c:v', 'mjpeg', '-i', '-',
    '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20', '-pix_fmt', 'yuv420p', out]);
  const t0 = Date.now();
  for (let i = 0; i < frames; i++) {
    const url = await page.evaluate(t => window.renderAt(t), i / 30);
    ff.stdin.write(Buffer.from(url.split(',')[1], 'base64'));
  }
  ff.stdin.end();
  await new Promise(r => ff.on('close', r));
  const secs = (Date.now() - t0) / 1000;
  console.log(JSON.stringify({ frames, seconds: secs, per_frame_ms: Math.round(secs * 1000 / frames),
                                est_30s_video_minutes: +((secs / frames) * 900 / 60).toFixed(1) }));
  await browser.close(); srv.close();
})().catch(e => { console.error(e); process.exit(1); });
