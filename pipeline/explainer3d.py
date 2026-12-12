"""English channel format (owner, 2026-12-10): 3D-render explainers for the US Shorts feed, no stick figures.

Why this format: in US Shorts data (vidIQ outliers, Sep-Dec 2026) brand-new faceless channels break out with 3D
"what happens if / how it really works" explainers ("What If You Went Through a Car Wash Without a Car?" 39K views
on a 981-subscriber channel, "How Long Would You Survive on Every Planet?" 30K on 54 subscribers, "What Happens If
You Swallow a Fly?" 20K on 177). Gemini's US research (Dec 2026) adds the business-secrets angle ("why companies
quietly ..."), which also breaks out for tiny channels and keeps the audience American.

Same machinery as the story channels (comedy.ComedyProduction): researched topics, facts quoted from abstracts or
Wikipedia and fact-checked, a story outline, a script that is linted and reviewed, strict publish gate. What is new:
  * three series (SERIES), second-person POV narration ("You swallow the gum..."), no recurring character
  * every scene has 1-2 SHOTS: a full-screen stylised 3D render (FLUX via pipeline.illustrator) with its own camera
    move and an optional 1-3 word label, so the picture changes every ~2 seconds
  * the question stays on screen as a bold title from frame 1 (instant "genre confirmation" in the feed)
"""
from __future__ import annotations

import math
import os
import random
import re
import subprocess
from dataclasses import asdict
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from . import asset_manager as AM
from . import audio_processor as AP
from . import brand_system as B
from . import comedy as C
from . import depth_parallax as DP
from . import log, research, scene_render, subtitles, video_editor
from .make_short import TopicRejected, slug
from .source_manager import Source, merge, title_similarity

L = log.get(__name__)

SERIES = {
    "what_if": "'What if ___?' / 'What would happen if ___ for 5 seconds?' answered with real physics, chemistry or "
               "biology (gravity switched off, Earth stopped spinning, the Moon vanished, you stood on Jupiter, all "
               "the ice melted at once)",
    "inside_you": "'What actually happens inside you when ___?' - the hidden mechanism of an everyday body moment "
                  "(you swallow gum, you sneeze, you get goosebumps, your ears pop, you crack your knuckles), "
                  "explained as how it WORKS, never health advice",
    "how_it_works": "'How does ___ actually work?' / 'Why does ___ really ___?' - the hidden engineering or business "
                    "trick behind everyday American things (elevators, microwaves, airplane toilets, self-checkout, "
                    "why Costco's hot dog is still $1.50, why hotels skip the 13th floor), explained, never money advice",
}
# Owner 2026-12-12: favour 'inside you' and 'what if'; 'how it works' scripts came out dry and technical and were
# rejected by the editor (airplane toilet, drive-through speakers), so it runs about once in seven Shorts.
SERIES_WEIGHT = {"what_if": 1.0, "inside_you": 1.0, "how_it_works": 0.25}
# Picture directions the narrator must never read out (run 48535510841: "A 3-D cutaway shows ...").
STAGE_WORDS = re.compile(r"\b(cut-?away|camera|close-?up|zoom(s|ed)? (in|out)|3[\s\-\u2010-\u2014]?d\b|on screen|"
                         r"the (scene|shot|picture|animation|frame) |we see|(shows?|showing) (a|an|the) )", re.I)
WEAK_HOOK = re.compile(r"^\s*(did you (ever|know)|have you ever|ever wondered|what would happen)", re.I)

MOVES = ("push_in", "pull_out", "pan_left", "pan_right", "tilt_up", "push_in_fast")
STYLE_3D = ("high-quality stylized 3D render, Pixar-like realism, soft global illumination, cinematic rim light, "
            "glossy detailed materials, shallow depth of field, vertical composition with the main subject large in "
            "the centre, clean uncluttered background, one single scene, no text, no letters, no numbers, no logos, "
            "no watermark, not a collage, no split screen")
ART = {"what_if": "epic cinematic scale, dramatic sky and lighting",
       "inside_you": "translucent anatomical cutaway view, warm pink and red tones, glowing details, friendly not gory",
       "how_it_works": "clean cutaway / x-ray view of the object, bright studio lighting, miniature diorama feel"}
DURATION = [28, 40]

TOPIC_PROMPT_3D = """You plan an English YouTube Shorts channel for a US audience: 3D-animated explainers that answer
a question people are curious about (the style of the 3D "what happens if" channels that blow up in the US feed).
Audience: US adults 18-34. Goal: people watch to the end, rewatch and share.
Series for this video: {pillar} — {pillar_desc}.
Propose 8 topics. Each must be (a) instantly intriguing from the question alone, (b) very VISUAL (something you can
show in a 3D render: a cutaway, a giant scale, an object in action), (c) answerable from published research or a
solid encyclopedia article (we only state what the source says), (d) with a clear, satisfying ANSWER (a cause, a
"because", a sequence of what happens), never "scientists don't know".
(e) monetization-safe: explain how something WORKS (physics, biology, chemistry, engineering, how a business makes
its money); never what is good or bad for you: no health advice, diets, remedies, medicine, money advice, law,
politics, religion, nothing gory or frightening for its own sake, nothing dangerous anyone could copy.
Do NOT repeat any of these past or rejected topics: {avoid}
Return JSON {{"candidates": [{{"topic": "<specific>", "hook_hi": "<the on-screen question, max 8 words, e.g.
'What If You Swallowed a Fly?'>", "angle": "<the surprising answer we expect>", "search_queries": ["<2 short academic
search queries>", "<1 Wikipedia article title that explains it>"], "curious": <1-10>, "relatable": <1-10>,
"researchable": <1-10>}}]}}"""

STORY_PROMPT_3D = """You plan one {language} YouTube Short (28-40 seconds) for {audience}: a 3D-animated explainer
told to the viewer in the second person ("you"), like the 3D "what happens if" channels.
Topic and question: {topic}
VERIFIED FACTS (the only facts the video may state): {facts}
The answer in plain words: {answer}
Write 3 DIFFERENT outlines. Each follows the viewer through what happens, step by step, like a camera ride:
- context: the opening POV moment the question puts the viewer in ("You are standing on the Moon when...")
- problem: what starts happening first, the thing that makes the viewer need the answer
- question: the ONE question the video answers
- answer: the verified fact in everyday words (no jargon; a clearly-marked comparison is allowed)
- proof_moment: the most visual moment, where the viewer SEES the answer happen (a cutaway, a giant scale, a reveal)
- payoff: the last beat, a twist or callback that flows straight back into the first line so the Short loops;
  never a question, never a moral
Then pick the best: the clearest, most visual sequence with the strongest payoff.
Return JSON {{"outlines": [{{"context": "", "problem": "", "question": "", "answer": "", "proof_moment": "",
 "payoff": ""}}], "best": 0, "why": ""}}"""

SCRIPT_PROMPT_3D = """Write an English YouTube Short script ({lo}-{hi} seconds, about {wlo}-{whi} spoken words): a
3D-animated explainer for a US audience, told to the viewer in the second person.
Topic: {topic}
VERIFIED FACTS (the ONLY facts you may state; say them simply, never add numbers, details or stronger words):
{facts}
OUTLINE (follow it beat by beat):
{outline}
HOW TO WRITE IT (the US Shorts feed decides in 2 seconds and loses viewers in the middle):
- 6-8 scenes, each 5-12 spoken words. Every scene moves forward; something new happens in every line.
- Scene 1 is the HOOK, max 8 words, a shock statement, a POV setup or a negation, about the viewer ("You just
  swallowed a fly.", "Never stand here when the Earth stops."). No greeting, no "Did you know", no setup.
- Give the first verified fact by scene 3. No filler ("But why?", "Let's find out", "Here's the thing").
- Plain, punchy American English a 12-year-old follows; short sentences; present tense ("Your stomach acid hits it").
- The narration is ONLY what the narrator says to the viewer. Never describe the picture, camera, cutaway, 3D view
  or animation in the narration ("A cutaway shows...", "The camera pulls back..." are forbidden); that goes in shots.
- ONE QUESTION: the video answers exactly the topic's question. "title_hi" is that question; scene 1 asks it in
  the same words or makes a shock/POV statement about it; every later scene moves toward answering THAT question
  with the verified facts. Never switch to a neighbouring question (a "how does the coffee machine work" video
  never opens with "why does coffee wake you up").
- NO jargon: never a scientific name of a body part, nerve, gland, chemical, law or machine part. Say what it is or
  does instead ("the spit glands under your ears", not "the parotid gland"; "your rest-and-digest nerves", not
  "parasympathetic nerves").
- Stay within {whi} words in total; count them. Shorter wins on Shorts.
- Every verified fact appears once, said PLAINLY and completely, in a scene whose "fact" is its id (F1, F2...).
  Scenes without a fact are vivid steps of the sequence, never a factual-sounding claim the facts do not support.
- The ENDING has two jobs. The second-to-last scene lands the payoff from the outline: the biggest, most surprising
  consequence of the answer, said clearly (cause -> effect, the viewer feels "whoa"). The last scene is one short
  line that closes it AND whose last words lead straight back into scene 1, so the Short loops. A loop without a
  payoff is a weak ending. Not a question, not a lesson.
- Safe: nothing gory, nothing adult, no advice of any kind, nothing anyone could copy dangerously.
SHOTS (the pictures; this is what keeps people watching): every scene has 1-2 shots ("shots"), 2 when the scene has
more than 8 words. Each shot is ONE full-screen 3D render that shows exactly what the words say at that moment:
  "image": 12-30 words describing the 3D picture: the main subject, what it is doing, the camera angle (extreme
           close-up, cutaway view, top-down, giant scale next to a tiny person, inside view...). Concrete and
           visual; the same objects keep the same look across shots. No text, signs, brand logos or real people's
           faces in the picture.
  "move": one of {moves}
  "label": optional 1-3 word on-screen label naming what is shown ("STOMACH ACID", "1,000 MPH"), or "". Numbers
           only if they are in the verified facts.
Return JSON {{"title_hi": "<the on-screen question, max 7 words>", "scenes": [{{"narration": "", "fact": "F1 or null",
 "sfx": "", "shots": [{{"image": "", "move": "push_in", "label": ""}}]}}]}}
sfx (optional per scene): whoosh, pop, ding, crash, boing or ""."""

QUESTION_CHECK = """A YouTube Short promises to answer this question: "{question}"
Its narration:
{script}
Judge strictly as a viewer. same_question: does scene 1 ask this same question (synonyms are fine, e.g. "mouth
water" = "salivate") or set it up, rather than a different one? answers_it: by the end, does the narration clearly
answer THIS question with a cause and its effect?
Return JSON {{"same_question": true, "answers_it": true, "problem": "<one sentence if either is false, else ''>"}}"""

REVISE_PROMPT_3D = """Improve this English 3D-explainer Shorts script. Keep the same JSON format (including every
scene's "shots") and the same verified facts (never add a new fact, number or detail). Apply these fixes:
{fixes}
- Plain words only: replace every scientific or technical name with what it is or does.
VERIFIED FACTS:
{facts}
SCRIPT JSON:
{script}
Return the full improved JSON {{"title_hi": "", "scenes": [...]}}"""

META_PROMPT_3D = """Write YouTube metadata for an English 3D-explainer Short (US audience).
Script: \"\"\"{script}\"\"\"
Real fact behind it: {fact}
Rules: title max 55 characters, honest (no fake promises), no ALL CAPS words, at most one emoji. The title is the
question itself, the way the breakout channels write it ("What If You Went Through a Car Wash Without a Car?",
"What Happens If You Swallow a Fly?", "Why Costco's Hot Dog Is Still $1.50"). Summary: 2 short sentences. Pinned
comment: a question that invites replies. Tags: 12 search terms.
Return JSON {{"title": "", "alt_titles": ["", ""], "summary": "", "hashtags": ["<2-3>"], "tags": [],
 "pinned_comment": ""}}"""


def researchable_any(cand: dict) -> bool:
    """Papers with abstracts, or a relevant Wikipedia article (engineering and business topics rarely have papers)."""
    if C.researchable(cand, need=2):
        return True
    terms = [t.lower() for t in re.findall(r"[A-Za-z]{4,}", cand.get("topic", ""))]
    for q in list(cand.get("search_queries") or [])[-1:] + [cand.get("topic", "")]:
        for s in research.wikipedia(q, rows=1, chars=2500, focus=terms):
            text = f"{s.title} {s.abstract}".lower()
            if sum(t in text for t in set(terms)) >= 2:
                return True
    return False


def clean_shots(sc: dict, i: int) -> list[dict]:
    out = []
    for sh in (sc.get("shots") or [])[:2]:
        if not isinstance(sh, dict):
            continue
        img = re.sub(r"\s+", " ", str(sh.get("image") or "")).strip()
        if len(img.split()) < 4:
            continue
        label = re.sub(r"\s+", " ", str(sh.get("label") or "")).strip().upper()[:22]
        out.append({"image": img[:400], "move": sh.get("move") if sh.get("move") in MOVES else MOVES[(i + len(out)) % 6],
                    "label": label})
    if not out:  # the writer left a scene without a picture: show what the line says
        out.append({"image": f"3D scene showing: {sc['narration']}", "move": MOVES[i % 6], "label": ""})
    return out


def _placeholder(path: Path, text: str, seed: int) -> Path:
    """Offline runs (tests) have no image service: a simple gradient card stands in."""
    rng = random.Random(seed)
    a, b = [tuple(rng.randrange(40, 220) for _ in range(3)) for _ in range(2)]
    img = Image.new("RGB", (768, 1344))
    px = np.linspace(0, 1, 1344)[:, None, None]
    arr = (np.array(a) * (1 - px) + np.array(b) * px).astype(np.uint8)
    img = Image.fromarray(np.repeat(arr, 768, axis=1))
    d = ImageDraw.Draw(img)
    for _ in range(60):  # some detail, so the camera move is visible (like a real render)
        x, y, r = rng.randrange(768), rng.randrange(1344), rng.randrange(10, 60)
        d.ellipse((x - r, y - r, x + r, y + r), fill=tuple(rng.randrange(256) for _ in range(3)))
    d.text((40, 600), text[:60], fill=(255, 255, 255))
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path)
    return path


# ------------------------------------------------------------------ frame overlays
def _wrap(d: ImageDraw.ImageDraw, text: str, font, width: float) -> list[str]:
    lines, cur = [], ""
    for w in text.split():
        t = f"{cur} {w}".strip()
        if d.textlength(t, font=font) <= width or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    return lines + ([cur] if cur else [])


def draw_title(frame: Image.Image, title: str, accent: tuple) -> None:
    """The question, on screen for the whole video: bold white on a dark rounded card in the top safe zone."""
    if not title:
        return
    RW = frame.width
    d = ImageDraw.Draw(frame, "RGBA")
    f = B.font("sans_black", int(RW * 0.062))
    lines = _wrap(d, title, f, RW * 0.80)[:3]
    lh = int(RW * 0.075)
    w = max(d.textlength(x, font=f) for x in lines) + RW * 0.07
    h = lh * len(lines) + RW * 0.045
    x0, y0 = (RW - w) / 2, frame.height * 0.115
    d.rounded_rectangle((x0, y0, x0 + w, y0 + h), radius=int(RW * 0.03), fill=(12, 14, 18, 215),
                        outline=accent + (255,), width=max(2, RW // 240))
    for k, line in enumerate(lines):
        d.text((RW / 2, y0 + RW * 0.0225 + k * lh), line, font=f, fill=(255, 255, 255, 255), anchor="ma")


def draw_label(frame: Image.Image, label: str, t: float, accent: tuple) -> None:
    """A short label that pops in under the title when a shot starts."""
    if not label or t < 0.15:
        return
    k = min(1.0, (t - 0.15) / 0.2)
    RW = frame.width
    d = ImageDraw.Draw(frame, "RGBA")
    f = B.font("sans_black", int(RW * 0.05))
    tw = d.textlength(label, font=f)
    pad = RW * 0.025
    bw, bh = tw + 2 * pad, RW * 0.05 + 2 * pad
    x, y = (RW - bw) / 2, frame.height * 0.40 - (1 - k) * 20
    d.rounded_rectangle((x, y, x + bw, y + bh), radius=int(RW * 0.02), fill=accent + (int(235 * k),))
    d.text((RW / 2, y + pad * 0.8), label, font=f, fill=(14, 17, 22, int(255 * k)), anchor="ma")


PICTURE_CHECK = """This picture will be on screen while the narrator of a science Short says: "{narration}"
It was meant to show: "{intended}"
Judge it like a strict video editor. Does it clearly show the thing being said, correctly? Mark it down for: the wrong
object or process, something scientifically wrong or misleading, garbled or fake text and labels, broken anatomy
(extra fingers, melted faces), or anything disturbing. Return JSON {{"score": 0-10, "problem": "<short, or empty>",
"better_prompt": "<one sentence describing the picture that WOULD show the line correctly, no text in the image>"}}"""
MATCH_OK = 6.0  # a picture scoring below this is redrawn once, then swapped or flagged


def picture_score(llm, path: Path, narration: str, intended: str) -> dict | None:
    """Free Gemini vision check: does this picture show what is being said? None when no vision model answers
    (the video is then made exactly as before)."""
    if llm is None or not hasattr(llm, "client"):
        return None
    try:
        import json as _j
        from google.genai import types
        data = Path(path).read_bytes()
        mime = "image/png" if str(path).lower().endswith(".png") else "image/jpeg"
        for model in list(getattr(llm, "fast_models", None) or getattr(llm, "models", []))[:3]:
            try:
                r = llm.client.models.generate_content(
                    model=model, contents=[types.Part.from_bytes(data=data, mime_type=mime),
                                           PICTURE_CHECK.format(narration=narration, intended=intended)],
                    config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0))
                out = _j.loads(r.text)
                out = out[0] if isinstance(out, list) and out else out
                return {"score": float(out.get("score", 0)), "problem": str(out.get("problem", ""))[:200],
                        "better_prompt": str(out.get("better_prompt", ""))[:300]}
            except Exception as exc:
                if any(c in str(exc) for c in ("429", "404", "503", "RESOURCE_EXHAUSTED")):
                    continue
                raise
    except Exception as exc:
        L.info(f"picture check skipped: {str(exc)[:120]}")
    return None


def render_shot(img_path: Path, seconds: float, out: Path, idx: int, move: str, title: str, label: str,
                accent: tuple, flash: bool) -> Path:
    """One shot: slow camera move over the 3D render (never a still frame), title card, label, flash on the cut."""
    RW, RH, FPS = scene_render.RW, scene_render.RH, B.FPS
    n = max(1, int(round(seconds * FPS)))
    img = Image.open(img_path).convert("RGB")
    pad = 1.22
    scale = max(RW * pad / img.width, RH * pad / img.height)
    big = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
    m = min(big.width / (RW * pad), big.height / (RH * pad))
    cam = DP.DepthCamera.for_image(big) if os.environ.get("HM_PARALLAX", "1") != "0" else None
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{RW}x{RH}", "-r", str(FPS),
           "-i", "-", "-vf", f"scale={B.W}:{B.H}:flags=lanczos,format=yuv420p", "-frames:v", str(n),
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-r", str(FPS), str(out)]
    out.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for f in range(n):
            t = f / FPS
            p = f / max(n - 1, 1)
            e = p * p * (3 - 2 * p)
            zoom = {"push_in": 1.0 + 0.16 * e, "pull_out": 1.16 - 0.16 * e, "push_in_fast": 1.0 + 0.26 * e}.get(move, 1.08)
            vw, vh = RW * m / zoom, RH * m / zoom
            cx, cy = big.width / 2, big.height / 2
            rx, ry = (big.width - vw) / 2, (big.height - vh) / 2
            if move == "pan_right":
                cx += rx * (2 * e - 1)
            elif move == "pan_left":
                cx -= rx * (2 * e - 1)
            elif move == "tilt_up":
                cy += ry * (1 - 2 * e)
            box = (cx - vw / 2, cy - vh / 2, cx + vw / 2, cy + vh / 2)
            frame = big.resize((RW, RH), Image.BILINEAR, box=box)
            if cam is not None:  # 2.5D depth on the bare picture, before any text is drawn on it
                frame = cam.warp(frame, box, e, move)
            draw_title(frame, title, accent)
            draw_label(frame, label, t, accent)
            if flash and f < 3:  # 3-frame flash on the cut: a pattern interrupt
                frame = Image.blend(frame, Image.new("RGB", frame.size, (255, 255, 255)), 0.22 * (3 - f) / 3)
            proc.stdin.write(frame.tobytes())
        proc.stdin.close()
        err = proc.stderr.read().decode(errors="replace")
        rc = proc.wait()
    except BrokenPipeError:
        rc, err = proc.wait(), proc.stderr.read().decode(errors="replace")
    proc.stderr.close()
    if rc != 0:
        raise RuntimeError(f"ffmpeg failed rendering shot {idx}: {err[-600:]}")
    return out


class Explainer3DProduction(C.ComedyProduction):
    """The English channel's production line: researched 3D explainers (see the module docstring)."""

    PROMPTS = {"TOPIC_PROMPT": TOPIC_PROMPT_3D, "STORY_PROMPT": STORY_PROMPT_3D, "SCRIPT_PROMPT": SCRIPT_PROMPT_3D,
               "REVISE_PROMPT": REVISE_PROMPT_3D, "META_PROMPT": META_PROMPT_3D}

    def __init__(self, pid, settings, llm, steer=None):
        super().__init__(pid, settings, llm, steer)
        self.hero = "the viewer"  # no recurring character; pick_title drops titles with the hero's name in them

    def prompt(self, name: str) -> str:
        if name in self.PROMPTS:
            return self.PROMPTS[name].replace("{moves}", ", ".join(MOVES))
        if name == "REVIEW_PROMPT":
            return C.REVIEW_PROMPT.replace("stick-figure\nscript", "3D-explainer script").replace(
                "(who, where, what goes wrong, how it ends)", "(what happens to the viewer, step by step)")
        return super().prompt(name)

    # ---------------------------------------------------------------- plan, topic, research
    def stage_plan(self):
        ch = self.s.channel
        recent = [v.get("pillar") for v in self.history["videos"] if v.get("pillar") in SERIES][-6:]
        last = lambda s: max((i for i, x in enumerate(recent) if x == s), default=-1)
        # rotate by weight: the series made least lately (for its weight), then the one made longest ago
        series = (self.steer.get("content_pillar") if self.steer.get("content_pillar") in SERIES
                  else min(SERIES, key=lambda s: ((recent.count(s) + 1) / SERIES_WEIGHT.get(s, 1.0), last(s),
                                                  random.random())))
        cfg = ch.get("story_format") or {}
        plan = {"content_pillar": series, "narration_voice": ch["voice"]["primary"],
                "narration_target_wpm": ch["voice"]["target_wpm"], "pause_style": "tight",
                "target_duration_range": list(cfg.get("duration_range") or DURATION),
                "storytelling_format": "explainer3d", "hook_type": "pov_question", "music_style": "tension_pulse",
                "subtitle_style": "phrase_based", "editing_style": "fast_cuts", "visual_approach": "ai_3d_render"}
        L.info(f"[{self.pid}] 3D explainer series: {series} (recent: {recent})")
        self.mark("plan", plan=plan)

    def stage_topic(self):
        plan = self.d["plan"]
        if self.steer.get("topic"):
            topic = {"topic": self.steer["topic"], "angle": self.steer.get("angle", ""), "pillar": plan["content_pillar"],
                     "hook_hi": self.steer.get("hook") or self.steer["topic"],
                     "search_queries": self.steer.get("search_queries") or [self.steer["topic"]], "steered": True}
            return self.mark("topic", topic=topic)
        avoid = [v.get("topic") for v in self.history["videos"]] + self.history.get("rejected", [])
        import json
        ask = self.prompt("TOPIC_PROMPT").format(pillar=plan["content_pillar"], pillar_desc=SERIES[plan["content_pillar"]],
                                                 avoid=json.dumps(avoid[-60:], ensure_ascii=False))
        r = self.llm.json(ask, temperature=0.9, purpose="comedy_topics")
        cands = [c for c in ((r.get("candidates") if isinstance(r, dict) else r) or []) if isinstance(c, dict) and c.get("topic") and c.get("search_queries")
                 and not C.risky(f"{c.get('topic', '')} {c.get('angle', '')}")
                 and not any(title_similarity(c["topic"], a or "") > 0.8 for a in avoid)]
        if not cands:
            raise RuntimeError("no topic candidates")
        score = lambda c: 1.4 * float(c.get("curious", 5)) + float(c.get("relatable", 5)) + float(c.get("researchable", 5))
        cands.sort(key=score, reverse=True)
        best = next((c for c in cands[:5] if not self._is_repeat(c) and researchable_any(c)), None)
        if best is None:
            raise TopicRejected("none of the proposed topics has research or an encyclopedia article")
        topic = {"topic": best["topic"], "angle": best.get("angle", ""), "hook_hi": best.get("hook_hi", ""),
                 "pillar": plan["content_pillar"], "search_queries": best["search_queries"][:3],
                 "sensitivity": "none", "score": round(score(best), 1)}
        L.info(f"[{self.pid}] 3D topic: {topic['topic']} ({topic['hook_hi']}) score {topic['score']}")
        self.mark("topic", topic=topic)

    def stage_research(self):
        from .evidence_validator import verify_bibliographic
        t = self.d["topic"]
        queries = (t.get("search_queries") or [t["topic"]])[:3]
        found = research.search(queries[:2], per_source=5, topic=t["topic"], context=t.get("angle", ""))
        terms = re.findall(r"[A-Za-z]{4,}", t["topic"])
        for q in queries[-1:] + [t["topic"]]:
            found += research.wikipedia(q, rows=1, chars=3000, focus=terms)
        good = [s for s in merge(found) if (s.kind or "") not in research.BAD_KINDS][:8]
        for s in good:
            verify_bibliographic(s)
        good = [s for s in good if s.bibliographic_verified]
        if not good:
            raise TopicRejected(f"no verifiable source found for '{t['topic']}'")
        self.mark("research", sources=[s.to_dict() for s in good], research_credibility=research.credibility(good))

    def _review(self, scenes: list[dict], lint: list[str] | None = None) -> dict:
        """The editor also gets the question the video promises to answer, and fails a script that opens with or
        answers a different question (coffee Short, 2026-12-10: "why does coffee wake you up" over a video about
        how the vending machine brews)."""
        q = ((getattr(self, "d", None) or {}).get("topic") or {}).get("hook_hi") or ""
        ed = super()._review(scenes, lint)
        if not q:
            return ed
        r = self.llm.json(QUESTION_CHECK.format(question=q, script="\n".join(
            f"{i}. {sc['narration']}" for i, sc in enumerate(scenes, 1))), temperature=0.1, purpose="comedy_review:question")
        if not (r.get("same_question") and r.get("answers_it")):
            why = str(r.get("problem") or "the script does not answer the video's question").strip()
            ed["passed"] = False
            ed["biggest_problem"] = f"off-question: {why}"
            ed["fixes"] = [f'The video must answer exactly this question: "{q}". {why} Scene 1 asks it (or makes a '
                           "shock/POV statement about it) and the facts answer it plainly."] + ed["fixes"]
        return ed

    def lint(self, scenes: list[dict]) -> list[str]:
        out = C.lint_script(scenes)
        for i, sc in enumerate(scenes, 1):
            hit = STAGE_WORDS.search(sc["narration"])
            if hit:
                out.append(f"Scene {i}: the narration describes the picture ('{hit.group(0)}'). The narrator only talks "
                           "to the viewer about what happens; camera, cutaways and 3D views belong in the shots.")
        if scenes and WEAK_HOOK.search(scenes[0]["narration"]):
            out.append("Scene 1: no 'Did you ever / Have you ever / Ever wondered' opener. Start with a shock statement, "
                       "a POV setup or a negation about the viewer.")
        return out

    def stage_script(self):
        super().stage_script()
        if "script" in self.d and self.d["script"].get("story_format") != "explainer3d":
            self.d["script"].update(story_format="explainer3d", hook_type="pov_question")
            self.mark("script")

    # ---------------------------------------------------------------- pictures
    def stage_storyboard(self):
        wpm = self.d["plan"]["narration_target_wpm"]
        scenes = []
        for i, sc in enumerate(self.d["script"]["scenes"]):
            voice, speed = C.voice_for({**sc, "speaker": "narrator"}, self.s.channel)
            shots = clean_shots(sc, i)
            scenes.append({"scene": sc["scene"], "narration": sc["narration"], "beat": sc["beat"], "visual_type": "illustration",
                           "template": "explainer3d", "spec": {"shots": shots}, "voice": voice, "speed": speed,
                           "sfx": sc.get("sfx"), "estimated_duration": round(C.words(sc["narration"]) / wpm * 60 + 0.4, 2),
                           "visual_description": " | ".join(s["image"] for s in shots), "subtitle_emphasis": []})
        # One question everywhere (coffee Short, 2026-12-10: the card, the hook and the body asked three different
        # things): a spoken question hook IS the on-screen title; otherwise the script's title question.
        hook = self.d["script"]["scenes"][0]["narration"].strip()
        title = (hook if hook.endswith("?") and len(hook) <= 60 else
                 self.d["script"].get("working_title") or self.d["topic"].get("hook_hi") or self.d["topic"]["topic"]).strip()
        self.mark("storyboard", storyboard={"scenes": scenes, "music_mood": "curious", "art_direction": "3d render",
                                            "title": title[:60]})

    def stage_assets(self):
        from . import illustrator
        look = B.look_for(self.pid, "phrase_based", [])
        board = self.d["storyboard"]
        shots = [sh for sc in board["scenes"] for sh in sc["spec"]["shots"]]
        art = ART.get(self.d["plan"]["content_pillar"], "")
        seed = illustrator.video_seed(self.pid)
        out = self.dir / "shots"
        if self.s.offline:
            paths = [(_placeholder(out / f"shot_{k:02d}.png", sh["image"], seed + k), "placeholder") for k, sh in enumerate(shots)]
        else:
            paths = illustrator.illustrate_all([sh["image"] for sh in shots], art, seed, out, style=STYLE_3D)
        got = [p for p, _ in paths if p]
        if len(got) < max(3, len(shots) // 2):
            raise RuntimeError(f"only {len(got)} of {len(shots)} pictures could be made: not publishing a half-empty video")
        last = got[0]
        for sh, (p, src) in zip(shots, paths):  # a missing picture repeats the previous one with a different move
            sh["path"], sh["source"] = str(p or last), src if p else "repeat"
            last = p or last
        check = None if self.s.offline else self._check_pictures(board, art, seed, out)
        assets = [AM.original(f"original:{self.pid}:shot{k}", "illustration",
                              f"AI-generated stylised 3D render (FLUX.1-schnell, Apache-2.0): {sh['image'][:120]}")
                  for k, sh in enumerate(shots, 1)]
        assets += [AM.original(f"original:{self.pid}:score", "music", "procedural tension-pulse score"),
                   AM.original(f"original:{self.pid}:sfx", "sfx", "synthesized sound effects")]
        self.mark("assets", storyboard=board, assets=[asdict(a) for a in assets], look=asdict(look),
                  picture_check=check)

    def _check_pictures(self, board: dict, art: str, seed: int, out: Path) -> dict | None:
        """Every picture must show what the narrator is saying at that moment. A weak picture is redrawn once from
        the checker's corrected description; if it is still wrong, the scene reuses its other, matching picture.
        A scene with no matching picture is flagged, and the Short is then uploaded private for review."""
        from . import illustrator
        llm = self.llm if hasattr(self.llm, "client") else None
        if llm is None:
            return None
        checked = redrawn = 0
        bad_scenes = []
        for i, sc in enumerate(board["scenes"]):
            for k, sh in enumerate(sc["spec"]["shots"]):
                if sh.get("source") == "repeat":
                    continue
                r = picture_score(llm, Path(sh["path"]), sc["narration"], sh["image"])
                if r is None:
                    return None if not checked else {"checked": checked, "redrawn": redrawn, "partial": True,
                                                     "mismatched_scenes": bad_scenes, "passed": not bad_scenes}
                checked += 1
                if r["score"] < MATCH_OK and r["better_prompt"]:
                    (p, src), = illustrator.illustrate_all([r["better_prompt"]], art, seed + 500 + 31 * i + k, out,
                                                           budget=150, use_horde=False, style=STYLE_3D)
                    if p:
                        r2 = picture_score(llm, Path(p), sc["narration"], r["better_prompt"])
                        if r2 and r2["score"] > r["score"]:
                            redrawn += 1
                            sh.update(path=str(p), source=src, image=r["better_prompt"])
                            r = r2
                sh["match"] = round(r["score"], 1)
                if r["score"] < MATCH_OK:
                    sh["match_problem"] = r["problem"]
                    L.warning(f"[{self.pid}] scene {sc['scene']} picture does not fit '{sc['narration'][:60]}': {r['problem']}")
            good = [sh for sh in sc["spec"]["shots"] if sh.get("match", 10) >= MATCH_OK]
            if not good:
                bad_scenes.append(sc["scene"])
                continue
            for sh in sc["spec"]["shots"]:  # never show a wrong picture when this scene has a right one
                if sh.get("match", 10) < MATCH_OK:
                    alt = good[0]
                    sh.update(path=alt["path"], source="repeat", match=alt.get("match"),
                              move=MOVES[(MOVES.index(alt["move"]) + 2) % len(MOVES)] if alt.get("move") in MOVES else sh["move"])
        L.info(f"[{self.pid}] picture check: {checked} checked, {redrawn} redrawn, mismatched scenes {bad_scenes or 'none'}")
        return {"checked": checked, "redrawn": redrawn, "mismatched_scenes": bad_scenes, "passed": not bad_scenes}

    # ---------------------------------------------------------------- sound
    MAX_SHOT = 3.0  # seconds: the US research's "visual change every 2-3 s"

    def _plan(self) -> list[list[tuple[float, dict]]]:
        """Per scene: [(start relative to the scene, shot)]. A scene longer than MAX_SHOT per picture gets extra
        cuts that reuse its render with a different camera move, so the picture changes at least every 3 s."""
        timing, nar = self.d["timing"], self.d["narration"]
        out = []
        for i, sc in enumerate(self.d["storyboard"]["scenes"]):
            end = timing[i + 1]["start"] if i + 1 < len(timing) else nar["duration"]
            dur, shots = end - timing[i]["start"], sc["spec"]["shots"]
            n = max(len(shots), math.ceil(dur / self.MAX_SHOT - 1e-6))
            row = []
            for k in range(n):
                sh = shots[k % len(shots)]
                if k >= len(shots):  # a reused render: other move, no repeated label
                    sh = {**sh, "move": MOVES[(MOVES.index(sh["move"]) + 3 + k) % len(MOVES)], "label": ""}
                row.append((dur * k / n, sh))
            out.append(row)
        return out

    def stage_audio(self):
        nar, board, timing = self.d["narration"], self.d["storyboard"], self.d["timing"]
        events = [{"kind": "pop", "at": 0.05, "gain": 0.7}]
        for i, (sc, tm, row) in enumerate(zip(board["scenes"], timing, self._plan())):
            for k, (c, _) in enumerate(row):
                if i or k:
                    events.append({"kind": "whoosh", "at": max(0.0, tm["start"] + c - 0.15), "gain": 0.35})
            if sc.get("sfx") in ("pop", "ding", "crash", "boing"):
                events.append({"kind": sc["sfx"], "at": tm["start"] + 0.2, "gain": 0.6})
        work = self.dir / "audio"
        seed = int(self.d["look"]["seed"])
        clean = AP.process_narration(Path(nar["path"]), work / "narration.wav")
        music = AP.write_stereo(work / "score.wav", AP.generate_score(nar["duration"], "tension_pulse", seed, "curious", 96))
        fx = AP.build_sfx_track(events, nar["duration"], work / "sfx.wav")
        final = AP.mix(clean, music, fx, work / "final_mix.wav", music_gain_db=-13.0)
        loud = AP.measure_loudness(final)
        self.mark("audio", audio={"final": str(final), "narration": str(clean), "music": str(music), "sfx": str(fx),
                                  "loudness": {k: v for k, v in loud.items() if not k.startswith("_")},
                                  "music_style": "tension_pulse",
                                  "music_source": "original procedural score (generated; no licence required)",
                                  "voice_music_margin_db": round(AP.music_to_voice_ratio(clean, -13.0), 1)})

    # ---------------------------------------------------------------- picture
    def stage_render(self):
        look = B.Look(**self.d["look"])
        board, timing, nar = self.d["storyboard"], self.d["timing"], self.d["narration"]
        fps = B.FPS
        total = int(round(nar["duration"] * fps))
        plan = [(tm["start"] + c, sh) for tm, row in zip(timing, self._plan()) for c, sh in row]
        starts, shots = [p[0] for p in plan], [p[1] for p in plan]
        bounds = [0] + [int(round(s * fps)) for s in starts[1:]] + [total]
        work = self.dir / "scenes"
        work.mkdir(exist_ok=True)
        clips = []
        accent = tuple(look.accent)
        for k, sh in enumerate(shots):
            nfr = max(1, bounds[k + 1] - bounds[k])
            out = work / f"shot_{k + 1:02d}.mp4"
            render_shot(Path(sh["path"]), nfr / fps, out, k, sh["move"], board.get("title", ""), sh.get("label", ""),
                        accent, flash=k > 0)
            clips.append(out)
        ends = [tm["start"] for tm in timing[1:]] + [nar["duration"]]
        for sc, tm, end, row in zip(board["scenes"], timing, ends, self._plan()):
            sc["duration"], sc["rendered"] = round(end - tm["start"], 3), True
            sc["cuts"] = len(row)  # picture changes inside the scene (QC's visual pace counts these)
        joined = scene_render.concat(clips, self.dir / "joined.mp4")
        vdur = float(video_editor.probe(joined)["format"]["duration"])
        if abs(vdur - nar["duration"]) > 0.25:
            raise RuntimeError(f"joined video is {vdur:.2f}s but narration is {nar['duration']:.2f}s")
        words_all = [(w[0], w[1], w[2]) for s_ in nar["sentences"] for w in s_["words"]]
        ass = subtitles.write_ass(self.dir / "subtitles.ass", words_all, look, set(), y_margin=520, max_words=3)
        srt = subtitles.write_srt(self.dir / "captions.srt", words_all)
        name = f"{self.pid}_{slug(self.d['topic']['topic'])}.mp4"
        final = video_editor.finalize(joined, Path(self.d["audio"]["final"]), ass, nar["duration"], self.dir / name)
        still = C.longest_still(final)
        if still > C.STILL_LIMIT:
            raise RuntimeError(f"the picture holds still for {still:.1f}s (limit {C.STILL_LIMIT}s)")
        thumb = self.dir / f"{self.pid}_thumbnail.jpg"
        video_editor._run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "0.6", "-i", str(final), "-frames:v", "1",
                           "-q:v", "3", str(thumb)])
        self.mark("render", longest_still_s=round(still, 2), video=str(final), subtitles=str(ass), captions=str(srt),
                  thumbnail=str(thumb), storyboard=board)

    # ---------------------------------------------------------------- metadata
    def stage_metadata(self):
        super().stage_metadata()
        meta = self.d["metadata"]
        tags = [t for t in meta["hashtags"] if t.lower() not in ("#facts",)]
        for h in ("#Shorts", "#3danimation", "#whatif" if self.d["plan"]["content_pillar"] == "what_if" else "#howitworks"):
            if h.lower() not in [t.lower() for t in tags]:
                tags.append(h)
        summary = meta["description"].split("\n")[0]
        credit = ("3D-style pictures made with AI (FLUX.1). Every fact is checked against published research or "
                  "Wikipedia. AI voice narration.")
        meta.update(hashtags=tags[:5], description="\n".join([summary, "", credit, " ".join(tags[:5])]))
        self.mark("metadata", metadata=meta)
