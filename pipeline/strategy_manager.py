"""Self-updating content strategy (data/strategy.json) with governance, versioning and rollback.

Governance levels
-----------------
LEVEL 1 (automatic, bounded): topic/pillar priorities, content calendar, hook
    preferences, script length & pacing guidelines, approved narration pacing,
    visual / editing / music / subtitle selection preferences, experiment priority.
LEVEL 2 (controlled experiments, via pipeline.experiments): new visual styles,
    storytelling structures, auditioning APPROVED alternative voices, subtitle
    designs, editing techniques. Must respect brand + monetization rules.
LEVEL 3 (human approval required): anything under `core_identity`, `brand`,
    `safeguards`, `permissions`, the approved-voice list, permanently removing a
    content pillar, paid services, publishing automatically, security settings.
    The engine writes these as proposals to data/pending_approvals.json and never
    applies them itself.

Every saved strategy is versioned in data/strategy_history/ and every change is
logged in the strategy_changes table with its evidence, so any change can be
rolled back with `python hiddenmind.py strategy rollback <version>`.
"""
from __future__ import annotations

import copy
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .db import Database, utcnow

PROTECTED_SECTIONS = ("core_identity", "brand", "safeguards", "permissions")
PROTECTED_PATHS = ("preferences.narration.approved_voices",)

GOVERNANCE = {
    1: ["preferences.content_pillars.weights", "preferences.hook_types", "preferences.storytelling_formats.weights",
        "preferences.visual_approaches.weights", "preferences.editing_styles.weights", "preferences.music_styles.weights",
        "preferences.subtitle_styles.weights", "preferences.narration.target_wpm", "preferences.narration.pause_style",
        "preferences.duration", "preferences.script_guidelines", "preferences.visual_guidelines",
        "underexplored_topics", "content_calendar", "experiments.queue"],
    2: ["experiments.current"],
    3: list(PROTECTED_SECTIONS) + list(PROTECTED_PATHS) + ["remove_pillar", "paid_services", "publishing_mode",
                                                           "account_permissions", "security_settings"],
}

DIMENSION_TO_PREF = {
    "content_pillar": "content_pillars", "hook_type": "hook_types", "storytelling_format": "storytelling_formats",
    "visual_approach": "visual_approaches", "editing_style": "editing_styles", "music_style": "music_styles",
    "subtitle_style": "subtitle_styles",
}
SECONDARY_OUTCOME = {"hook_type": "viewed_rate", "storytelling_format": "subscriber_conversion",
                     "content_pillar": "retention", "visual_approach": "retention"}


def default_strategy() -> dict:
    """Initial strategy for a brand-new channel: uniform priors, nothing 'learned' yet."""
    def uniform(levels):
        return {"weights": {lv: round(1 / len(levels), 4) for lv in levels},
                "confidence": {lv: "no data" for lv in levels}}
    pillars = ["cognitive_biases", "social_psychology", "human_behaviour", "neuroscience", "relationships",
               "behavioural_economics", "psych_experiments", "memory_perception", "habits_productivity",
               "decision_making", "misconceptions", "unusual_behaviour", "attention_perception", "emotional_social",
               "body_mechanics", "body_myths", "senses_sleep", "everyday_physics", "science_experiments", "hidden_science"]
    hooks = ["curiosity", "contradiction", "relatable_situation", "experiment_opening", "unexpected_fact",
             "question", "story_opening"]
    formats = ["experiment_story", "bias_demonstration", "unexpected_behaviour", "myth_vs_evidence",
               "real_life_scenario", "neuroscience_explainer", "misconception", "practical_insight"]
    visuals = ["cinematic_stock", "original_animation", "animated_diagram", "kinetic_typography",
               "human_focused_scenes", "minimalist"]
    s = {
        "schema_version": 1,
        "version": 1,
        "updated_at": utcnow(),
        "data_source": "none yet",
        "core_identity": {
            "channel_name": "The Hidden Mind",
            "mission": "Evidence-based psychology Shorts that explain why people think and behave the way they do.",
            "handle": "@WatchHiddenMind", "audience": "United States, American English",
            "positioning": "Curious general audience; not a clinical or diagnostic service.",
            "tone": "Calm, precise, curious; never sensational.",
        },
        "brand": {"design_system": "pipeline/brand_system.py (hidden-mind-v1)", "ink": "#0E1116", "paper": "#EDE8DF",
                  "accents": {"gold": "#C9A227", "teal": "#3E8E8A", "clay": "#C2643C", "violet": "#7C68C4"},
                  "fonts": ["Fraunces", "Inter"], "logo": "aperture-eye monogram (brand_system.logo_mark)"},
        "safeguards": {
            "research_strictness": "strict", "citation_required_for_claims": True,
            "monetization_checks": "mandatory", "advertiser_checks": "mandatory", "copyright_checks": "mandatory",
            "ai_disclosure_review": "mandatory", "editorial_gate_before_render": True,
            "never_lower_for_views": True,
        },
        "permissions": {"publishing_mode": "manual", "paid_services_allowed": False,
                        "youtube_scopes": "read-only"},
        "learning_phase": "bootstrap",
        "preferences": {
            "content_pillars": uniform(pillars),
            "hook_types": {**uniform(hooks), "by_pillar": {}},
            "storytelling_formats": uniform(formats),
            "visual_approaches": uniform(visuals),
            "editing_styles": uniform(["calm_rhythm", "moderate_rhythm", "fast_rhythm"]),
            "music_styles": uniform(["ambient_minimal", "soft_piano", "low_pulse", "none"]),
            "subtitle_styles": uniform(["phrase_based", "keyword_emphasis"]),
            "narration": {"approved_voices": ["kokoro:am_michael", "edge:en-US-AndrewNeural"], "primary_voice": "kokoro:am_michael",
                          "fallback_voice": "edge:en-US-AndrewNeural", "target_wpm": 160, "pause_style": "natural",
                          "confidence": "no data"},
            "duration": {"default_range": [38, 52], "by_format": {f: [38, 52] for f in formats},
                         "confidence": "no data"},
            "script_guidelines": {"hook_max_seconds": 3, "max_explanation_seconds": 12,
                                  "first_example_by_second": 15, "require_specific_example": True,
                                  "require_interpretation": True, "require_meaningful_conclusion": True},
            "visual_guidelines": {"scene_matching": "standard", "max_stock_share": 0.6,
                                  "prefer_variations_of_winning_style": False},
        },
        "underexplored_topics": [],
        "content_calendar": [],
        "experiments": {"current": [], "queue": [], "completed": []},
        "notes": [],
    }
    return s


# --------------------------------------------------------------- persistence
class StrategyStore:
    def __init__(self, cfg: dict, db: Database):
        self.cfg, self.db = cfg, db
        self.path = Path(cfg["strategy_path"])
        self.history = Path(cfg["strategy_history_dir"])
        self.pending_path = Path(cfg["pending_approvals_path"])

    def load(self) -> dict:
        if not self.path.exists():
            s = default_strategy()
            self._write(s, "initial default strategy")
            return s
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _write(self, s: dict, note: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.history.mkdir(parents=True, exist_ok=True)
        s["updated_at"] = utcnow()
        s.setdefault("notes", []).append({"version": s["version"], "at": s["updated_at"], "note": note})
        s["notes"] = s["notes"][-30:]
        text = json.dumps(s, indent=2, sort_keys=False)
        (self.history / f"strategy_v{s['version']:04d}.json").write_text(text, encoding="utf-8")
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(self.path)

    def save_automated(self, old: dict, new: dict, changes: list[dict], note: str) -> dict:
        """Persist an automated (Level 1/2) update after verifying no protected field changed."""
        violations = protected_diff(old, new)
        if violations:
            raise PermissionError(f"automated update attempted to modify protected fields: {violations}")
        if not changes:
            return old
        new["version"] = old["version"] + 1
        for c in changes:
            self.db.record_strategy_change(new["version"], c["level"], c["path"], c.get("old"), c.get("new"),
                                           c["reason"], c.get("evidence"))
        self._write(new, note)
        return new

    def versions(self) -> list[int]:
        return sorted(int(p.stem.split("_v")[1]) for p in self.history.glob("strategy_v*.json"))

    def load_version(self, version: int) -> dict:
        return json.loads((self.history / f"strategy_v{version:04d}.json").read_text(encoding="utf-8"))

    def rollback(self, version: int, reason: str = "manual rollback") -> dict:
        current = self.load()
        target = self.load_version(version)
        restored = copy.deepcopy(target)
        restored["version"] = current["version"] + 1
        restored["notes"] = current.get("notes", [])
        self.db.record_strategy_change(restored["version"], 0, "*", f"v{current['version']}", f"v{version}",
                                       f"rollback: {reason}")
        self._write(restored, f"rolled back to v{version}: {reason}")
        return restored

    # ------------------------------------------------------- Level-3 queue
    def pending(self) -> list[dict]:
        if not self.pending_path.exists():
            return []
        return json.loads(self.pending_path.read_text(encoding="utf-8"))

    def propose_level3(self, kind: str, summary: str, proposal: dict, evidence: Any) -> dict:
        items = self.pending()
        for it in items:  # de-duplicate open proposals
            if it["status"] == "pending" and it["kind"] == kind and it["proposal"] == proposal:
                return it
        item = {"id": f"L3-{len(items) + 1:03d}", "kind": kind, "summary": summary, "proposal": proposal,
                "evidence": evidence, "status": "pending", "created_at": utcnow()}
        items.append(item)
        self.pending_path.parent.mkdir(parents=True, exist_ok=True)
        self.pending_path.write_text(json.dumps(items, indent=2, default=str), encoding="utf-8")
        s = self.load()
        self.db.record_strategy_change(s["version"], 3, kind, None, proposal, summary, evidence, status="pending_approval")
        return item

    def resolve_level3(self, item_id: str, approve: bool, apply_fn=None) -> dict:
        """A human approves/rejects. Approved items are applied by `apply_fn(strategy, proposal)` if given."""
        items = self.pending()
        item = next(i for i in items if i["id"] == item_id)
        item["status"] = "approved" if approve else "rejected"
        item["resolved_at"] = utcnow()
        self.pending_path.write_text(json.dumps(items, indent=2, default=str), encoding="utf-8")
        if approve and apply_fn:
            s = self.load()
            new = apply_fn(copy.deepcopy(s), item["proposal"])
            new["version"] = s["version"] + 1
            self.db.record_strategy_change(new["version"], 3, item["kind"], None, item["proposal"],
                                           f"human-approved {item_id}: {item['summary']}")
            self._write(new, f"human-approved {item_id}")
        return item


def protected_diff(old: dict, new: dict) -> list[str]:
    bad = [sec for sec in PROTECTED_SECTIONS if old.get(sec) != new.get(sec)]
    for path in PROTECTED_PATHS:
        if _get(old, path) != _get(new, path):
            bad.append(path)
    return bad


def _get(d: dict, path: str) -> Any:
    for part in path.split("."):
        if not isinstance(d, dict):
            return None
        d = d.get(part)
    return d


# ------------------------------------------------------------ adaptation
def _bounded_reweight(weights: dict[str, float], effects: dict[str, float], lr: float, max_step: float,
                      floor: float) -> dict[str, float]:
    """Multiplicative update toward better levels.

    The whole move is scaled so that no level changes by more than `max_step`
    (scaling keeps the sum at 1 because the deltas sum to 0). Floors are applied
    last; no level is ever removed.
    """
    tot_w = sum(weights.values())
    w = {k: v / tot_w for k, v in weights.items()}
    floor = min(floor, 0.5 / max(1, len(w)))  # a floor can never exceed half an even share
    target = {k: v * math.exp(lr * effects.get(k, 0.0)) for k, v in w.items()}
    tot = sum(target.values())
    delta = {k: target[k] / tot - w[k] for k in w}
    biggest = max((abs(d) for d in delta.values()), default=0.0)
    scale = min(1.0, max_step / biggest) if biggest > 0 else 0.0
    out = {k: w[k] + scale * delta[k] for k in w}
    low = [k for k, v in out.items() if v < floor]
    if low:  # lift to floor, take the difference proportionally from the others
        need = sum(floor - out[k] for k in low)
        rest = {k: v for k, v in out.items() if k not in low}
        rt = sum(rest.values())
        out = {**{k: floor for k in low}, **{k: v - need * v / rt for k, v in rest.items()}}
    return {k: round(v, 4) for k, v in out.items()}


def adapt_strategy(strategy: dict, analysis: dict, cfg: dict, store: StrategyStore | None = None) -> tuple[dict, list[dict]]:
    """Return (new_strategy, changes). Only acts on sample-gated, non-confounded, confident findings."""
    from .learning_engine import actionable, current_phase  # local import to avoid cycle

    s = copy.deepcopy(strategy)
    changes: list[dict] = []
    ad = cfg["adaptation"]
    phase = current_phase(cfg, analysis["n_videos"])
    if s.get("learning_phase") != phase["name"]:
        changes.append({"level": 1, "path": "learning_phase", "old": s.get("learning_phase"), "new": phase["name"],
                        "reason": f"{analysis['n_videos']} videos with a {analysis['window']} snapshot"})
        s["learning_phase"] = phase["name"]
    s["data_source"] = "SYNTHETIC SIMULATION — not real channel data" if analysis.get("synthetic") else "real YouTube analytics"
    findings = analysis.get("findings", [])
    if not findings:
        return s, changes
    max_step = phase["max_weight_step"]
    act_all = actionable(findings, cfg, phase, outcomes=tuple(OUTCOME_SET))
    act_index = {(f["dimension"], f["level"], f["outcome"]): f for f in act_all}

    # confidence labels are always refreshed (informational, even in bootstrap)
    for dim, pref in DIMENSION_TO_PREF.items():
        block = s["preferences"][pref]
        for f in findings:
            if f["dimension"] == dim and f["outcome"] == "composite" and f["level"] in block["weights"]:
                block["confidence"][f["level"]] = f"{f['confidence']} (n={f['n']}, effect {f['effect']:+.2f}" + \
                    (", possibly confounded)" if f["possibly_confounded"] else ")")
        for f in findings:  # register levels seen in data but missing from strategy (never auto-removed)
            if f["dimension"] == dim and f["level"] not in block["weights"] and f["level"] != "None":
                block["weights"][f["level"]] = ad["min_weight_floor"]

    if max_step <= 0:  # bootstrap: observe and label confidence only; no preference changes
        return s, changes

    # ---- Level 1: weight updates
    for dim, pref in DIMENSION_TO_PREF.items():
        block = s["preferences"][pref]
        effects, evidence = {}, []
        for lv in block["weights"]:
            e = 0.0
            f = act_index.get((dim, lv, "composite"))
            if f:
                e += f["effect"]
                evidence.append(_ev(f))
            sec = SECONDARY_OUTCOME.get(dim)
            f2 = act_index.get((dim, lv, sec)) if sec else None
            if f2:
                e += 0.5 * f2["effect"]
                evidence.append(_ev(f2))
            if e:
                effects[lv] = e
        if not effects:
            continue
        floor = ad["pillar_min_weight_floor"] if dim == "content_pillar" else ad["min_weight_floor"]
        new_w = _bounded_reweight(block["weights"], effects, ad["learning_rate"], max_step, floor)
        if new_w != block["weights"]:
            changes.append({"level": 1, "path": f"preferences.{pref}.weights", "old": block["weights"], "new": new_w,
                            "reason": "evidence-weighted reprioritisation: " + ", ".join(
                                f"{k} {v:+.2f}" for k, v in sorted(effects.items(), key=lambda x: -x[1])),
                            "evidence": evidence})
            block["weights"] = new_w
        # Level 3 guard: a pillar pinned at the floor with strong negative evidence -> ask human, never remove.
        if dim == "content_pillar" and store:
            for lv, w in new_w.items():
                f = act_index.get((dim, lv, "composite"))
                if f and f["effect"] < -0.5 and w <= floor + 1e-6 and f["confidence"] == "high":
                    store.propose_level3("remove_pillar", f"Pillar '{lv}' consistently underperforms; consider "
                                         "reworking or retiring it. The system will NOT remove it on its own.",
                                         {"pillar": lv}, _ev(f))

    # ---- hook preference per pillar (Level 1)
    hb = analysis.get("hook_by_pillar", {})
    new_bp = {p: v["best"] for p, v in hb.items() if v.get("status") == "supported" and v.get("prob_above_pillar_avg", 0) >= 0.8}
    if new_bp and new_bp != s["preferences"]["hook_types"].get("by_pillar"):
        changes.append({"level": 1, "path": "preferences.hook_types.by_pillar",
                        "old": s["preferences"]["hook_types"].get("by_pillar"), "new": new_bp,
                        "reason": "best-supported hook within each pillar"})
        s["preferences"]["hook_types"]["by_pillar"] = new_bp

    # ---- duration per format (Level 1, bounded shift)
    dur = s["preferences"]["duration"]
    centers = {"under_30s": 27, "30_39s": 35, "40_49s": 45, "50_60s": 55}
    lo_b, hi_b = ad["duration_hard_bounds"]
    for fmt, info in (analysis.get("duration") or {}).items():
        if info.get("status") != "supported" or info.get("prob_above_pillar_avg", 0) < 0.8 or fmt not in dur["by_format"]:
            continue
        lo, hi = dur["by_format"][fmt]
        mid = (lo + hi) / 2
        shift = max(-ad["max_duration_shift_per_update"], min(ad["max_duration_shift_per_update"], centers[info["best"]] - mid))
        if abs(shift) >= 1:
            new = [int(max(lo_b, min(hi_b, lo + shift))), int(max(lo_b, min(hi_b, hi + shift)))]
            changes.append({"level": 1, "path": f"preferences.duration.by_format.{fmt}", "old": [lo, hi], "new": new,
                            "reason": f"{fmt}: best retention in bucket {info['best']} (n={info['n']}); shifted by "
                                      f"{shift:+.0f}s, capped at ±{ad['max_duration_shift_per_update']}s"})
            dur["by_format"][fmt] = new

    # ---- script guidelines from retention-curve diagnostics (Level 1)
    sg = s["preferences"]["script_guidelines"]
    for flag in (analysis.get("segments") or {}).get("flags", []):
        if flag["flag"] == "explanations_lose_viewers":
            new_max, new_ex = max(6, sg["max_explanation_seconds"] - 2), max(6, sg["first_example_by_second"] - 2)
            if (new_max, new_ex) != (sg["max_explanation_seconds"], sg["first_example_by_second"]):
                changes.append({"level": 1, "path": "preferences.script_guidelines",
                                "old": {"max_explanation_seconds": sg["max_explanation_seconds"],
                                        "first_example_by_second": sg["first_example_by_second"]},
                                "new": {"max_explanation_seconds": new_max, "first_example_by_second": new_ex},
                                "reason": flag["detail"] + " -> shorter explanations, examples earlier",
                                "evidence": flag})
                sg["max_explanation_seconds"], sg["first_example_by_second"] = new_max, new_ex

    # ---- visual guidelines (Level 1)
    vg = s["preferences"]["visual_guidelines"]
    f = act_index.get(("visual_approach", "cinematic_stock", "composite"))
    if f and f["effect"] < 0 and vg["scene_matching"] != "strict":
        changes.append({"level": 1, "path": "preferences.visual_guidelines.scene_matching", "old": vg["scene_matching"],
                        "new": "strict", "reason": "stock footage associated with weaker performance -> stricter "
                        "scene-level matching, lower stock share", "evidence": _ev(f)})
        vg["scene_matching"], vg["max_stock_share"] = "strict", max(0.3, vg["max_stock_share"] - 0.1)
    best_visual = [f for f in act_all if f["dimension"] == "visual_approach" and f["outcome"] == "composite" and f["effect"] > 0]
    if best_visual and not vg["prefer_variations_of_winning_style"]:
        changes.append({"level": 1, "path": "preferences.visual_guidelines.prefer_variations_of_winning_style",
                        "old": False, "new": True, "reason": f"'{best_visual[0]['level']}' performs well: vary its useful "
                        "characteristics instead of copying sequences (originality rule)"})
        vg["prefer_variations_of_winning_style"] = True
        vg["winning_style"] = best_visual[0]["level"]

    # ---- narration pacing (Level 1, within approved bounds)
    nar = s["preferences"]["narration"]
    lo_w, hi_w = ad["narration_wpm_bounds"]
    fast, nat = act_index.get(("narration_pace", "fast", "retention")), act_index.get(("narration_pace", "natural", "retention"))
    if fast and fast["effect"] < 0 and nar["target_wpm"] > lo_w:
        new = max(lo_w, nar["target_wpm"] - ad["narration_wpm_step"])
        changes.append({"level": 1, "path": "preferences.narration.target_wpm", "old": nar["target_wpm"], "new": new,
                        "reason": "fast narration associated with lower retention", "evidence": _ev(fast)})
        nar["target_wpm"] = new
    elif nat and nat["effect"] < 0 and nar["target_wpm"] < hi_w:
        new = min(hi_w, nar["target_wpm"] + ad["narration_wpm_step"])
        changes.append({"level": 1, "path": "preferences.narration.target_wpm", "old": nar["target_wpm"], "new": new,
                        "reason": "natural pace associated with lower retention", "evidence": _ev(nat)})
        nar["target_wpm"] = new

    # ---- underexplored topics: pillars with strong evidence get fresh-topic exploration (Level 1)
    strong = [f["level"] for f in act_all if f["dimension"] == "content_pillar" and f["outcome"] == "composite" and f["effect"] > 0]
    if strong:
        covered = (analysis.get("topics") or {}).get("topics_covered", {})
        new_list = [{"pillar": p, "reason": "strong pillar — explore NEW topics within it, do not repeat covered ones",
                     "avoid_topics": sorted(set(covered.get(p, [])))} for p in strong]
        if new_list != s.get("underexplored_topics"):
            changes.append({"level": 1, "path": "underexplored_topics", "old": s.get("underexplored_topics"),
                            "new": new_list, "reason": "explore within high-performing pillars"})
            s["underexplored_topics"] = new_list
    return s, changes


OUTCOME_SET = ("composite", "viewed_rate", "subscriber_conversion", "retention")


def _ev(f: dict) -> dict:
    return {"dimension": f["dimension"], "level": f["level"], "outcome": f["outcome"], "n": f["n"],
            "effect": round(f["effect"], 3), "ci90": [round(x, 3) for x in f["ci90"]],
            "adjusted_effect": None if f["adjusted_effect"] is None else round(f["adjusted_effect"], 3),
            "confidence": f["confidence"]}
