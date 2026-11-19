"""Upload package: title, description, hashtags, tags, pinned comment, posting time,
human review checklist, and the exact steps to start performance tracking."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

PROMPT = """Write YouTube metadata for a Short from "The Hidden Mind" (mind, body and everyday science) (US audience).
Script: \"\"\"{script}\"\"\"
Central finding: {claim}
Rules: honest, specific, curiosity without clickbait; no ALL CAPS words, no emojis, no "You won't believe",
no promises the video doesn't deliver, no diagnosing viewers. Title <= 60 characters.
Return JSON {{"title": "", "alt_titles": ["", ""], "summary": "<2 sentences for the description>",
 "hashtags": ["<2-3 specific>"], "tags": ["<10-15 search tags>"],
 "pinned_comment": "<one thoughtful question that invites real discussion (not 'comment below if...')>"}}"""

SENSITIVE = re.compile(r"anxiety|depress|trauma|ptsd|adhd|autis|suicid|self-harm|eating disorder|addict|ocd|bipolar|schizo", re.I)


def posting_time(channel: dict, analytics_best_hour: int | None = None) -> str:
    """Next suggested slot in US Eastern time (learned hour if analytics has one, else channel defaults)."""
    tz = ZoneInfo("America/New_York")
    now = datetime.now(timezone.utc).astimezone(tz)
    slots = channel.get("posting_times_et", ["12:15", "15:40", "19:10"])
    if analytics_best_hour is not None:
        slots = [f"{analytics_best_hour:02d}:10"]
    for day in range(0, 3):
        for s in slots:
            h, m = map(int, s.split(":"))
            cand = (now + timedelta(days=day)).replace(hour=h, minute=m, second=0, microsecond=0)
            if cand > now + timedelta(minutes=45):
                return cand.strftime("%A %b %d, %I:%M %p ET")
    return slots[0] + " ET"


def generate(llm, script: dict, fact: dict, attributions: list[str], channel: dict, disclosure: dict) -> dict:
    text = " ".join(s["narration"] for s in script["scenes"])
    from . import lang
    prompt = PROMPT.format(script=text, claim=fact.get("central_claim", ""))
    if not lang.is_english():
        prompt = prompt.replace("(US audience)", "(Indian audience)") + (
            "\nWrite title, alt_titles, summary and pinned_comment in natural, conversational Hindi (Devanagari) as Indian "
            "viewers actually speak (common English words are fine). Tags: mix of Hindi and English search terms. "
            "Hashtags in English letters.")
    m = llm.json(prompt, temperature=0.6, purpose="metadata" if lang.is_english() else f"metadata_{lang.current()}")
    title = re.sub(r"\s+", " ", m.get("title", script.get("working_title", ""))).strip()[:90]
    hashtags = []
    from .topic_selector import PSYCHOLOGY
    niche = "#psychology" if script.get("pillar") in PSYCHOLOGY or not script.get("pillar") else "#science"
    for h in ["#Shorts", niche] + m.get("hashtags", []):
        h = "#" + re.sub(r"[^A-Za-z0-9]", "", h)
        if h.lower() not in [x.lower() for x in hashtags] and len(h) > 2:
            hashtags.append(h)
    desc = [m.get("summary", "").strip(), ""]
    # No research list or links in the description (owner, 2026-11-19: YouTube asks to verify links). The sources stay
    # in the Drive package (research_references.md).
    if SENSITIVE.search(text):
        desc += ["This video is educational and is not medical or mental-health advice. If you are struggling, "
                 "please talk to a qualified professional (in the US you can call or text 988).", ""]
    if attributions:
        desc += ["Credits: " + "; ".join(attributions), ""]
    from . import lang as _lang
    credit = ("Original graphics, narration script and research by The Hidden Mind." if _lang.is_english() else
              "ओरिजिनल ग्राफ़िक्स, स्क्रिप्ट और रिसर्च: The Hidden Mind. AI आवाज़ में नैरेशन।")
    desc += [credit, " ".join(hashtags[:5])]
    return {"title": title, "alt_titles": m.get("alt_titles", []), "description": no_links("\n".join(desc)),
            "hashtags": hashtags[:5], "tags": m.get("tags", [])[:15], "pinned_comment": m.get("pinned_comment", ""),
            "posting_time": posting_time(channel), "altered_content_disclosure": disclosure.get("status") == "required"}


def no_links(text: str) -> str:
    """Descriptions carry no web links (YouTube asks the channel to verify external links)."""
    text = re.sub(r"(https?://|www\.)\S+", "", text)
    return re.sub(r"[ \t]+\n", "\n", re.sub(r"\n{3,}", "\n\n", text)).strip()


def upload_txt(production_id: str, meta: dict, qc: dict, mon: dict, files: dict) -> str:
    disc = "YES — turn on 'Altered or synthetic content' in YouTube Studio" if meta["altered_content_disclosure"] else \
        "No (AI-assisted script/voice of no real person; see monetization report)"
    return f"""THE HIDDEN MIND — UPLOAD PACKAGE
Production ID: {production_id}
Status: {qc['status']}   Quality score: {qc['score']}/100   Internal monetization risk: {mon['risk_score']}/100

TITLE
{meta['title']}
(alternatives: {' | '.join(meta.get('alt_titles', []))})

DESCRIPTION
{meta['description']}

TAGS
{', '.join(meta['tags'])}

PINNED COMMENT (post after publishing)
{meta['pinned_comment']}

SUGGESTED POSTING TIME
{meta['posting_time']}

ALTERED/SYNTHETIC CONTENT DISCLOSURE
{disc}

HUMAN REVIEW CHECKLIST (about 2 minutes)
[ ] Watch the whole video with sound — voice natural, nothing mispronounced
[ ] Subtitles readable and in sync
[ ] Visuals match what is being said; nothing odd or disturbing
[ ] The claim feels accurate (sources: the research_references file in this package)
[ ] Title is honest and not clickbait
[ ] Disclosure setting matches the line above

AFTER YOU UPLOAD — START PERFORMANCE TRACKING
1. Copy the video link from YouTube (e.g. https://youtube.com/shorts/XXXXXXXXXXX).
2. GitHub > your repository > Actions > "Register uploaded video" > Run workflow.
3. Paste Production ID: {production_id} and the video link, then Run.
(Or locally: python hiddenmind.py register --production {production_id} --video <link> --offline --published-at <time>)

Files in this package: {', '.join(files)}
Internal screening only: none of these scores guarantee YouTube Partner Program eligibility or advertiser approval.
"""
