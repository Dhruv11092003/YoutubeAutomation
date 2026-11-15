"""Fixtures for the offline production test: a scripted LLM and a known, real paper.

The paper metadata and abstract below are the real Gilovich, Medvec & Savitsky (2000)
record (PubMed 10707330), so the test exercises genuine evidence matching.
"""
from pipeline.source_manager import Source

ABSTRACT = ("This research provides evidence that people overestimate the extent to which their actions and appearance are "
            "noted by others, a phenomenon dubbed the spotlight effect. In Studies 1 and 2, participants who were asked to don "
            "a T-shirt depicting either a flattering or potentially embarrassing image overestimated the number of observers "
            "who would be able to recall what was pictured on the shirt. Study 3 showed that participants overestimated the "
            "salience of their contributions, both positive and negative, to a group discussion. Study 4 provided evidence "
            "that the spotlight effect results from an anchoring-and-adjustment process, with participants anchoring on their "
            "own phenomenological experience and insufficiently adjusting.")

PAPER = Source(title="The spotlight effect in social judgment: an egocentric bias in estimates of the salience of one's own "
                     "actions and appearance.", authors=["Gilovich, Thomas", "Medvec, Victoria Husted", "Savitsky, Kenneth"],
               year=2000, doi="10.1037/0022-3514.78.2.211", venue="Journal of personality and social psychology",
               kind="journal-article", abstract=ABSTRACT, citations=366, found_via=["crossref", "pubmed"], pmid="10707330")

SCENES = [
    {"scene": 1, "beat": "hook", "narration": "You spill coffee on your shirt before a meeting and feel every eye land on it."},
    {"scene": 2, "beat": "experiment", "narration": "At Cornell, Thomas Gilovich asked students to walk into a room wearing an embarrassing T-shirt."},
    {"scene": 3, "beat": "result", "narration": "The students overestimated how many people would be able to recall what was on the shirt."},
    {"scene": 4, "beat": "explanation", "narration": "That's why it feels so loud: you anchor on your own experience, and you adjust too little for everyone else's."},
    {"scene": 5, "beat": "example", "narration": "The same thing happens when you stumble on a word in class or wave at someone who was waving at somebody else."},
    {"scene": 6, "beat": "conclusion", "narration": "Next time it feels like a spotlight, remember most people are busy starring in their own story, not watching yours."},
]
CLAIMS = [
    {"text": SCENES[1]["narration"], "source_ids": ["S1"]},
    {"text": SCENES[2]["narration"], "source_ids": ["S1"]},
    {"text": "you anchor on your own experience, and you adjust too little for everyone else's.", "source_ids": ["S1"]},
]


def script_response(_prompt):
    return {"working_title": "Why it feels like everyone noticed", "hook_type": "relatable_situation",
            "story_format": "experiment_story", "central_claim": "People overestimate how much others notice their appearance.",
            "scenes": SCENES, "claims": CLAIMS,
            "examples": ["coffee stain before a meeting", "stumbling on a word in class", "waving at the wrong person"],
            "conclusion": SCENES[-1]["narration"], "editor_note": "Ties the original T-shirt studies to everyday moments."}


def claim_support(prompt):
    if "anchor" in prompt.split("Claim:")[1].split("Source:")[0]:
        quote = ("Study 4 provided evidence that the spotlight effect results from an anchoring-and-adjustment process, with "
                 "participants anchoring on their own phenomenological experience and insufficiently adjusting.")
    else:
        quote = ("In Studies 1 and 2, participants who were asked to don a T-shirt depicting either a flattering or potentially "
                 "embarrassing image overestimated the number of observers who would be able to recall what was pictured on the shirt.")
    return {"supported": True, "quote": quote, "overstated": False, "why": "stated in abstract", "safer_wording": "",
            "main_finding": "People overestimate how much others notice their appearance and actions.",
            "limitations": ["college student samples", "laboratory setting"]}


def claim_support_batch(prompt):
    import re
    claims = re.findall(r"^(\d+)\. (.+)$", prompt.split("Claims:")[1].split("Return JSON")[0], re.M)
    results = []
    for n, text in claims:
        r = claim_support("Claim: \"" + text + "\"\nSource:")
        results.append({"i": int(n), "supported": True, "quote": r["quote"], "overstated": False, "why": "", "safer_wording": ""})
    return {"main_finding": "People overestimate how much others notice their appearance and actions.",
            "limitations": ["college student samples", "laboratory setting"], "results": results}


RESPONSES = {
    "script_write": script_response,
    "script_revise": script_response,
    "claim_extract": {"central_claim": "The students overestimated how many people would be able to recall what was on the shirt.",
                      "assertions": [{"text": SCENES[1]["narration"], "kind": "study"},
                                     {"text": SCENES[2]["narration"], "kind": "study"},
                                     {"text": CLAIMS[2]["text"], "kind": "study"}]},
    "claim_support": claim_support,
    "claim_support_batch": claim_support_batch,
    "editorial_rubric": {"scores": {q: {"score": 4, "reason": "solid"} for q in (
        "teaches_something", "accuracy", "natural_opening", "specific_story", "visual_potential", "natural_narration",
        "conclusion_value", "worth_watching")}, "biggest_problem": "", "fixes": []},
    "storyboard": {"music_mood": "curious", "visual_concept": "a quiet room that slowly reveals nobody is looking", "scenes": [
        {"scene": 1, "visual_type": "stock", "visual_description": "a person with a coffee stain on a shirt entering an office",
         "search_queries": ["coffee spill shirt office", "nervous person entering meeting room"], "camera": "push_in",
         "transition_out": "cut", "subtitle_emphasis": ["every"], "sfx": "whoosh", "label": ""},
        {"scene": 2, "visual_type": "graphic", "template": "kinetic_title", "spec": {"kicker": "Cornell University",
         "headline": "The embarrassing T-shirt study", "emphasis": ["embarrassing"]}, "camera": "static", "transition_out": "dissolve",
         "subtitle_emphasis": ["Gilovich"], "sfx": "tick"},
        {"scene": 3, "visual_type": "graphic", "template": "spotlight_crowd", "spec": {"caption": "What it felt like",
         "caption_after": "What actually happened"}, "camera": "static", "transition_out": "cut", "subtitle_emphasis": ["overestimated"], "sfx": "none"},
        {"scene": 4, "visual_type": "graphic", "template": "spectrum", "spec": {"left": "Your view", "right": "Their view",
         "marker_from": 0.15, "marker_to": 0.4, "marker_label": "Your estimate", "caption": "We adjust from our own view, not far enough"},
         "camera": "static", "transition_out": "dissolve", "subtitle_emphasis": ["anchor"], "sfx": "none"},
        {"scene": 5, "visual_type": "stock", "visual_description": "a student pausing while speaking in a classroom",
         "search_queries": ["student speaking in class", "waving at someone street"], "camera": "pan_right",
         "transition_out": "aperture", "subtitle_emphasis": ["stumble"], "sfx": "none"},
        {"scene": 6, "visual_type": "graphic", "template": "finding_card", "spec": {"finding": "Most people are busy with their own story.",
         "citation": "Gilovich, Medvec & Savitsky (2000)", "label": "The takeaway"}, "camera": "static", "transition_out": "cut",
         "subtitle_emphasis": ["spotlight"], "sfx": "hit"}]},
    "metadata": {"title": "Why it feels like everyone noticed", "alt_titles": ["The spotlight effect, explained"],
                 "summary": "Why a coffee stain feels like a headline. The T-shirt studies behind the spotlight effect.",
                 "hashtags": ["#psychology", "#spotlighteffect"], "tags": ["spotlight effect", "psychology", "social anxiety"],
                 "pinned_comment": "When did you last feel watched, and did anyone actually notice?"},
}
