"""Controlled experiment engine — one creative variable at a time.

Rules enforced here
* The variable must be in `experiments.level2_variables` and never in
  `experiments.forbidden_variables` (accuracy, monetization, disclosure, copyright,
  brand and publishing settings can never be experimented on).
* Voices must come from the approved-voice list (adding a voice is Level 3).
* At most `experiments.max_concurrent` experiments run at once (default 1), so
  results stay interpretable. While an experiment runs, the planner holds the
  experimental variable fixed by arm and balances arms within content pillars.
* Decisions use a shrunk two-arm Bayesian comparison of the composite score at
  the same publication age. Inconclusive experiments are extended once, then
  closed as "inconclusive" — never silently declared a win.
"""
from __future__ import annotations

import json
from typing import Any

from . import stats
from .db import Database, utcnow

SEED_EXPERIMENTS = [
    {"name": "Curiosity vs relatable-situation hook", "variable": "hook_type", "control": "curiosity",
     "variant": "relatable_situation",
     "hypothesis": "Opening on a specific everyday situation stops more viewers than an abstract curiosity hook."},
    {"name": "Cinematic stock vs original animation", "variable": "visual_approach", "control": "cinematic_stock",
     "variant": "original_animation",
     "hypothesis": "Original animation that illustrates the exact idea retains better than generic cinematic footage."},
    {"name": "Faster vs natural conversational narration", "variable": "narration_pace", "control": "natural",
     "variant": "fast", "hypothesis": "A faster read (~175 wpm) improves completion without hurting comprehension."},
    {"name": "40s vs 55s storytelling", "variable": "duration_bucket", "control": "40_49s", "variant": "50_60s",
     "hypothesis": "A longer story with one more concrete example increases subscriber conversion."},
    {"name": "Phrase subtitles vs keyword emphasis", "variable": "subtitle_style", "control": "phrase_based",
     "variant": "keyword_emphasis", "hypothesis": "Emphasising key terms improves retention of explanation segments."},
]


class ExperimentError(ValueError):
    pass


def validate(cfg: dict, strategy: dict, variable: str, control: str, variant: str) -> None:
    ex = cfg["experiments"]
    if variable in ex["forbidden_variables"]:
        raise ExperimentError(f"'{variable}' is a protected safeguard and can never be experimented on")
    if variable not in ex["level2_variables"]:
        raise ExperimentError(f"'{variable}' is not an approved Level-2 experiment variable")
    if control == variant:
        raise ExperimentError("control and variant must differ")
    if variable == "narration_voice":
        approved = strategy["preferences"]["narration"]["approved_voices"]
        for v in (control, variant):
            if v not in approved:
                raise ExperimentError(f"voice '{v}' is not approved; adding voices needs human approval (Level 3)")


def propose(db: Database, cfg: dict, strategy: dict, name: str, variable: str, control: str, variant: str,
            hypothesis: str, videos_per_arm: int | None = None, origin: str = "manual") -> str:
    validate(cfg, strategy, variable, control, variant)
    for e in list_experiments(db):
        if e["status"] in ("proposed", "running") and e["variable"] == variable and \
                {e["control"], e["variant"]} == {control, variant}:
            return e["experiment_id"]
    n = db.conn.execute("SELECT COUNT(*) FROM experiments").fetchone()[0]
    eid = f"EXP-{n + 1:03d}"
    db.conn.execute(
        "INSERT INTO experiments(experiment_id, name, variable, hypothesis, control, variant, metric, videos_per_arm, "
        "eval_window, status, created_at, origin) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (eid, name, variable, hypothesis, control, variant, "composite",
         videos_per_arm or cfg["experiments"]["default_videos_per_arm"], cfg["learning"]["primary_window"],
         "proposed", utcnow(), origin))
    db.conn.commit()
    return eid


def list_experiments(db: Database, status: str | None = None) -> list[dict]:
    q = "SELECT * FROM experiments" + (" WHERE status = ?" if status else "") + " ORDER BY experiment_id"
    rows = [dict(r) for r in db.conn.execute(q, (status,) if status else ())]
    for r in rows:
        r["result"] = json.loads(r.pop("result_json")) if r.get("result_json") else None
    return rows


def start_next(db: Database, cfg: dict) -> str | None:
    running = list_experiments(db, "running")
    if len(running) >= cfg["experiments"]["max_concurrent"]:
        return None
    busy = {e["variable"] for e in running}
    for e in list_experiments(db, "proposed"):
        if e["variable"] not in busy:
            db.conn.execute("UPDATE experiments SET status='running', started_at=? WHERE experiment_id=?",
                            (utcnow(), e["experiment_id"]))
            db.conn.commit()
            return e["experiment_id"]
    return None


def assign_arm(db: Database, exp: dict, pillar: str | None) -> str:
    """Balanced assignment, blocked by pillar so arms don't differ in topic mix."""
    rows = db.conn.execute("SELECT content_pillar, experiment_arm FROM videos WHERE experiment_id = ?",
                           (exp["experiment_id"],)).fetchall()
    planned = db.conn.execute("SELECT manifest_json FROM productions WHERE status NOT IN ('published','rejected')").fetchall()
    arms = [(r["content_pillar"], r["experiment_arm"]) for r in rows]
    for p in planned:
        m = json.loads(p["manifest_json"])
        e = m.get("experiment") or {}
        if e.get("experiment_id") == exp["experiment_id"]:
            arms.append(((m.get("attributes") or {}).get("content_pillar"), e.get("arm")))
    def count(arm, only_pillar):
        return sum(1 for p, a in arms if a == arm and (not only_pillar or p == pillar))
    c_p, v_p = count("control", True), count("variant", True)
    if c_p != v_p:
        return "control" if c_p < v_p else "variant"
    c, v = count("control", False), count("variant", False)
    return "control" if c <= v else "variant"


def evaluate(db: Database, cfg: dict, analysis: dict) -> list[dict]:
    """Evaluate running experiments using composite z-scores from `analysis` (same publication age)."""
    ex = cfg["experiments"]
    zmap = {r["video"]["video_id"]: r["z"]["composite"] for r in analysis.get("rows", []) if "z" in r}
    out = []
    for e in list_experiments(db, "running"):
        vids = db.conn.execute("SELECT video_id, experiment_arm FROM videos WHERE experiment_id = ?",
                               (e["experiment_id"],)).fetchall()
        ctrl = [zmap[v["video_id"]] for v in vids if v["experiment_arm"] == "control" and v["video_id"] in zmap]
        var = [zmap[v["video_id"]] for v in vids if v["experiment_arm"] == "variant" and v["video_id"] in zmap]
        need = e["videos_per_arm"]
        if min(len(ctrl), len(var)) < need:
            out.append({"experiment_id": e["experiment_id"], "status": "collecting",
                        "progress": f"control {len(ctrl)}/{need}, variant {len(var)}/{need}"})
            continue
        res = stats.two_arm_probability(ctrl, var, prior_sd=1.0)
        p = res["prob_variant_better"]
        if p >= ex["adopt_probability"]:
            decision = "adopt_variant"
        elif p <= ex["reject_probability"]:
            decision = "keep_control"
        elif e["extensions"] < ex["max_extensions"]:
            db.conn.execute("UPDATE experiments SET videos_per_arm = videos_per_arm + ?, extensions = extensions + 1, "
                            "result_json = ? WHERE experiment_id = ?",
                            (max(2, need // 2), json.dumps(res), e["experiment_id"]))
            db.conn.commit()
            out.append({"experiment_id": e["experiment_id"], "status": "extended", "result": res})
            continue
        else:
            decision = "inconclusive"
        db.conn.execute("UPDATE experiments SET status='concluded', concluded_at=?, result_json=?, decision=? "
                        "WHERE experiment_id=?", (utcnow(), json.dumps(res), decision, e["experiment_id"]))
        db.conn.commit()
        out.append({"experiment_id": e["experiment_id"], "status": "concluded", "decision": decision, "result": res,
                    "variable": e["variable"], "control": e["control"], "variant": e["variant"]})
    return out


def auto_propose(db: Database, cfg: dict, strategy: dict, analysis: dict) -> list[str]:
    """Turn uncertain or diagnostic findings into experiments (Level 2). Seeds the standard queue on first run."""
    created = []
    if not list_experiments(db):
        for s in SEED_EXPERIMENTS:
            created.append(propose(db, cfg, strategy, s["name"], s["variable"], s["control"], s["variant"],
                                   s["hypothesis"], origin="seed"))
    findings = analysis.get("findings", [])
    for f in findings:
        # Hooks that lose viewers at the swipe decision -> test a specific situation-based opening.
        if f["dimension"] == "hook_type" and f["outcome"] == "viewed_rate" and f["effect"] < -0.3 \
                and f["n"] >= cfg["learning"]["min_samples_per_level"] and f["level"] != "relatable_situation":
            created.append(propose(db, cfg, strategy, f"{f['level']} vs relatable-situation hook", "hook_type",
                                   f["level"], "relatable_situation",
                                   f"'{f['level']}' hooks show a high swipe-away rate; a specific situation may stop more viewers.",
                                   origin="auto:swipe_away"))
        # Possibly-confounded visual effect -> disentangle with a controlled test.
        if f["dimension"] == "visual_approach" and f["outcome"] == "composite" and f["possibly_confounded"] \
                and abs(f["effect"]) > 0.2 and f["level"] != "original_animation":
            created.append(propose(db, cfg, strategy, f"Disentangle {f['level']} visual effect", "visual_approach",
                                   f["level"], "original_animation",
                                   f"The apparent effect of {f['level']} may come from topic/hook choices; test it with "
                                   "everything else balanced.", origin="auto:confounded"))
        # Voice associated with lower retention -> audition the approved fallback voice.
        nar = strategy["preferences"]["narration"]
        if f["dimension"] == "narration_voice" and f["outcome"] == "retention" and f["level"] == nar["primary_voice"] \
                and f["effect"] < -0.3 and f["confidence"] in ("moderate", "high"):
            created.append(propose(db, cfg, strategy, "Audition approved fallback voice", "narration_voice",
                                   nar["primary_voice"], nar["fallback_voice"],
                                   "Primary voice is associated with lower retention; test the approved fallback.",
                                   origin="auto:voice"))
    for flag in (analysis.get("segments") or {}).get("flags", []):
        if flag["flag"] == "high_early_dropoff":
            created.append(propose(db, cfg, strategy, "Experiment-opening vs curiosity hook (early drop-off)", "hook_type",
                                   "curiosity", "experiment_opening",
                                   "Early drop-off is high; opening on a concrete experiment may hold the first seconds.",
                                   origin="auto:early_dropoff"))
    return sorted(set(created))


def sync_to_strategy(db: Database, strategy: dict) -> dict:
    strategy["experiments"]["current"] = [
        {k: e[k] for k in ("experiment_id", "name", "variable", "control", "variant", "hypothesis", "videos_per_arm")}
        for e in list_experiments(db, "running")]
    strategy["experiments"]["queue"] = [
        {k: e[k] for k in ("experiment_id", "name", "variable", "control", "variant")} for e in list_experiments(db, "proposed")]
    strategy["experiments"]["completed"] = [
        {"experiment_id": e["experiment_id"], "name": e["name"], "decision": e["decision"],
         "prob_variant_better": round(e["result"]["prob_variant_better"], 3) if e.get("result") else None}
        for e in list_experiments(db, "concluded")]
    return strategy


def apply_decisions(strategy: dict, decisions: list[dict], cfg: dict) -> list[dict]:
    """Translate concluded experiments into bounded Level-1 preference changes."""
    from .strategy_manager import DIMENSION_TO_PREF, _bounded_reweight
    changes: list[dict[str, Any]] = []
    for d in decisions:
        if d.get("status") != "concluded" or d["decision"] not in ("adopt_variant", "keep_control"):
            continue
        winner = d["variant"] if d["decision"] == "adopt_variant" else d["control"]
        loser = d["control"] if winner == d["variant"] else d["variant"]
        pref = DIMENSION_TO_PREF.get(d["variable"])
        if pref:
            block = strategy["preferences"][pref]
            for lv in (winner, loser):
                block["weights"].setdefault(lv, cfg["adaptation"]["min_weight_floor"])
            new = _bounded_reweight(block["weights"], {winner: 0.5, loser: -0.5}, 1.0, 0.08,
                                    cfg["adaptation"]["min_weight_floor"])
            changes.append({"level": 1, "path": f"preferences.{pref}.weights", "old": block["weights"], "new": new,
                            "reason": f"{d['experiment_id']} concluded: {winner} beat {loser} "
                                      f"(P={d['result']['prob_variant_better']:.2f})", "evidence": d["result"]})
            block["weights"] = new
            block["confidence"][winner] = "supported by experiment " + d["experiment_id"]
        elif d["variable"] == "narration_pace":
            nar = strategy["preferences"]["narration"]
            lo, hi = cfg["adaptation"]["narration_wpm_bounds"]
            target = {"fast": hi - 10, "natural": 160, "slow": lo + 10}.get(winner, nar["target_wpm"])
            new = max(lo, min(hi, nar["target_wpm"] + max(-10, min(10, target - nar["target_wpm"]))))
            changes.append({"level": 1, "path": "preferences.narration.target_wpm", "old": nar["target_wpm"], "new": new,
                            "reason": f"{d['experiment_id']}: {winner} pacing won"})
            nar["target_wpm"] = new
        elif d["variable"] == "narration_voice":
            # Switching the primary voice between two APPROVED voices is Level 2 (audition result).
            nar = strategy["preferences"]["narration"]
            if winner != nar["primary_voice"]:
                changes.append({"level": 2, "path": "preferences.narration.primary_voice", "old": nar["primary_voice"],
                                "new": winner, "reason": f"{d['experiment_id']}: approved fallback voice won audition"})
                nar["primary_voice"], nar["fallback_voice"] = winner, nar["primary_voice"]
        elif d["variable"] == "duration_bucket":
            centers = {"under_30s": 27, "30_39s": 35, "40_49s": 45, "50_60s": 55}
            c = centers[winner]
            new = [c - 5, c + 5]
            changes.append({"level": 1, "path": "preferences.duration.default_range",
                            "old": strategy["preferences"]["duration"]["default_range"], "new": new,
                            "reason": f"{d['experiment_id']}: {winner} won"})
            strategy["preferences"]["duration"]["default_range"] = new
    return changes
