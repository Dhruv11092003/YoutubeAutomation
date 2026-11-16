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
    {"scene": 4, "beat": "explanation", "narration": "It feels loud because you anchor on your own experience and adjust too little for everyone else."},
    {"scene": 5, "beat": "example", "narration": "Same when you stumble on a word, or wave back at someone who was waving at somebody else."},
    {"scene": 6, "beat": "conclusion", "narration": "Next time it feels like a spotlight, remember: most people are starring in their own story."},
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
    "storyboard": {"music_mood": "curious", "art_direction": "A young woman with short dark hair in a mustard sweater; warm teal and amber palette",
                   "scenes": [
        {"scene": 1, "visual_type": "illustration", "image_prompt": "close-up of a young woman looking down in horror at a coffee stain on her mustard sweater in an office hallway",
         "callout": "", "camera": "push_in", "sfx": "hit", "subtitle_emphasis": ["every"]},
        {"scene": 2, "visual_type": "illustration", "image_prompt": "a university psychology lab where a student pulls on a bright embarrassing t-shirt, researcher with clipboard",
         "callout": "CORNELL STUDY", "camera": "pan_right", "sfx": "whoosh", "subtitle_emphasis": ["Gilovich"]},
        {"scene": 3, "visual_type": "graphic", "template": "spotlight_crowd", "spec": {"caption": "What it felt like",
         "caption_after": "What actually happened"}, "camera": "push_in", "sfx": "tick", "subtitle_emphasis": ["overestimated"]},
        {"scene": 4, "visual_type": "illustration", "image_prompt": "a giant theatre spotlight shining down on one tiny anxious person while a crowd in the dark looks at their phones",
         "callout": "SPOTLIGHT EFFECT", "camera": "pull_out", "sfx": "whoosh", "subtitle_emphasis": ["anchor"]},
        {"scene": 5, "visual_type": "stock", "visual_description": "a student pausing while speaking in a classroom",
         "search_queries": ["student speaking in class", "waving at someone street"], "camera": "pan_right",
         "callout": "", "sfx": "whoosh", "subtitle_emphasis": ["stumble"]},
        {"scene": 6, "visual_type": "illustration", "image_prompt": "the same young woman smiling and relaxed walking through a busy street where everyone is absorbed in their own world",
         "callout": "", "camera": "tilt_up", "sfx": "whoosh", "subtitle_emphasis": ["spotlight"]}]},
    "framing_ideas": {"ideas": [{"title": "Nobody noticed your stain", "hook": "You spill coffee before a meeting and feel every eye on you.", "thumbnail_text": "NOBODY NOTICED"},
                                {"title": "The T-shirt experiment", "hook": "Researchers made students wear an embarrassing shirt.", "thumbnail_text": "THE SHIRT TEST"}]},
    "framing_judge": {"scores": [{"i": 0, "curiosity": 8, "clarity": 9, "specificity": 7, "honesty": 9},
                                 {"i": 1, "curiosity": 7, "clarity": 8, "specificity": 8, "honesty": 9}]},
    "metadata": {"title": "Why it feels like everyone noticed", "alt_titles": ["The spotlight effect, explained"],
                 "summary": "Why a coffee stain feels like a headline. The T-shirt studies behind the spotlight effect.",
                 "hashtags": ["#psychology", "#spotlighteffect"], "tags": ["spotlight effect", "psychology", "social anxiety"],
                 "pinned_comment": "When did you last feel watched, and did anyone actually notice?"},
}


def _match_split_storyboard():
    """The pipeline splits scenes over 12 words; give the canned storyboard one entry per resulting scene."""
    import copy
    from pipeline.scriptwriter import split_long_scenes
    board = RESPONSES["storyboard"]
    by_scene = {s["scene"]: s for s in board["scenes"]}
    out = []
    for orig in SCENES:
        parts = split_long_scenes({"scenes": [dict(orig)]})["scenes"]
        for k, _ in enumerate(parts):
            e = copy.deepcopy(by_scene[orig["scene"]])
            if k:  # continuation shot: a new camera angle on the same moment
                e.update(visual_type="illustration", template=None, spec={},
                         image_prompt=(e.get("image_prompt") or e.get("visual_description", "the same moment")) + ", wider angle")
            out.append(e)
    for i, e in enumerate(out, 1):
        e["scene"] = i
    board["scenes"] = out


_match_split_storyboard()
