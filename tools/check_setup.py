#!/usr/bin/env python3
"""Real integration checks for every configured credential. Prints PASS / FAIL / SKIPPED; never prints secrets.

    python tools/check_setup.py            # all
    python tools/check_setup.py gemini pexels
A mocked test passing is NOT evidence that a real integration works. This script is.
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline import log  # noqa: E402
from pipeline.settings import ROOT, load_dotenv, secret  # noqa: E402

RESULTS = []


def report(name, status, detail=""):
    RESULTS.append((name, status, detail))
    print(f"{status:8} {name:22} {detail}")


def check_tools():
    ok = shutil.which("ffmpeg") and shutil.which("ffprobe")
    filt = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout if ok else ""
    need = [f for f in ("ass", "xfade", "loudnorm", "sidechaincompress") if f" {f} " not in filt]
    report("ffmpeg", "PASS" if ok and not need else "FAIL", f"missing filters {need}" if need else "found with required filters")
    report("python", "PASS" if sys.version_info[:2] >= (3, 11) else "FAIL", sys.version.split()[0])


def check_gemini():
    if not secret("GEMINI_API_KEY"):
        return report("gemini", "SKIPPED", "GEMINI_API_KEY not set")
    from pipeline.llm import Gemini
    g = Gemini(secret("GEMINI_MODEL"))
    r = g.json('Return JSON {"ok": true, "word": "<one English word>"}', temperature=0, purpose="setup_check")
    report("gemini", "PASS" if r.get("ok") else "FAIL", f"models: {g.models[:3]}")


def check_pexels():
    if not secret("PEXELS_API_KEY"):
        return report("pexels", "SKIPPED", "PEXELS_API_KEY not set")
    from pipeline import visual_retriever as V
    r = V.pexels("person walking into office meeting", per_page=3)
    report("pexels", "PASS" if r else "FAIL", f"{len(r)} clips; first: {r[0].name[:40] if r else '-'}")


def check_pixabay():
    if not secret("PIXABAY_API_KEY"):
        return report("pixabay", "SKIPPED", "optional; PIXABAY_API_KEY not set")
    from pipeline import visual_retriever as V
    r = V.pixabay("brain", per_page=3)
    report("pixabay", "PASS" if r else "FAIL", f"{len(r)} clips")


def check_research():
    from pipeline import research
    c = research.crossref("spotlight effect social judgment", 2)
    report("crossref", "PASS" if c else "FAIL", c[0].short_cite if c else "")
    p = research.pubmed("spotlight effect Gilovich", 2)
    report("pubmed", "PASS" if p and p[0].abstract else "FAIL", p[0].short_cite if p else "")
    o = research.openalex("spotlight effect", 2)
    report("openalex", "PASS" if o else ("FAIL" if secret("OPENALEX_API_KEY") else "SKIPPED"),
           "" if o else "add the free OPENALEX_API_KEY (keyless budget is shared and often exhausted)")


def check_wikimedia():
    from pipeline import visual_retriever as V
    r = V.wikimedia_stills("Ivan Pavlov", 4)
    report("wikimedia", "PASS" if r else "FAIL", f"{len(r)} PD/CC0/CC-BY images")


def check_voice():
    from pipeline import voice
    try:
        voice.KokoroEngine(ROOT / ".cache" / "models")
        report("voice:kokoro", "PASS", "model loaded")
    except Exception as exc:
        report("voice:kokoro", "FAIL", str(exc)[:120])
    try:
        a = voice.EdgeEngine(ROOT / ".cache" / "edge").synth("Testing the fallback voice.", "en-US-AndrewNeural", 160)
        report("voice:edge", "PASS" if len(a) > 1000 else "FAIL", f"{len(a) / 24000:.1f}s audio")
    except Exception as exc:
        report("voice:edge", "FAIL", f"fallback unavailable ({str(exc)[:80]})")


def check_drive():
    if not secret("GDRIVE_TOKEN_JSON"):
        return report("drive", "SKIPPED", "GDRIVE_TOKEN_JSON not set")
    from pipeline.drive import Drive
    d = Drive(json.loads((ROOT / "channel.json").read_text())["drive"]["root_folder"])
    report("drive", "PASS", f"folders ready: {', '.join(sorted(d.folders))}")


def check_youtube():
    tok = ROOT / "config" / "youtube_token.json"
    if not tok.exists():
        return report("youtube", "SKIPPED", "run `python hiddenmind.py auth` (read-only) to enable analytics")
    from pipeline.config import load_config
    from pipeline.youtube_data import YouTubeAPIClient
    c = YouTubeAPIClient(load_config(), interactive=False)
    ch = c.data.channels().list(part="snippet", mine=True).execute().get("items", [])
    report("youtube", "PASS" if ch else "FAIL", ch[0]["snippet"]["title"] if ch else "no channel on this account")


def check_llm_free():
    """One tiny call to every configured non-Gemini free provider."""
    from pipeline import llm as LLM
    any_set = False
    for spec in LLM.PROVIDERS:
        try:
            p = LLM.OpenAICompat(spec)
        except LLM.LLMUnavailable:
            continue
        any_set = True
        try:
            out = LLM._extract_json(p.complete('Return JSON {"ok": true}', None, True, 0.0, True))
            report(f"llm:{spec['name']}", "PASS" if out.get("ok") else "FAIL", f"models: {p.models[:3]}")
        except Exception as exc:
            report(f"llm:{spec['name']}", "FAIL", str(exc)[:160])
    if not any_set:
        report("llm_free", "SKIPPED", "no GROQ/CEREBRAS/MISTRAL/OPENROUTER key set (Gemini only)")


def check_cloudflare():
    if not (secret("CLOUDFLARE_ACCOUNT_ID") and secret("CLOUDFLARE_API_TOKEN")):
        return report("cloudflare", "SKIPPED", "CLOUDFLARE_ACCOUNT_ID / CLOUDFLARE_API_TOKEN not set")
    from pipeline import illustrator as I
    img = I._cloudflare("stylized 3D animated film still, a curious cat on a windowsill at sunset", 1)
    report("cloudflare", "PASS" if img else "FAIL", f"image {img.size}" if img else "no image (daily allowance used up?)")


def check_youtube_upload():
    """Signs in with the upload key and reads its permissions. Uploads nothing."""
    if not secret("YOUTUBE_UPLOAD_TOKEN_JSON"):
        return report("youtube_upload", "SKIPPED", "YOUTUBE_UPLOAD_TOKEN_JSON not set")
    import json as _j
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from pipeline import youtube_upload as YU
    info = YU.parse_token(secret("YOUTUBE_UPLOAD_TOKEN_JSON"))
    creds = Credentials.from_authorized_user_info(info, [YU.UPLOAD_SCOPE])
    creds.refresh(Request())
    granted = set(getattr(creds, "granted_scopes", None) or [])
    YU.check_scopes(granted)
    report("youtube_upload", "PASS", f"key works; permissions: {sorted(s.rsplit('/', 1)[-1] for s in granted) or 'upload'}")


def check_youtube_hi():
    """Hindi channel keys: the upload key signs in with upload-only permission; the analytics key reads the channel
    name. Nothing is uploaded or changed."""
    import json as _j
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from pipeline import youtube_upload as YU
    if not secret("YOUTUBE_UPLOAD_TOKEN_JSON_HI"):
        report("youtube_upload_hi", "SKIPPED", "YOUTUBE_UPLOAD_TOKEN_JSON_HI not set")
    else:
        try:
            creds = Credentials.from_authorized_user_info(YU.parse_token(secret("YOUTUBE_UPLOAD_TOKEN_JSON_HI")), [YU.UPLOAD_SCOPE])
            creds.refresh(Request())
            YU.check_scopes(set(getattr(creds, "granted_scopes", None) or []))
            report("youtube_upload_hi", "PASS", "Hindi upload key works (upload-only)")
        except Exception as exc:
            report("youtube_upload_hi", "FAIL", str(exc)[:200])
    if not secret("YOUTUBE_TOKEN_JSON_HI"):
        return report("youtube_analytics_hi", "SKIPPED", "YOUTUBE_TOKEN_JSON_HI not set")
    try:
        from googleapiclient.discovery import build
        scopes = ["https://www.googleapis.com/auth/yt-analytics.readonly", "https://www.googleapis.com/auth/youtube.readonly"]
        creds = Credentials.from_authorized_user_info(YU.parse_token(secret("YOUTUBE_TOKEN_JSON_HI")), scopes)
        creds.refresh(Request())
        broad = set(getattr(creds, "granted_scopes", None) or []) & set(YU.TOO_BROAD)
        if broad:
            return report("youtube_analytics_hi", "FAIL", f"key has more than read-only permission: {sorted(broad)}")
        ch = build("youtube", "v3", credentials=creds, cache_discovery=False).channels().list(
            part="snippet", mine=True).execute().get("items", [])
        report("youtube_analytics_hi", "PASS" if ch else "FAIL",
               f"reads channel: {ch[0]['snippet']['title']}" if ch else "no channel on this account")
    except Exception as exc:
        report("youtube_analytics_hi", "FAIL", str(exc)[:200])


CHECKS = {"tools": check_tools, "youtube_hi": check_youtube_hi, "cloudflare": check_cloudflare, "youtube_upload": check_youtube_upload, "llm_free": check_llm_free, "gemini": check_gemini, "pexels": check_pexels, "pixabay": check_pixabay,
          "research": check_research, "wikimedia": check_wikimedia, "voice": check_voice, "drive": check_drive,
          "youtube": check_youtube}


def main(argv):
    load_dotenv()
    log.setup(level="WARNING", json_lines=False)
    for name in (argv or CHECKS):
        try:
            CHECKS[name]()
        except Exception as exc:
            report(name, "FAIL", f"{exc.__class__.__name__}: {str(exc)[:160]}")
    return 1 if any(s == "FAIL" for _, s, _ in RESULTS) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
