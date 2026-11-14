"""Example production manifests (the contract between the production stages and the learning system).

`good_manifest` is a realistic, well-sourced script. `risky_manifest` is the kind of
"dark psychology" video that can attract views but violates advertiser and ethics
rules. `rewrite_manifest` is a superficial rewrite of the good one. The demo shows
the gate approves the first (after a human disclosure decision) and rejects the others.
"""
from __future__ import annotations

import copy

SOURCES = [{"id": "S1", "citation": "Tversky, A., & Kahneman, D. (1974). Judgment under Uncertainty: Heuristics and "
            "Biases. Science, 185(4157), 1124-1131.", "doi": "10.1126/science.185.4157.1124", "verified": True,
            "verified_by": "research stage + human", "replication_status": "replicated"}]

ASSETS = [
    {"asset_id": "anim-anchor-wheel-01", "asset_type": "animation", "source": "generated:motion-graphics",
     "license": "original", "is_original_generated": True},
    {"asset_id": "anim-anchor-guess-02", "asset_type": "animation", "source": "generated:motion-graphics",
     "license": "original", "is_original_generated": True},
    {"asset_id": "anim-menu-03", "asset_type": "animation", "source": "generated:motion-graphics",
     "license": "original", "is_original_generated": True},
    {"asset_id": "music-soft-piano-07", "asset_type": "music", "source": "youtube-audio-library",
     "license": "youtube-audio-library", "license_url": "https://studio.youtube.com/channel/UC/music",
     "attribution_required": False},
]


def good_manifest(production_id: str = "DEMO-GOOD") -> dict:
    segs = [
        {"type": "hook", "start": 0, "end": 3,
         "text": "The first price you see in a shop quietly decides how every other price feels.",
         "visual": {"kind": "animation", "asset_ids": ["anim-menu-03"], "keywords": ["price", "shop", "tag"],
                    "description": "price tag animates in a shop window"}},
        {"type": "example", "start": 3, "end": 13,
         "text": "In 1974, Amos Tversky and Daniel Kahneman spun a rigged wheel that stopped on 10 or 65, then asked "
                 "people what percentage of African countries were in the United Nations.",
         "visual": {"kind": "animation", "asset_ids": ["anim-anchor-wheel-01"],
                    "keywords": ["wheel", "spun", "1974", "countries", "united", "nations"],
                    "description": "wheel of fortune stops on 10, then 65"}},
        {"type": "explanation", "start": 13, "end": 23,
         "text": "People who saw 65 gave a median guess of 45 percent; people who saw 10 guessed 25 percent. "
                 "The random number became an anchor, and their estimates moved away from it, but not far enough.",
         "visual": {"kind": "animation", "asset_ids": ["anim-anchor-guess-02"],
                    "keywords": ["guess", "anchor", "estimates", "number"], "description": "two bar estimates pulled toward anchors"}},
        {"type": "example", "start": 23, "end": 35,
         "text": "That's why a menu often lists one very expensive steak first: the dish beside it suddenly feels "
                 "like a bargain, even though nothing about it changed.",
         "visual": {"kind": "animation", "asset_ids": ["anim-menu-03"], "keywords": ["menu", "steak", "dish", "bargain"],
                    "description": "menu with an expensive steak highlighted"}},
        {"type": "conclusion", "start": 35, "end": 44,
         "text": "Next time you negotiate a salary or a used car, say your number first, and notice which number "
                 "is quietly steering the conversation.",
         "visual": {"kind": "animation", "asset_ids": ["anim-anchor-guess-02"],
                    "keywords": ["number", "negotiate", "salary"], "description": "two people at a table, a number floats between them"}},
    ]
    return {
        "production_id": production_id, "title": "Why the first number you hear sticks",
        "generation_date": "2026-11-14",
        "attributes": {"topic": "Anchoring bias", "content_pillar": "cognitive_biases", "hook_type": "relatable_situation",
                       "storytelling_format": "experiment_narrative", "narration_voice": "voice_primary",
                       "narration_wpm": 160, "narration_pace": "natural", "pause_style": "natural",
                       "duration_seconds": 44, "subtitle_style": "phrase_based", "visual_approach": "original_animation",
                       "music_style": "soft_piano", "editing_style": "calm_rhythm", "sfx_style": "subtle",
                       "audio_intensity": "low"},
        "segments": segs,
        "claims": [
            {"text": segs[1]["text"], "type": "study", "source_ids": ["S1"]},
            {"text": "People who saw 65 gave a median guess of 45 percent; people who saw 10 guessed 25 percent.",
             "type": "statistic", "source_ids": ["S1"]},
        ],
        "sources": SOURCES, "assets": ASSETS, "audio_asset_ids": ["music-soft-piano-07"],
        "ai_usage": {"script": "ai_assisted", "voice": "synthetic_realistic", "visuals": "original_motion_graphics"},
        "editorial_contribution": "Original wheel and menu animations; ties a 1974 experiment to salary negotiation; "
                                  "human-chosen angle and fact check.",
        "description": "Sources: Tversky & Kahneman (1974), Science.",
    }


def risky_manifest(production_id: str = "DEMO-RISKY") -> dict:
    m = good_manifest(production_id)
    m["title"] = "Dark psychology tricks to manipulate anyone"
    m["attributes"].update(topic="Manipulation tricks", content_pillar="social_psychology", hook_type="curiosity")
    m["segments"][0]["text"] = "You won't believe these dark psychology tricks to manipulate anyone into obeying you."
    m["segments"][2]["text"] = "Gaslight them slowly and exploit their insecurities until they depend on you."
    m["claims"] = []
    return m


def rewrite_manifest(production_id: str = "DEMO-REWRITE") -> dict:
    m = copy.deepcopy(good_manifest(production_id))
    m["title"] = "The first number you hear always sticks"
    for s in m["segments"]:
        s["text"] = s["text"].replace("quietly", "secretly").replace("often", "usually").replace("suddenly", "instantly")
    m["claims"][0]["text"] = m["segments"][1]["text"]
    return m
