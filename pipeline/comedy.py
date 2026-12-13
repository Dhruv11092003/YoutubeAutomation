"""Hindi stick-figure channel "चिंटू का ज्ञान": interesting, relatable Shorts built on VERIFIED facts (owner, 2026-11-19:
interesting over comedic; humour only where natural) (a separate niche and audience
from the English channel; owner-approved 2026-11-18).

Flow (same research and fact-check as the English channel, then a curiosity story on top):
  topic   -> a surprising, India-relatable question that peer-reviewed research can answer
  research-> the shared research engine (English sources)
  script  -> 1) an English FACT CORE (2-5 plain facts, each from a source abstract) checked by the fact-checker
             2) a Hindi curiosity-story script whose factual lines may only say what a verified fact says
             3) a line-by-line meaning check (Hindi line vs English fact), then a hook/curiosity/rewatch rubric
  visuals -> original stick-figure animation (pipeline/stickman.py), playful score, comic sound effects
Jokes are exaggerated, obviously fictional situations around the facts; facts themselves are never exaggerated.
"""
from __future__ import annotations

import json
import random
import re
import subprocess
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import asset_manager as AM
from . import audio_processor as AP
from . import brand_system as B
from . import fact_checker, log, metadata, scene_render, stickman, story_objects as SO, subtitles, topic_history, video_editor
from .make_short import Production, TopicRejected, cut_sentences, slug
from .settings import ROOT
from .source_manager import Source, title_similarity

L = log.get(__name__)
HIST = ROOT / "data" / "hi" / "history.json"
HIST_EN = ROOT / "data" / "en_story" / "history.json"
STATS = ROOT / "data" / "channel_stats.json"
PILLARS = {
    "body_funny": "surprising things your own body does (hiccups, yawns, goosebumps, stomach growls, sneezes, brain freeze)",
    "agar_aisa_ho": "'what if' questions answered with real science (what if the Moon vanished, all ants disappeared, Earth spun faster)",
    "desi_science": "the science inside everyday Indian life (chai, spicy food, monsoon, mosquitoes, ceiling fans, crowded trains)",
    "food_science": "the chemistry and physics of food and cooking (why onions make you cry, why popcorn pops, why dough rises)",
    "sleep_brain": "brain glitches and perception (deja vu, optical illusions, memory quirks, why yawns spread)",
    "animal_facts": "surprising animal behaviour Indians see every day (crows, street dogs, cows, lizards, pigeons, mosquitoes)",
}
PILLARS_EN = {
    "body_funny": "the series 'Why does your body ___?' - how an everyday body reaction WORKS (goosebumps, wrinkly fingers in water, ears popping, hiccups, brain freeze), never health advice",
    "agar_aisa_ho": "the series 'What if ___ for 5 seconds?' answered with real physics (gravity switched off, Earth stopped spinning, all friction vanished, the Sun went dark)",
    "desi_science": "the hidden science of everyday things (coffee, hot showers, rain, fridges, microwaves, traffic)",
    "food_science": "the chemistry and physics of food and cooking (why onions make you cry, why popcorn pops, why bread rises)",
    "sleep_brain": "brain glitches and perception (deja vu, optical illusions, memory quirks, why yawns spread)",
    "animal_facts": "surprising behaviour of animals people see every day (crows, dogs, cats, squirrels, pigeons, bees)",
}
# YouTube monetization (2026): AI personas on health, legal, finance or politics are not monetizable, and "wellness
# remedies" count as health. These Shorts explain how things WORK; never what is good or bad for you.
RISKY = re.compile(r"\b(health\w*|wellness|remed\w*|cure\w*|treat(ment|s|ing)?|medic\w*|disease\w*|diet\w*|"
                   r"nutrition\w*|weight[- ]loss|immun\w*|cancer|diabet\w*|blood pressure|supplement\w*|vitamin\w*|"
                   r"detox\w*|doctor\w*|therap\w*|benefit\w*|sleep (better|tips?|hacks?)|insomnia|anxiety|depress\w*|"
                   r"invest\w*|money|loan\w*|tax(es)?|stock market|crypto\w*|legal|laws?|court|election\w*|politic\w*|"
                   r"government|religio\w*|caste|harmful|germs?|toxic\w*|poison\w*|healthy|unhealthy)\b", re.I)
SAFE_RULE = ("(e) monetization-safe: explain how something WORKS (biology, physics, chemistry, animal behaviour, "
             "engineering), never what is good or bad for you: no health advice, wellness, remedies, diet or "
             "nutrition benefits, sleep tips, medicine, money, law, politics or religion.")


def risky(text: str) -> bool:
    return bool(RISKY.search(text or ""))


FRIEND_VOICE = {"mummy": "female", "teacher": "female", "papa": "low", "doctor": "low", "dost": "male"}
BEATS = ["hook", "explanation", "example", "explanation", "example", "explanation", "example", "conclusion"]

TOPIC_PROMPT = """You plan a Hindi YouTube Shorts channel for India ("चिंटू का ज्ञान"): an original stick-figure
explainer where the hero ({hero}) runs into everyday situations that reveal a REAL, research-backed fact that makes
people say "अरे, सच में?". Audience: Indian teens and young adults. Goal: people watch to the end and rewatch.
Area for this video: {pillar} — {pillar_desc}.
Propose 8 topics. Each must be (a) genuinely surprising and visual, (b) relatable to everyday Indian life,
(c) answerable from peer-reviewed research (we only state what a paper's abstract says), (d) with a clear,
satisfying ANSWER (a cause, a "because"), never "scientists don't know yet".
(e) monetization-safe: explain how something WORKS (biology, physics, chemistry, animal behaviour, engineering),
never what is good or bad for you: no health advice, wellness, remedies, diet or nutrition benefits, sleep tips,
medicine, money, law, politics or religion.
Do NOT repeat any of these past or rejected topics: {avoid}
The hook is the viewer's OWN question about their body or day (e.g. "खुद को गुदगुदी करने पर हंसी क्यों नहीं
आती?"), never about the character.
Return JSON {{"candidates": [{{"topic": "<English, specific>", "hook_hi": "<the question in conversational Hindi,
Devanagari, max 8 words>", "angle": "<the surprising fact we expect>", "search_queries": ["<3 short English
academic search queries>"], "curious": <1-10>, "relatable": <1-10>, "researchable": <1-10>}}]}}"""

FACT_PROMPT = """Topic: {topic}. Expected angle: {angle}.
From the SOURCES below, write the FACT CORE for a short video: 2-5 plain English sentences. Every fact MUST
come from an abstract below: copy the exact supporting words from that abstract into "quote" (word for word), and
write "text" as a simple sentence that says no more than the quote. Never use your own knowledge: if the abstracts
do not answer the topic, return fewer facts (or none). No numbers, places or details missing from the quote; no
"always"/"proves". The first fact is the main surprising one.
SOURCES:
{sources}
Return JSON {{"central_fact": "<the main fact>", "facts": [{{"text": "<one sentence>", "quote": "<exact words from the
abstract>", "source_ids": ["S1"]}}]}}"""

SCRIPT_PROMPT = """Write a Hindi YouTube Short script ({lo}-{hi} seconds, about {wlo}-{whi} spoken words) for
"चिंटू का ज्ञान", an original stick-figure channel. Hero: {hero} (a curious stick man with one curl of hair and an
orange muffler).
Topic: {topic}
VERIFIED FACTS (the ONLY facts you may state; say them simply, never add numbers, details or stronger words):
{facts}
STORY OUTLINE (follow it beat by beat; it is the whole video):
{outline}
HOW TO WRITE IT (our Shorts lose viewers in the middle: average watch was only 25-55%, so every line must earn
its place; the best Shorts in this niche are 24-32 seconds):
- 6-8 scenes, each 4-12 spoken words, one picture per scene. Every scene moves the story forward from the previous
  one; a viewer must always know who, where and what is happening.
- Scene 1 is the HOOK, max 8 words: ask the viewer the question directly, about THEIR OWN life ("तुम्हें ... क्यों
  ...?" / "... पर ... क्यों होता है?"), while the picture shows {hero} in that moment. No greeting, no
  "क्या आप जानते हैं", no setup before the question.
- Scene 2 puts {hero} BY NAME into ONE concrete everyday moment where the question happens: where he is and what
  he is doing ("चिंटू बस पकड़ने के लिए भाग रहा था..."). Every later scene stays in that same moment, so the viewer
  always sees who, where and what. Never a character or setting that appears for the first time later.
- Ask the question ONCE (in scene 1). No filler lines such as "पर ऐसा क्यों?", "तो फिर?", "समझ नहीं आता",
  "चलो जानते हैं".
- Start answering by scene 3 at the latest (the first verified fact), never save the whole answer for the end.
- Spoken Hindustani exactly as young Indians talk with friends. Write EVERYTHING in Devanagari; NO English words in
  Latin letters. No technical or textbook words (e.g. हिप्पोकैम्पस, न्यूरॉन, कॉर्टेक्स, दीर्घकालिक, प्रभावित): explain
  it the way you would to a younger brother. A simple everyday comparison is fine if it is clearly a comparison.
- NEVER a scientific name, even if the fact contains one and even in Devanagari (no मेलार्ड, मेलानोइडिन,
  फैरिंगोटिम्पैनिक ट्यूब, एंजाइम, रिफ्लेक्स...): say what it DOES. A fact counts as said when its meaning is there
  ("गरम तेल में आटे की चीनी और प्रोटीन मिलकर भूरे और खुशबूदार हो जाते हैं", not "मेलार्ड रिएक्शन होता है").
- Say the answer ONCE, clearly, then move on; never repeat the same point in other words.
- Every verified fact appears once, said PLAINLY and completely in one scene (so a viewer could repeat it to a
  friend), in a scene whose "fact" is its id (F1, F2...). Never replace the fact with a different scientific idea,
  and never leave it half-said. Scenes without a fact are story beats or reactions, never a factual-sounding claim.
- The last scene is the outline's payoff: a statement that ties back to scene 1 (a callback or small twist), not a
  question, and it must FOLLOW FROM THE FACT: the hero uses what he just learned. Never an unearned happy ending
  that the facts do not cause (e.g. "और फिर वो एग्ज़ाम में पास हो गया", "सब ठीक हो गया"). Best: a last line that
  flows straight back into scene 1, so the Short loops. Light humour only where it is natural.
- Kind and safe: no insults to any religion, caste, region, gender or body; nothing adult; nothing dangerous
  anyone could copy; no medical advice.
Each scene picks its animation from these lists ONLY:
  action: {actions}
  expression: {expressions}
  props (0-2): {props}
  set: {sets}
  with (optional second character): {friends}
  camera: {cameras}
  sfx: {sfx}
  speaker: narrator (tells the story) | hero ({hero} speaks) | friend (the second character speaks)
  reaction: optional big text on screen at a reveal, max 3 Hindi words (e.g. "सच में?!", "भाई क्या?!") — 2-4 scenes
{visuals}
  place: where the scene happens, in ENGLISH, 4-10 words, concrete and visual (e.g. "small Indian kitchen at
  night with a steel stove", "sunny school playground with a mango tree", "crowded Mumbai local train"). It is
  painted as the background. Use 2-4 different places in the whole video and repeat the EXACT same words while
  the story stays in one place.
Return JSON {{"title_hi": "<short Hindi working title>", "scenes": [{{"narration": "", "speaker": "narrator",
 "fact": "F1 or null", "action": "", "expression": "", "props": [], "set": "", "with": null, "with_action": "",
 "with_expression": "", "reaction": "", "camera": "", "sfx": "", "objects": [], "hero_does": "", "zoom": null, "place": ""}}]}}"""

CHECK_PROMPT = """You check a Hindi Shorts script against its verified English facts.
FACTS:
{facts}
SCENES:
{scenes}
For every scene answer: if it has a fact id, does the Hindi line state that fact correctly WITHOUT adding numbers,
details or stronger claims? Saying the fact's MEANING in plain everyday words without its scientific name is
correct: never ask for the scientific or technical term. If it has no fact id, is it only a story beat or reaction (not something a viewer
would take as a real fact)? A simple everyday comparison that is clearly a comparison is fine. Also flag anything
unkind, unsafe or adult.
Return JSON {{"results": [{{"scene": <number>, "ok": true, "problem": ""}}]}}"""

REVIEW_PROMPT = """You are the strict head writer of a {language} Shorts channel for {audience}. Read this stick-figure
script the way a first-time viewer would hear it.
1. story_one_line: what happens, in one sentence (who, where, what goes wrong, how it ends). Empty if there is no story.
2. answer_one_line: the answer the video gives to its question. Empty if it gives none.
3. confusing_lines: numbers of scenes that are confusing, jargon, filler, contradictory, unnatural ("AI-sounding")
   or do not follow from the scene before.
Then score 1-5 (5 = people would share it; 3 = forgettable, AI-sounding; 1 = confusing):
hook (the first 2 seconds: the viewer's own question, asked at once; a slow setup scores 2), story (clear beginning,
middle and end with context), clarity (every line easy to follow), fact_kept (the real fact is said clearly, and
the first part of the answer comes by scene 3), relatable ({everyday}), ending (a payoff that ties back to the start
AND is caused by the fact; a lucky "and then he passed the exam" ending scores 2).
SCRIPT:
{script}
Return JSON {{"story_one_line": "", "answer_one_line": "", "confusing_lines": [], "scores": {{"hook": 0, "story": 0,
 "clarity": 0, "fact_kept": 0, "relatable": 0, "ending": 0}}, "biggest_problem": "", "fixes": ["<specific rewrite
 instruction>"]}}"""

STORY_PROMPT = """You plan one {language} YouTube Short (24-32 seconds) for {audience}. Hero: {hero}.
Topic and question: {topic}
VERIFIED FACTS (the only facts the video may state): {facts}
The answer in plain words: {answer}
Write 3 DIFFERENT story outlines. Each is a tiny real-life story a viewer instantly recognises from their own day:
- context: who, where, what is happening (one concrete everyday moment, e.g. "{hero} is studying at 2 AM for
  tomorrow's maths exam")
- problem: what goes wrong for the hero because of the thing the video explains
- question: the ONE question the video answers
- answer: the verified fact in everyday words (no technical terms; a clearly-marked everyday comparison is allowed)
- proof_moment: the hero sees or feels the answer in his own life
- payoff: the ending that ties back to the opening moment (a callback or small twist), never a question; the
  hero USES the answer, so the ending is caused by the fact (never "and then he passed the exam" luck)
Then pick the best one: the clearest story, the most satisfying answer and the strongest payoff.
Return JSON {{"outlines": [{{"context": "", "problem": "", "question": "", "answer": "", "proof_moment": "",
 "payoff": ""}}], "best": 0, "why": ""}}"""

ANSWER_PROMPT = """Question a Short asks: {question}
Verified facts: {facts}
Does at least one fact give a clear, satisfying ANSWER to the question (a cause, a "because"), and not just
"it exists" or "scientists do not know yet"?
Return JSON {{"answers": true, "answer_plain": "<the answer in one everyday sentence>", "strength": <1-5>}}"""

REVISE_PROMPT = """Improve this Hindi stick-figure Shorts script (interesting first, humour only where natural). Keep the same JSON format and the same verified facts
(never add a new fact, number or detail). Apply these fixes:
{fixes}
- Plain spoken words only: replace every scientific or technical name (in any script) with what it does.
VERIFIED FACTS:
{facts}
SCRIPT JSON:
{script}
Return the full improved JSON {{"title_hi": "", "scenes": [...]}}"""

META_PROMPT = """Write YouTube metadata for a Hindi stick-figure Short ("चिंटू का ज्ञान") for Indian viewers.
Script: \"\"\"{script}\"\"\"
Real fact behind it: {fact}
Rules: title in natural Hindi (Devanagari; common English words fine), max 55 characters, honest (no fake
promises), at most one emoji. The title is the plain QUESTION a viewer would ask about their own life (our best
Shorts: "खुद को गुदगुदी करने पर हंसी क्यों नहीं आती?", "पहाड़ों पर कान क्यों बंद हो जाते हैं?"). Do NOT put
{hero} or "रहस्य"/"कहानी" in the title: strangers do not know the character. Summary: 2 short Hindi sentences. Pinned comment: an interesting Hindi question that
invites replies. Tags: 12 search terms mixing Hindi and English (e.g. "hindi facts", "रोचक तथ्य").
Return JSON {{"title": "", "alt_titles": ["", ""], "summary": "", "hashtags": ["<2-3, English letters>"],
 "tags": [], "pinned_comment": ""}}"""


TOPIC_PROMPT_EN = """You plan an English YouTube Shorts series for a US audience ("The Hidden Mind" stick-figure
stories): an original stick-figure explainer where the hero ({hero}) runs into everyday situations that reveal a
REAL, research-backed fact that makes people say "wait, really?". Audience: US teens and young adults. Goal: people
watch to the end and rewatch.
Area for this video: {pillar} — {pillar_desc}.
Propose 8 topics. Each must be (a) genuinely surprising and visual, (b) something people see or do every day,
(c) answerable from peer-reviewed research (we only state what a paper's abstract says), (d) with a clear,
satisfying ANSWER (a cause, a "because"), never "scientists don't know yet".
(e) monetization-safe: explain how something WORKS (biology, physics, chemistry, animal behaviour, engineering),
never what is good or bad for you: no health advice, wellness, remedies, diet or nutrition benefits, sleep tips,
medicine, money, law, politics or religion.
Do NOT repeat any of these past or rejected topics: {avoid}
Return JSON {{"candidates": [{{"topic": "<specific>", "hook_hi": "<the question as the video opens with it, max 8
words>", "angle": "<the surprising fact we expect>", "search_queries": ["<3 short academic search queries>"],
"curious": <1-10>, "relatable": <1-10>, "researchable": <1-10>}}]}}"""

SCRIPT_PROMPT_EN = """Write an English YouTube Short script ({lo}-{hi} seconds, about {wlo}-{whi} spoken words) for
"The Hidden Mind" stick-figure stories. Hero: {hero} (a curious stick figure with one curl of hair and an orange
scarf).
Topic: {topic}
VERIFIED FACTS (the ONLY facts you may state; say them simply, never add numbers, details or stronger words):
{facts}
STORY OUTLINE (follow it beat by beat; it is the whole video):
{outline}
HOW TO WRITE IT (Shorts lose viewers in the middle, so every line must earn its place; the best Shorts in this
niche are 24-32 seconds):
- 6-8 scenes, each 4-12 spoken words, one picture per scene. Every scene moves the story forward from the previous
  one; a viewer must always know who, where and what is happening.
- Scene 1 is the HOOK, max 8 words: ask the viewer the question directly, about THEIR OWN body or day ("Why do
  your fingers wrinkle in water?"), while the picture shows {hero} in that moment. No greeting, no "Did you know",
  no setup before the question.
- Ask the question ONCE (in scene 1). No filler lines such as "But why?", "So what's going on?", "Let's find out".
- Start answering by scene 3 at the latest (the first verified fact), never save the whole answer for the end.
- Conversational American English. No jargon: explain it the way you would to a 12-year-old. A simple everyday
  comparison is fine if it is clearly a comparison.
- Every verified fact appears once, said PLAINLY and completely in one scene, in a scene whose "fact" is its id
  (F1, F2...). Never replace the fact with a different scientific idea, and never leave it half-said. Scenes without
  a fact are story beats or reactions, never a factual-sounding claim.
- The last scene is the outline's payoff: a statement that ties back to scene 1, not a question, and it must
  FOLLOW FROM THE FACT: the hero uses what he just learned. Never an unearned happy ending the facts do not cause
  ("and then he aced the test", "and everything was fine"). Best: a last line that flows straight back into scene
  1, so the Short loops.
- Kind and safe: no insults to any group; nothing adult; nothing dangerous anyone could copy; no medical advice.
Each scene picks its animation from these lists ONLY:
  action: {actions}
  expression: {expressions}
  props (0-2): {props}
  set: {sets}
  with (optional second character; mummy = mom, papa = dad, dost = friend): {friends}
  camera: {cameras}
  sfx: {sfx}
  speaker: narrator (tells the story) | hero ({hero} speaks) | friend (the second character speaks)
  reaction: optional big text on screen at a reveal, max 3 words (e.g. "WAIT, WHAT?!", "NO WAY") — 2-4 scenes
{visuals}
  place: where the scene happens, in ENGLISH, 4-10 words, concrete and visual (e.g. "small Indian kitchen at
  night with a steel stove", "sunny school playground with a mango tree", "crowded Mumbai local train"). It is
  painted as the background. Use 2-4 different places in the whole video and repeat the EXACT same words while
  the story stays in one place.
Return JSON {{"title_hi": "<short working title>", "scenes": [{{"narration": "", "speaker": "narrator",
 "fact": "F1 or null", "action": "", "expression": "", "props": [], "set": "", "with": null, "with_action": "",
 "with_expression": "", "reaction": "", "camera": "", "sfx": "", "objects": [], "hero_does": "", "zoom": null, "place": ""}}]}}"""

META_PROMPT_EN = """Write YouTube metadata for an English stick-figure Short from "The Hidden Mind" (US audience).
Script: \"\"\"{script}\"\"\"
Real fact behind it: {fact}
Rules: title max 55 characters, honest (no fake promises), no ALL CAPS words, at most one emoji. The title is
the plain QUESTION a viewer would ask about their own body or day (breakout Shorts in this niche: "Why Do Fingers
Get Wrinkly in Water?", "Why Do We Get Goosebumps?", "Why Your Eye Won't Stop Twitching"). Do NOT put {hero} in
the title (strangers do not know the character), and never a first-person "I" title. Summary: 2 short sentences. Pinned comment:
an interesting question that invites replies. Tags: 12 search terms.
Return JSON {{"title": "", "alt_titles": ["", ""], "summary": "", "hashtags": ["<2-3>"], "tags": [],
 "pinned_comment": ""}}"""


def english() -> bool:
    from . import lang
    return lang.is_english()


def hist_path() -> Path:
    return HIST_EN if english() else HIST


def pillars() -> dict:
    return PILLARS_EN if english() else PILLARS


def prompt(name: str) -> str:
    """The prompt for the current language (English story slot or the Hindi channel)."""
    if english():
        if name in ("TOPIC_PROMPT", "SCRIPT_PROMPT", "META_PROMPT"):
            return globals()[name + "_EN"]
        t = globals()[name]
        for a, b in (("Hindi Shorts channel for India (teens and young adults)", "Shorts channel for the US (teens and young adults)"),
                     ("Indian everyday\nlife", "everyday life"), ("Indian everyday life", "everyday life"),
                     ("a Hindi Shorts script", "an English Shorts script"), ("the Hindi line", "the English line"),
                     ("Hindi stick-figure", "English stick-figure")):
            t = t.replace(a, b)
        return t
    return globals()[name]


def story_cfg(channel: dict) -> dict:
    """Hero name and voices: the Hindi channel keeps them at the top level, the English story slot under story_format."""
    if english():
        return {"hero_name": "Milo", "voices": {}, **(channel.get("story_format") or {})}
    return {"hero_name": channel.get("hero_name") or "चिंटू", "voices": channel.get("voices", {})}


def researchable(cand: dict, need: int = 2) -> bool:
    """At least `need` relevant papers with real abstracts for this topic idea (searches are cached, so the research
    stage that follows does not repeat the work)."""
    from . import research
    try:
        found = research.search(list(cand.get("search_queries") or [cand["topic"]])[:2], per_source=3,
                                topic=cand["topic"], context=cand.get("angle", ""))
    except Exception as exc:
        L.warning(f"research check failed for {cand.get('topic', '')[:60]}: {str(exc)[:120]}")
        return False
    good = [s for s in found if (s.kind or "") not in research.BAD_KINDS and s.abstract and len(s.abstract) > 200]
    return len(good) >= need


def proven_hindi_topics(avoid: list[str], min_views: int = 300, n: int = 10) -> list[str]:
    """Topics whose Hindi Short did well (from data/channel_stats.json), best first, minus topics already made or
    rejected in English. Owner, 2026-12-01: the Hindi channel works and the English one does not, so the English
    stories start from topics viewers have already shown they want."""
    try:
        stats = json.loads(STATS.read_text(encoding="utf-8"))
    except Exception:
        return []
    # 2026-12-09: ranked by views x share watched, so a topic people watched to the end beats one they swiped
    views = {v["id"]: v.get("views", 0) * (0.5 + (v.get("avg_viewed_pct") or 50) / 100)
             for key, ch in stats.items() if key.endswith("_HI")
             for v in ch.get("videos", []) if v.get("privacy") == "public"}
    hist = topic_history.load(HIST)
    ranked = sorted(((views[v["youtube"]], v.get("topic", "")) for v in hist.get("videos", [])
                     if v.get("youtube") in views and v.get("topic")), reverse=True)
    out = []
    for vw, t in ranked:
        if vw >= min_views and not risky(t) and not any(title_similarity(t, a or "") > 0.7 for a in avoid) and t not in out:
            out.append(t)
    return out[:n]


def watch_seconds(hindi: bool, n: int = 12, min_views: int = 50) -> float | None:
    """Median seconds viewers actually watch, over the channel's last n public Shorts with enough views
    (data/channel_stats.json, refreshed daily by analytics.yml). None until there are 5 such videos."""
    try:
        stats = json.loads(STATS.read_text(encoding="utf-8"))
    except Exception:
        return None
    vids = [v for key, ch in stats.items() if key.endswith("_HI") == hindi for v in ch.get("videos", [])
            if v.get("privacy") == "public" and v.get("avg_view_seconds") and (v.get("views") or 0) >= min_views]
    secs = sorted(v["avg_view_seconds"] for v in sorted(vids, key=lambda v: v.get("published", ""), reverse=True)[:n])
    return float(secs[len(secs) // 2]) if len(secs) >= 5 else None


def fit_duration(base: list, watched: float | None) -> list:
    """Shorts are pushed when most viewers reach the end: make the video about watched/0.7 seconds long (so the
    average viewer sees ~70% of it), never shorter than 20 s or longer than the configured maximum."""
    lo, hi = base
    if not watched:
        return [lo, hi]
    top = int(min(hi, max(lo + 4, 20, round(watched / 0.7))))
    return [min(lo, top - 4), top]


def longest_still(video: Path, fps: int = 4, thr: float = 2.0) -> float:
    """Longest stretch (seconds) in which the picture barely changes. Viewers swipe a picture that holds still,
    so a finished video with a still stretch over STILL_LIMIT is not published (2026-12-09). Calibrated on a 72x128
    grey copy at 4 fps: new-style shots change by 2.7+ per step, a still picture under a slow 4% zoom by about 1."""
    w, h = 72, 128
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(video), "-vf", f"fps={fps},scale={w}:{h},format=gray",
                          "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    n = len(raw) // (w * h)
    frames = [raw[i * w * h:(i + 1) * w * h] for i in range(n)]
    run = best = 0
    for a, b in zip(frames, frames[1:]):
        diff = sum(abs(x - y) for x, y in zip(a, b)) / (w * h)
        run = run + 1 if diff < thr else 0
        best = max(best, run)
    return best / fps


STILL_LIMIT = 4.0


# Owner, 2026-12-07: the English channel is locked for 30 days to the two series small English channels are breaking
# out with right now ("Why does your body ___?" and "What if ___ for 5 seconds?"), alternating between them.
EN_SERIES = ("body_funny", "agar_aisa_ho")


def pillar_weights(hist: dict, recent: list[str]) -> dict:
    """More of what works: average public views per pillar (from data/channel_stats.json, refreshed daily by the
    analytics run) raise that pillar's chance; untried pillars keep a fair chance; the last pillar is skipped."""
    names = list(EN_SERIES) if english() else list(pillars())
    try:
        stats = json.loads(STATS.read_text(encoding="utf-8"))
    except Exception:
        stats = {}
    views = {v["id"]: v.get("views", 0) for ch in stats.values() for v in ch.get("videos", [])
             if v.get("privacy") == "public"}
    by = {}
    for v in hist.get("videos", []):
        if v.get("youtube") in views:
            by.setdefault(v.get("pillar"), []).append(views[v["youtube"]])
    avg = {p: sum(x) / len(x) for p, x in by.items() if x}
    top = max(avg.values(), default=0) or 1
    w = {p: (1.0 + 3.0 * avg[p] / top) if p in avg else 1.5 for p in names}
    for p in recent[-1:]:
        if p in w and len(w) > 1:
            w[p] = 0.0
    return w


def _sources_text(sources: list[Source]) -> str:
    return "\n".join(f"[S{i}] {s.short_cite}: {s.title}\nAbstract: {(s.abstract or '')[:1400]}"
                     for i, s in enumerate(sources, 1))


def _facts_text(facts: list[dict]) -> str:
    return "\n".join(f"F{i}: {f['text']}" for i, f in enumerate(facts, 1))


def words(text: str) -> int:
    return len(text.split())


# a script gets up to 4 rewrites from the editor's notes before the topic is dropped: rewrites cost a few LLM calls,
# a new topic costs fresh research, facts, story and script (2026-12-13: every topic was dropped after 2 rewrites)
REVISION_ROUNDS = 5


def history() -> dict:
    return topic_history.load(hist_path())


REJECT_BLOCK_DAYS = 7


def recently_rejected(topic: str, hist: dict, today=None) -> bool:
    """True when ``topic`` (or a near copy) was rejected in the last week. The model was told to avoid rejected
    topics, but still proposed 'Airplane toilet vacuum flush' again the same day (2026-12-12)."""
    from .source_manager import title_similarity
    today = today or datetime.now(timezone.utc).date()
    recent = [r["topic"] for r in hist.get("rejected_at", [])
              if isinstance(r, dict) and r.get("topic") and _days_since(r.get("at"), today) <= REJECT_BLOCK_DAYS]
    recent += [t for t in hist.get("rejected", [])[-10:] if isinstance(t, str)]  # older entries carry no date
    return any(title_similarity(topic, t) >= 0.75 for t in recent if t)


def _days_since(day: str | None, today) -> int:
    try:
        return (today - datetime.fromisoformat(str(day)).date()).days
    except ValueError:
        return 999


def posting_time_ist(channel: dict) -> str:
    tz = ZoneInfo("Asia/Kolkata")
    now = datetime.now(timezone.utc).astimezone(tz)
    for day in range(3):
        for s in channel.get("posting_times_ist", ["19:15"]):
            h, m = map(int, s.split(":"))
            cand = (now + timedelta(days=day)).replace(hour=h, minute=m, second=0, microsecond=0)
            if cand > now + timedelta(minutes=45):
                return cand.strftime("%A %b %d, %I:%M %p IST")
    return "19:15 IST"


DEFAULT_VOICES = {
    "hi": {"hero": "edge:hi-IN-MadhurNeural|+18Hz", "female": "edge:hi-IN-SwaraNeural", "low": "edge:hi-IN-MadhurNeural|-12Hz",
           "male": "edge:hi-IN-MadhurNeural|+6Hz"},
    "en": {"hero": "edge:en-US-GuyNeural|+14Hz", "female": "edge:en-US-AriaNeural", "low": "edge:en-US-ChristopherNeural",
           "male": "edge:en-US-EricNeural"},
}


def voice_for(scene: dict, channel: dict) -> tuple[str, float]:
    v = {**DEFAULT_VOICES["en" if english() else "hi"], **story_cfg(channel)["voices"]}
    if scene["speaker"] == "hero":
        return v["hero"], 1.06
    if scene["speaker"] == "friend" and scene.get("with"):
        return v[FRIEND_VOICE.get(scene["with"], "male")], 1.0
    return channel["voice"]["primary"], 1.0


def clean_script(raw: dict, n_facts: int) -> list[dict]:
    scenes = []
    for i, sc in enumerate(raw.get("scenes") or []):
        text = re.sub(r"\s+", " ", str(sc.get("narration") or "")).strip()
        if not re.search(r"\w", text):  # empty or punctuation-only: nothing to narrate
            continue
        spec = stickman.clean_scene(sc, len(scenes))
        if spec.get("with") == "doctor":  # no AI "doctor" persona (YouTube: AI personas on health topics)
            spec["with"] = "teacher"
        if spec.get("set") == "hospital":
            spec["set"] = "school"
        fact = str(sc.get("fact") or "").strip().upper()
        fact = fact if re.fullmatch(r"F\d+", fact) and 1 <= int(fact[1:]) <= n_facts else None
        sfx = sc.get("sfx") if sc.get("sfx") in AP.COMIC or sc.get("sfx") in ("whoosh", "hit") else None
        place = re.sub(r"\s+", " ", str(sc.get("place") or "")).strip()[:90]
        extra = {"shots": sc["shots"]} if isinstance(sc.get("shots"), list) else {}  # 3D explainer pictures
        scenes.append({**spec, "narration": text, "fact": fact, "sfx": sfx, "place": place, **extra})
    return scenes


JARGON_HI = ("हिप्पोकैम्पस", "हिप्पोकैंपस", "कॉर्टेक्स", "न्यूरॉन", "रिसेप्टर", "मेटाबॉलिज़्म", "दीर्घकालिक", "प्रभावित",
             "संरचना", "प्रक्रिया", "अनुसंधान", "उत्तेजना", "तंत्रिका",
             # science names that reached viewers anyway (Dec 2026)
             "मेलार्ड", "मैलार्ड", "मेलानोइड", "मेलानॉइड", "फैरिंगो", "फेरिंगो", "यूस्टेशियन", "रिफ्लेक्स", "एंजाइम",
             "रिएक्शन", "न्यूरोट्रांसमीटर", "डोपामाइन", "सेरोटोनिन")
FILLER_HI = ("पर ऐसा क्यों", "तो फिर", "समझ नहीं आता", "चलो जानते हैं", "जानते हैं क्यों")
FILLER_EN = ("but why", "let's find out", "so what's going on", "here's why")
UNEARNED_HI = ("पास हो गया", "पास हो गई", "सब ठीक हो गया", "टॉप कर", "जीत गया", "हमेशा खुश")
UNEARNED_EN = ("passed the exam", "passed the test", "aced the", "everything was fine", "lived happily", "won the")


def lint_script(scenes: list[dict]) -> list[str]:
    """Mechanical checks that catch what made earlier Hindi Shorts feel like AI slop (2026-11-21)."""
    out = []
    texts = [sc["narration"] for sc in scenes]
    if not 6 <= len(scenes) <= 9:
        out.append(f"Use 6-8 scenes (now {len(scenes)}).")
    if texts and len(texts[0].split()) > 10:
        out.append("Scene 1 (the hook) must be at most 8 words: the viewer's question, nothing before it.")
    if not english() and len(texts) >= 3 and not any("चिंटू" in t for t in texts[:2]):
        out.append("Scene 2 must put चिंटू (by name) in one concrete moment: where he is and what he is doing; "
                   "the story stays in that moment.")
    if len(texts) >= 4 and not any(sc.get("fact") for sc in scenes[:3]) and any(sc.get("fact") for sc in scenes):
        out.append("Give the first verified fact by scene 3; viewers leave if the answer is held back.")
    unearned = UNEARNED_EN if english() else UNEARNED_HI
    if texts and any(u in texts[-1].lower() for u in unearned):
        out.append("The last scene is an unearned happy ending; end with the hero USING the fact (or loop to scene 1).")
    for i, t in enumerate(texts, 1):
        if not english():
            latin = re.findall(r"[A-Za-z]{2,}", t)
            if latin:
                out.append(f"Scene {i}: write everything in Devanagari, no English words ({', '.join(latin[:3])}).")
            jar = [j for j in JARGON_HI if j in t]
            if jar:
                out.append(f"Scene {i}: replace the textbook/technical word(s) {jar} with everyday words.")
        if len(t.split()) > 14:  # a long line holds one static picture for 5+ s, where viewers swipe away
            out.append(f"Scene {i}: too long ({len(t.split())} words); split it so no picture stays up over ~4 seconds.")
        if i > 1 and len(t.split()) < 5 and not scenes[i - 1].get("reaction"):
            out.append(f"Scene {i}: too thin; make it move the story (who does what).")
    low = [t.lower() for t in texts]
    filler = FILLER_EN if english() else FILLER_HI
    hits = [i for i, t in enumerate(low, 1) if any(f in t for f in filler)]
    if hits:
        out.append(f"Scenes {hits}: remove filler questions/lines; ask the question once and keep the story moving.")
    questions = [i for i, t in enumerate(texts, 1) if t.rstrip().endswith("?")]
    if len(questions) > 2:
        out.append(f"Too many questions (scenes {questions}); ask the real question once.")
    if texts and texts[-1].rstrip().endswith("?"):
        out.append("The last scene must be a payoff statement that ties back to scene 1, not a question.")
    return out


TITLE_AVOID_HI = ("रहस्य", "कहानी")
# tags that describe our own planning, not what a viewer searches (seen on live videos 2026-12-06: "US audience",
# "The Hidden Mind" after the channel was renamed)
TAG_JUNK = ("audience", "the hidden mind", "stick figure animation", "shorts")


def clean_tags(tags: list) -> list[str]:
    return [str(t).strip() for t in tags if str(t).strip() and not any(j in str(t).lower() for j in TAG_JUNK)]


def pick_title(cands: list, hero: str, script: dict) -> str:
    """The first candidate title without the hero's name (2026-12-06: strangers do not know चिंटू/Milo; on the Hindi
    channel plain viewer questions such as "खुद को गुदगुदी करने पर हंसी क्यों नहीं आती?" got the most views, and
    "चिंटू का बासी सेब रहस्य" style titles the fewest). Falls back to the hook question, then the first candidate."""
    clean = [re.sub(r"\s+", " ", str(c)).strip()[:90] for c in cands if c and str(c).strip()]
    bad = lambda t: hero.lower() in t.lower() or (not english() and any(w in t for w in TITLE_AVOID_HI))
    for t in clean:
        if not bad(t):
            return t
    hook = re.sub(r"\s+", " ", str(script.get("hook") or "")).strip()
    if hook.endswith("?") and not bad(hook) and len(hook) <= 70:
        return hook
    return (clean or [script.get("working_title") or script.get("topic", "")])[0]


class ComedyProduction(Production):
    """Same production machinery (stages, checkpoints, QC, monetization guard, Drive, private upload) with the
    comedy channel's own topics, script, visuals, sound and history."""

    def __init__(self, pid, settings, llm, steer=None):
        super().__init__(pid, settings, llm, steer)
        self.history = history()
        self.hero = story_cfg(settings.channel)["hero_name"]

    def prompt(self, name: str) -> str:
        """The prompt this production uses (a subclass, e.g. the English 3D explainer, brings its own)."""
        return globals()[name] if name in ("REVIEW_PROMPT", "STORY_PROMPT") else prompt(name)

    # ---------------------------------------------------------------- plan & topic
    def stage_plan(self):
        ch = self.s.channel
        hist = self.history["videos"]
        w = pillar_weights(self.history, [v.get("pillar") for v in hist])
        pillar = (self.steer.get("content_pillar") if self.steer.get("content_pillar") in pillars()
                  else random.choices(list(w), weights=[max(x, 0.0) for x in w.values()])[0])
        L.info(f"[{self.pid}] pillar weights {({k: round(x, 2) for k, x in w.items()})} -> {pillar}")
        plan = {"content_pillar": pillar, "narration_voice": ch["voice"]["primary"],
                "narration_target_wpm": ch["voice"]["target_wpm"], "pause_style": "tight",  # no dead air: pauses kill Shorts retention
                "target_duration_range": fit_duration(list(story_cfg(ch).get("duration_range") or ch["production"]["duration_range"]),
                                                      watch_seconds(not english())),
                "storytelling_format": "stickman_comedy",
                "hook_type": "comic_question", "music_style": "playful", "subtitle_style": "phrase_based",
                "editing_style": "comic_cuts", "visual_approach": "original_animation"}
        L.info(f"[{self.pid}] length target {plan['target_duration_range']} s (from how long viewers actually watch)")
        self.mark("plan", plan=plan)

    def stage_topic(self):
        plan = self.d["plan"]
        if self.steer.get("topic"):
            topic = {"topic": self.steer["topic"], "angle": self.steer.get("angle", ""), "pillar": plan["content_pillar"],
                     "search_queries": self.steer.get("search_queries") or [self.steer["topic"]], "steered": True}
            return self.mark("topic", topic=topic)
        avoid = [v.get("topic") for v in self.history["videos"]] + self.history.get("rejected", [])
        ask = self.prompt("TOPIC_PROMPT").format(hero=self.hero, pillar=plan["content_pillar"],
                                            pillar_desc=pillars()[plan["content_pillar"]],
                                            avoid=json.dumps(avoid[-60:], ensure_ascii=False))
        proven = proven_hindi_topics(avoid) if english() else []
        if not english():
            winners = proven_hindi_topics([], min_views=600, n=8)
            if winners:
                ask += ("\nWHAT WORKS ON THIS CHANNEL: these got the most views. Do NOT repeat them; propose NEW topics "
                        "of the same kind (a question about the viewer's own body or everyday moment, answered in "
                        "one surprising sentence): " + json.dumps(winners, ensure_ascii=False))
        if proven:
            L.info(f"[{self.pid}] English topics from proven Hindi winners: {proven[:5]}")
            ask += ("\nPROVEN TOPICS: each of these already did very well with viewers. Propose candidates ONLY from "
                    "this list (adapt each for a US audience; keep the same science): " + json.dumps(proven))
        r = self.llm.json(ask, temperature=0.9, purpose="comedy_topics")
        cands = [c for c in ((r.get("candidates") if isinstance(r, dict) else r) or []) if isinstance(c, dict) and c.get("topic") and c.get("search_queries")
                 and not risky(f"{c.get('topic', '')} {c.get('angle', '')}")
                 and not any(title_similarity(c["topic"], a or "") > 0.8 for a in avoid)]
        if not cands:
            raise RuntimeError("no comedy topic candidates")
        score = lambda c: 1.2 * float(c.get("curious", c.get("funny", 5))) + float(c.get("relatable", 5)) + 1.5 * float(c.get("researchable", 5))
        cands.sort(key=score, reverse=True)
        best = None
        for c in cands[:5]:  # check that research exists BEFORE choosing (an unresearchable topic wasted a whole try)
            if self._is_repeat(c):
                continue
            if researchable(c):
                best = c
                break
            L.info(f"[{self.pid}] skipped topic (no papers with abstracts): {c['topic'][:90]}")
        if best is None:
            from .make_short import TopicRejected
            raise TopicRejected("none of the proposed topics has research with abstracts")
        topic = {"topic": best["topic"], "angle": best.get("angle", ""), "hook_hi": best.get("hook_hi", ""),
                 "pillar": plan["content_pillar"], "search_queries": best["search_queries"][:3],
                 "sensitivity": "none", "score": round(score(best), 1)}
        L.info(f"[{self.pid}] comedy topic: {topic['topic']} ({topic['hook_hi']}) score {topic['score']}")
        self.mark("topic", topic=topic)

    def _is_repeat(self, cand: dict) -> bool:
        """A topic too close in meaning to an earlier video (Dec 11: the doorway-effect topic was made again, 0.95
        similar to a Nov 22 Short, and the repeat was only caught after the whole video was made)."""
        if recently_rejected(cand.get("topic", ""), self.history):
            L.info(f"[{self.pid}] skipped topic (rejected in the last {REJECT_BLOCK_DAYS} days): {cand['topic'][:90]}")
            return True
        try:
            rep = topic_history.similarity_report({"production_id": self.pid, "topic": cand["topic"],
                                                   "angle": cand.get("angle", "")}, self.history,
                                                  self.llm if hasattr(self.llm, "client") else None)
        except Exception as exc:  # the final originality check still runs
            L.warning(f"[{self.pid}] topic repeat check unavailable: {str(exc)[:120]}")
            return False
        dup = [d for d in rep["duplicates"] if d.startswith("topic")]
        if dup:
            L.info(f"[{self.pid}] skipped topic (repeat: {dup[0]}): {cand['topic'][:90]}")
        return bool(dup)

    def _next_topic(self, reason: str) -> bool:
        attempts = self.state.setdefault("topic_attempts", [])
        attempts.append({"topic": self.d.get("topic", {}).get("topic"), "reason": reason[:500]})
        if not self.d.get("topic", {}).get("steered") and self.d.get("topic", {}).get("topic"):
            # remembered with the date (also the last attempt), so the topic is not proposed again for a week
            h = history()
            name = self.d["topic"]["topic"]
            h.setdefault("rejected", []).append(name)
            h.setdefault("rejected_at", []).append({"topic": name, "at": datetime.now(timezone.utc).date().isoformat()})
            h["rejected_at"] = h["rejected_at"][-200:]
            topic_history.save(h, hist_path())
            self.history = h
        if self.d.get("topic", {}).get("steered") or len(attempts) >= self.s.channel["production"].get("max_topic_attempts", 3):
            return False
        self.state["done"] = [st for st in self.state["done"] if st == "plan"]
        for k in ("topic", "sources", "research_credibility", "script", "fact", "editorial", "script_attempts"):
            self.d.pop(k, None)
        self.save()
        L.warning(f"[{self.pid}] topic rejected ({reason[:160]}); trying the next topic ({len(attempts) + 1})")
        return True

    # ---------------------------------------------------------------- facts + Hindi comedy script
    def _fact_core(self, topic: dict, sources: list[Source]):
        from .evidence_validator import quote_in_text
        usable = [x for x in sources if x.abstract and len(x.abstract) > 200]
        if not usable:
            raise TopicRejected("no source with an abstract to take facts from")
        by_id = {f"S{i}": x for i, x in enumerate(usable, 1)}
        by_id.update({x.id: x for x in usable})
        r = self.llm.json(FACT_PROMPT.format(topic=topic["topic"], angle=topic.get("angle", ""),
                                             sources=_sources_text(usable)), temperature=0.2, purpose="comedy_facts")
        facts = []
        for f in r.get("facts", [])[:6]:
            ids = [str(i).strip("[] ").upper() if str(i).strip("[] ").upper().startswith("S") else str(i).strip()
                   for i in (f.get("source_ids") or [])]
            srcs = [by_id[i] for i in ids if i in by_id]
            # mechanical gate before any model judgement: the quote must really be in a cited abstract
            hit = [x for x in srcs if f.get("quote") and quote_in_text(f["quote"], x.abstract)]
            if f.get("text") and hit:
                facts.append({**f, "source_ids": [x.id for x in hit]})
            else:
                L.info(f"[{self.pid}] fact dropped (quote not in its abstract): {str(f.get('text'))[:120]}")
        if not facts:
            raise TopicRejected("no fact could be quoted from the abstracts")
        core = {"scenes": [{"scene": i, "narration": f["text"].strip()} for i, f in enumerate(facts, 1)],
                "claims": [{"text": f["text"].strip(), "source_ids": f.get("source_ids", [])} for f in facts],
                "central_claim": r.get("central_fact") or facts[0]["text"]}
        fact = fact_checker.check_script(core, usable, self.llm, topic["topic"])
        for _ in range(3):
            if fact.verdict == "pass":
                break
            # keep only what verified (a failed central fact is replaced by the first verified one)
            good = [c.claim for c in fact.checks if c.status == "supported"]
            bad = [c.claim for c in fact.checks if c.status != "supported"]
            draft, removed = cut_sentences(core, bad)
            if not removed or not draft["scenes"] or not good:  # one verified fact is enough for a Short
                break
            draft["central_claim"] = good[0]
            again = fact_checker.check_script(draft, fact.sources, self.llm, topic["topic"])
            L.info(f"[{self.pid}] fact core: removed {removed} unverified fact(s); now {again.verdict}")
            core, fact = draft, again
        if fact.verdict != "pass":
            for c in fact.checks:
                L.warning(f"[{self.pid}] fact {c.status}: {c.claim[:150]} | {'; '.join(c.problems)[:200]}")
            raise TopicRejected(f"the facts did not verify ({fact.verdict}): {fact.notes[:2]}")
        return [{"text": sc["narration"]} for sc in core["scenes"]], fact

    def _check_lines(self, scenes: list[dict], facts: list[dict]) -> list[dict]:
        txt = "\n".join(f"{i}. [{sc['fact'] or 'story'}] {sc['narration']}" for i, sc in enumerate(scenes, 1))
        r = self.llm.json(self.prompt("CHECK_PROMPT").format(facts=_facts_text(facts), scenes=txt), temperature=0.0,
                          purpose="comedy_check")
        return [x for x in r.get("results", []) if not x.get("ok", True)]

    def lint(self, scenes: list[dict]) -> list[str]:
        """Mechanical script checks (a format may add its own)."""
        return lint_script(scenes)

    def _review(self, scenes: list[dict], lint: list[str] | None = None) -> dict:
        txt = "\n".join(f"{i}. ({sc['speaker']}, {sc['action']}) {sc['narration']}" + (f"  [screen: {sc['reaction']}]"
                        if sc["reaction"] else "") for i, sc in enumerate(scenes, 1))
        lang_args = (dict(language="English", audience="the US (teens and young adults)", everyday="everyday life")
                     if english() else
                     dict(language="Hindi", audience="India (teens and young adults)", everyday="Indian everyday life"))
        r = self.llm.json(self.prompt("REVIEW_PROMPT").format(script=txt, **lang_args), temperature=0.2, purpose="comedy_review")
        sc_ = {k: float(v) for k, v in (r.get("scores") or {}).items() if isinstance(v, (int, float))}
        avg = sum(sc_.values()) / len(sc_) if sc_ else 0.0
        confusing = [c for c in (r.get("confusing_lines") or []) if str(c).strip()]
        lint = lint or []
        # Owner, 2026-11-21: only clearly good scripts may go public on their own. Owner, 2026-12-12: the bar is set per
        # channel ("editorial_bar" in its config): Hindi 3.5, because Shorts the strict 4.2 bar failed got as many views
        # as the ones it passed (median 356 vs 396); facts, safety, originality and lint stay hard checks.
        bar = (getattr(getattr(self, "s", None), "channel", None) or {}).get("editorial_bar", {})
        min_avg, min_one = float(bar.get("min_average", 4.2)), float(bar.get("min_score", 4))
        low = [k for k, v in sc_.items() if v < min_one]
        passed = (len(sc_) >= 6 and avg >= min_avg and not low and len(confusing) <= int(bar.get("max_confusing", 0))
                  and (not lint or not bar.get("lint_blocks", True))
                  and bool(str(r.get("story_one_line", "")).strip()) and bool(str(r.get("answer_one_line", "")).strip()))
        fixes = list(r.get("fixes") or [])[:5] + lint
        if confusing:
            fixes.append(f"Rewrite the confusing scenes {confusing} so each one follows clearly from the one before.")
        return {"passed": passed, "rubric": sc_, "average": round(avg, 2), "low": low, "confusing": confusing,
                "story_one_line": r.get("story_one_line", ""), "answer_one_line": r.get("answer_one_line", ""),
                "lint": lint, "biggest_problem": r.get("biggest_problem", "") or ("; ".join(lint[:2]) if lint else ""),
                "fixes": fixes, "editorial_score": round(avg / 5 * 100, 1)}

    def _answer(self, topic: dict, facts: list[dict]) -> str:
        q = topic.get("hook_hi") or topic["topic"]
        r = self.llm.json(ANSWER_PROMPT.format(question=f"{q} ({topic['topic']})", facts=_facts_text(facts)),
                          temperature=0.0, purpose="comedy_answer")
        if not r.get("answers") or float(r.get("strength", 0) or 0) < 4:
            raise TopicRejected(f"the verified facts do not give a satisfying answer to the question "
                                f"(strength {r.get('strength')}): {str(r.get('answer_plain'))[:120]}")
        return str(r.get("answer_plain", ""))

    def _outline(self, topic: dict, facts: list[dict], answer: str) -> dict:
        lang_args = (dict(language="English", audience="the US (teens and young adults)") if english() else
                     dict(language="Hindi", audience="India (teens and young adults)"))
        r = self.llm.json(self.prompt("STORY_PROMPT").format(hero=self.hero, topic=f"{topic['topic']} ({topic.get('hook_hi', '')})",
                                              facts=_facts_text(facts), answer=answer, **lang_args),
                          temperature=0.8, purpose="comedy_story")
        outs = [o for o in (r.get("outlines") or []) if isinstance(o, dict) and o.get("context")]
        if not outs:
            raise TopicRejected("no story outline could be written for this topic")
        try:
            best = outs[int(r.get("best", 0))]
        except (ValueError, IndexError, TypeError):
            best = outs[0]
        L.info(f"[{self.pid}] story: {str(best.get('context'))[:120]} -> {str(best.get('payoff'))[:100]}")
        return best

    def stage_script(self):
        from .llm import StrongModelUnavailable
        from .make_short import Postponed
        try:
            return self._write_script()
        except StrongModelUnavailable as exc:
            raise Postponed(str(exc)) from exc

    def _write_script(self):
        plan, topic, sources = self.d["plan"], self.d["topic"], self._sources()
        facts, fact = self._fact_core(topic, sources)
        answer = self._answer(topic, facts)
        outline = self._outline(topic, facts, answer)
        lo, hi = plan["target_duration_range"]
        wpm = plan["narration_target_wpm"]
        args = dict(lo=lo, hi=hi, wlo=int(lo * wpm / 60), whi=int(hi * wpm / 60 * 0.9), hero=self.hero,
                    topic=f"{topic['topic']} (hook idea: {topic.get('hook_hi', '')})", facts=_facts_text(facts),
                    outline="\n".join(f"- {k}: {v}" for k, v in outline.items() if k in (
                        "context", "problem", "question", "answer", "proof_moment", "payoff")),
                    actions=", ".join(stickman.ACTIONS), expressions=", ".join(stickman.EXPRESSIONS),
                    props=", ".join(stickman.PROPS), sets=", ".join(x for x in stickman.SETS if x != "hospital"), friends=", ".join(f for f in stickman.FRIENDS if f != "doctor"),
                    cameras=", ".join(stickman.CAMERAS), sfx=", ".join(list(AP.COMIC) + ["whoosh"]),
                    visuals=SO.PROMPT_GUIDE)
        raw = self.llm.json(self.prompt("SCRIPT_PROMPT").format(**args), temperature=0.85, purpose="comedy_script")
        scenes = clean_script(raw, len(facts))
        attempts, best = [], None
        rounds = REVISION_ROUNDS
        for rnd in range(rounds):
            problems = self._check_lines(scenes, facts)
            ed = self._review(scenes, self.lint(scenes))
            attempts.append({"round": rnd, "line_problems": problems, "editorial": ed["average"], "passed": ed["passed"]})
            # keep the best version so far: a rewrite can make a script worse (2026-12-13)
            rank = (ed["passed"] and not problems, -len(problems), ed["average"])
            if best is None or rank > best[0]:
                best = (rank, raw, scenes, problems, ed)
            fixes = [f"Scene {p.get('scene')}: {p.get('problem')}" for p in problems] + ([] if ed["passed"] else ed["fixes"])
            n_words = words(" ".join(sc["narration"] for sc in scenes))
            if n_words > args["whi"] / 0.9:  # longer than the Short can hold (QC fails it)
                fixes.append(f"The script has {n_words} words; cut it to at most {args['whi']} words. Remove the "
                             "least important words and lines, keep every verified fact and the hook.")
            if not fixes or rnd == rounds - 1:
                break
            new = self.llm.json(self.prompt("REVISE_PROMPT").format(fixes="\n".join(f"- {f}" for f in fixes + [
                                    "Keep following this story outline: " + json.dumps(outline, ensure_ascii=False)]),
                                facts=_facts_text(facts),
                                                     script=json.dumps({"title_hi": raw.get("title_hi"), "scenes": scenes},
                                                                       ensure_ascii=False)),
                                temperature=0.6, purpose="comedy_revise")
            cand = clean_script(new, len(facts))
            if len(cand) >= 6:
                raw, scenes = new, cand
        _, raw, scenes, problems, ed = best
        if problems:  # lines that still misstate a fact are removed; never published wrong
            drop = {int(p.get("scene", 0)) for p in problems}
            kept = [sc for i, sc in enumerate(scenes, 1) if i not in drop]
            if len(kept) < 5 or not any(sc["fact"] for sc in kept):  # a cut may leave 5 scenes
                raise TopicRejected(f"the script kept misstating the facts: {problems[:2]}")
            L.warning(f"[{self.pid}] removed {len(drop)} line(s) that misstated a fact")
            scenes = kept
        if len(scenes) < (5 if problems else 6):  # 6 when written; 5 is fine after removing a wrong line
            raise TopicRejected("the script came out too short")
        for i, sc in enumerate(scenes, 1):
            sc["scene"] = i
            sc["beat"] = "hook" if i == 1 else "conclusion" if i == len(scenes) else BEATS[min(i - 1, len(BEATS) - 2)]
        text = " ".join(sc["narration"] for sc in scenes)
        ed["similarity"] = topic_history.similarity_report(
            {"production_id": self.pid, "topic": topic["topic"], "angle": topic.get("angle", ""), "hook": scenes[0]["narration"],
             "script": text, "conclusion": scenes[-1]["narration"], "examples": []}, self.history,
            self.llm if hasattr(self.llm, "client") else None)
        script = {"production_id": self.pid, "topic": topic["topic"], "angle": topic.get("angle", ""),
                  "pillar": topic["pillar"], "sensitivity": "none", "working_title": raw.get("title_hi") or topic["topic"],
                  "hook": scenes[0]["narration"], "hook_type": "comic_question", "story_format": "stickman_comedy",
                  "structure": [sc["beat"] for sc in scenes], "scenes": scenes, "facts": facts,
                  "claims": [{"text": f["text"]} for f in facts], "central_claim": fact.central_claim,
                  "word_count": words(text), "examples": [], "editor_note": ed.get("biggest_problem", "")}
        script["outline"] = outline
        script["answer"] = answer
        if not ed["passed"] and (getattr(getattr(self, "s", None), "channel", None) or {}).get("reject_before_render", True):
            # Owner, 2026-12-12: no Actions minutes on pictures and rendering for a script that cannot be published
            from .make_short import TopicRejected
            raise TopicRejected(f"script below the editorial bar after revisions (best {ed.get('average')}): "
                                f"{ed.get('biggest_problem', '')[:200]}")
        self.mark("script", script=script, fact=fact.to_dict(), editorial=ed, script_attempts=attempts,
                  sources=[s.to_dict() for s in fact.sources])

    # ---------------------------------------------------------------- visuals & sound
    def stage_storyboard(self):
        wpm = self.d["plan"]["narration_target_wpm"]
        scenes = []
        for sc in self.d["script"]["scenes"]:
            voice, speed = voice_for(sc, self.s.channel)
            spec = {k: sc[k] for k in ("action", "expression", "props", "set", "camera", "reaction", "with", "with_action",
                                       "with_expression", "speaker")}
            spec.update(SO.fill_objects(sc))
            spec["place"] = sc.get("place", "")
            if sc is self.d["script"]["scenes"][-1]:  # a subtle subscribe nudge in the last 2 s (1K-wall fix, 2026-12-09)
                spec["subscribe"] = "SUBSCRIBE" if english() else "सब्सक्राइब करें"
            scenes.append({"scene": sc["scene"], "narration": sc["narration"], "beat": sc["beat"], "visual_type": "graphic",
                           "template": f"stickman:{sc['action']}", "spec": spec, "voice": voice, "speed": speed,
                           "sfx": sc.get("sfx"), "estimated_duration": round(words(sc["narration"]) / wpm * 60 + 0.4, 2),
                           "visual_description": f"{sc['action']} / {sc['set']} / {', '.join(sc['props'])}",
                           "subtitle_emphasis": []})
        self.mark("storyboard", storyboard={"scenes": scenes, "music_mood": "playful", "art_direction": "stick figures"})

    def stage_assets(self):
        look = B.look_for(self.pid, "phrase_based", [])
        board = self.d["storyboard"]
        plates = {}
        if not self.s.offline:  # painted backgrounds (pipeline/plates.py); a place without one keeps the flat set
            from . import illustrator, plates as PL
            plates = PL.make_plates([sc["spec"] for sc in board["scenes"]], self.d["topic"]["topic"],
                                    illustrator.video_seed(self.pid), self.dir / "plates")
            for sc in board["scenes"]:
                path = plates.get(PL.place_key(sc["spec"].get("place")))
                if path:
                    sc["spec"]["plate"] = path
        assets = [AM.original(f"original:{self.pid}:scene{sc['scene']}", "animation",
                              f"stick-figure animation scene {sc['scene']}", sc["scene"]) for sc in self.d["storyboard"]["scenes"]]
        assets += [AM.original(f"original:{self.pid}:plate{i}", "illustration",
                               f"AI-painted empty background (FLUX.1-schnell, Apache-2.0): {k}") for i, k in enumerate(plates, 1)]
        assets += [AM.original(f"original:{self.pid}:score", "music", "procedural playful score"),
                   AM.original(f"original:{self.pid}:sfx", "sfx", "synthesized comic sound effects")]
        self.mark("assets", storyboard=board, assets=[asdict(a) for a in assets], look=asdict(look))

    def stage_audio(self):
        nar, board, timing = self.d["narration"], self.d["storyboard"], self.d["timing"]
        events = [{"kind": "pop", "at": 0.05, "gain": 0.8}]
        for i, (sc, tm) in enumerate(zip(board["scenes"], timing)):
            if i > 0:
                events.append({"kind": "whoosh", "at": max(0.0, tm["start"] - 0.2), "gain": 0.4})
            end = timing[i + 1]["start"] if i + 1 < len(timing) else nar["duration"]
            for c in stickman.shot_cuts(end - tm["start"], i, int(self.d["look"]["seed"]), bool(sc["spec"].get("with")),
                                        bool(sc["spec"].get("objects"))):
                events.append({"kind": "whoosh", "at": tm["start"] + c - 0.1, "gain": 0.25})  # a soft swish on every cut
            if sc["spec"].get("reaction"):
                events.append({"kind": "pop", "at": tm["start"] + 0.3, "gain": 0.7})
            if sc.get("sfx"):
                events.append({"kind": sc["sfx"], "at": tm["start"] + 0.15, "gain": 0.8})
        events.append({"kind": "rimshot", "at": max(0.0, nar["duration"] - 1.0), "gain": 0.6})
        work = self.dir / "audio"
        clean = AP.process_narration(Path(nar["path"]), work / "narration.wav")
        music = AP.write_stereo(work / "score.wav", AP.playful_score(nar["duration"], int(self.d["look"]["seed"])))
        fx = AP.build_sfx_track(events, nar["duration"], work / "sfx.wav")
        final = AP.mix(clean, music, fx, work / "final_mix.wav", music_gain_db=-16.0)
        loud = AP.measure_loudness(final)
        res = {"final": str(final), "narration": str(clean), "music": str(music), "sfx": str(fx),
               "loudness": {k: v for k, v in loud.items() if not k.startswith("_")}, "music_style": "playful",
               "music_source": "original procedural score (generated; no licence required)",
               "voice_music_margin_db": round(AP.music_to_voice_ratio(clean, -16.0), 1)}
        self.mark("audio", audio=res)

    def stage_render(self):
        look = B.Look(**self.d["look"])
        board, timing, nar = self.d["storyboard"], self.d["timing"], self.d["narration"]
        fps = B.FPS
        total = int(round(nar["duration"] * fps))
        bounds = [0] + [int(round(tm["start"] * fps)) for tm in timing[1:]] + [total]
        words_all = [(w[0], w[1], w[2]) for s_ in nar["sentences"] for w in s_["words"]]
        work = self.dir / "scenes"
        work.mkdir(exist_ok=True)
        clips = []
        seed = int(look.seed)
        for i, sc in enumerate(board["scenes"]):
            nfr = max(1, bounds[i + 1] - bounds[i])
            dur, t0 = nfr / fps, bounds[i] / fps
            rel = [(w, a - t0, b - t0) for w, a, b in words_all if t0 <= a < t0 + dur]
            out = work / f"scene_{i + 1:02d}.mp4"
            spec, react_at = sc["spec"], min(0.3, dur * 0.25)
            if i == 0:  # first frame must stop the swipe: instant zoom punch + bold hook text from frame 1
                hook = spec.get("reaction") or " ".join(sc["narration"].split()[:3]).rstrip(",.!।")
                spec, react_at = {**spec, "camera": "punch", "reaction": hook[:28]}, 0.0
            stickman.render_scene(spec, dur, rel, out, i, seed=seed, reaction_at=react_at)
            clips.append(out)
            sc["duration"], sc["rendered"] = round(dur, 3), True
            # the camera cuts inside the scene count as picture changes for the visual-pace check
            sc["cuts"] = len(stickman.shot_plan(dur, i, seed, bool(spec.get("with")), bool(spec.get("objects"))))
        joined = scene_render.concat(clips, self.dir / "joined.mp4")
        vdur = float(video_editor.probe(joined)["format"]["duration"])
        if abs(vdur - nar["duration"]) > 0.25:
            raise RuntimeError(f"joined video is {vdur:.2f}s but narration is {nar['duration']:.2f}s")
        ass = subtitles.write_ass(self.dir / "subtitles.ass", words_all, look, set(), y_margin=430, max_words=2)
        srt = subtitles.write_srt(self.dir / "captions.srt", words_all)
        name = f"{self.pid}_{slug(self.d['topic']['topic'])}.mp4"
        final = video_editor.finalize(joined, Path(self.d["audio"]["final"]), ass, nar["duration"], self.dir / name)
        still = longest_still(final)
        L.info(f"[{self.pid}] longest still stretch: {still:.2f}s")
        if still > STILL_LIMIT:
            raise RuntimeError(f"the picture holds still for {still:.1f}s (limit {STILL_LIMIT}s): not publishing a static video")
        thumb = self.dir / f"{self.pid}_thumbnail.jpg"
        video_editor._run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "0.8", "-i", str(final), "-frames:v", "1",
                           "-q:v", "3", str(thumb)])
        self.mark("render", longest_still_s=round(still, 2), video=str(final), subtitles=str(ass), captions=str(srt), thumbnail=str(thumb), storyboard=board)

    # ---------------------------------------------------------------- metadata & history
    def stage_metadata(self):
        sc, fact = self.d["script"], self.d["fact"]
        text = " ".join(s["narration"] for s in sc["scenes"])
        m = self.llm.json(self.prompt("META_PROMPT").format(script=text, fact=fact.get("central_claim", ""), hero=self.hero),
                          temperature=0.6, purpose="comedy_metadata")
        title = pick_title([m.get("title")] + list(m.get("alt_titles") or []), self.hero, sc)
        tags = []
        base = ["#Shorts", "#science", "#facts"] if english() else ["#Shorts", "#HindiFacts", "#Facts"]
        for h in base + (m.get("hashtags") or []):
            h = "#" + re.sub(r"[^A-Za-z0-9]", "", h)
            if len(h) > 2 and h.lower() not in [x.lower() for x in tags]:
                tags.append(h)
        credit = ("Original stick-figure animation; every fact is checked against published research. AI voice narration."
                  if english() else
                  "ओरिजिनल एनिमेशन, स्क्रिप्ट और रिसर्च: चिंटू का ज्ञान। आवाज़ AI से बनी है।")
        desc = [m.get("summary", "").strip(), "", credit, " ".join(tags[:5])]
        from .metadata import no_links
        meta = {"title": title, "alt_titles": m.get("alt_titles", []), "description": no_links("\n".join(desc)),
                "hashtags": tags[:5], "tags": clean_tags(m.get("tags") or [])[:15], "pinned_comment": m.get("pinned_comment", ""),
                "posting_time": (metadata.posting_time(self.s.channel) if english() else posting_time_ist(self.s.channel)),
                "altered_content_disclosure": self.d["monetization"]["disclosure"].get("status") == "required"}
        self.mark("metadata", metadata=meta)

    def stage_record(self):
        sc = self.d["script"]
        topic_history.add({"production_id": self.pid, "generated_at": datetime.now(timezone.utc).isoformat(),
                           "status": self.d["final_status"], "topic": sc["topic"], "angle": sc.get("angle", ""),
                           "pillar": sc["pillar"], "hook": sc["hook"], "hook_type": sc["hook_type"],
                           "format": sc["story_format"], "structure": sc["structure"],
                           "script": " ".join(s["narration"] for s in sc["scenes"]), "examples": [],
                           "conclusion": sc["scenes"][-1]["narration"], "title": self.d["metadata"]["title"],
                           "actions": [s["action"] for s in sc["scenes"]], "quality_score": self.d["qc"]["score"],
                           "youtube": self.d.get("youtube", {}).get("video_id")}, hist_path(),
                          llm=self.llm if hasattr(self.llm, "client") else None)
        self.mark("record")
