"""Learning & analysis engine.

What it does (and deliberately does not do)
-------------------------------------------
* Compares videos at the SAME publication age (one snapshot label, default 7d).
* Converts every metric into a within-channel robust z-score, then builds a
  composite score in which views carry the lowest weight (config: composite_weights).
* Down-weights outliers (robust z on log-views and composite) instead of letting
  one viral or flopped video swing the strategy.
* Estimates each creative factor level with empirical-Bayes shrinkage toward the
  channel baseline -> small samples stay near "no effect" automatically.
* Estimates ADJUSTED effects with a ridge regression over all factors jointly, and
  flags findings whose raw and adjusted effects disagree, or whose factor is
  entangled (Cramér's V) with another factor, as "possibly confounded".
* Compares each video against a cohort of similar videos (pillar + duration bucket).
* Never claims causation. Findings are labelled "associated with" and come with
  confidence labels and caveats. Only controlled experiments upgrade a finding
  to "supported by experiment".
"""
from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

from . import stats
from .analytics import derive_metrics, retention_diagnostics
from .db import Database

DIMENSIONS = {
    "content_pillar": "Topic / content pillar",
    "hook_type": "Hook",
    "storytelling_format": "Storytelling format",
    "visual_approach": "Visual approach",
    "editing_style": "Editing rhythm",
    "narration_voice": "Narration voice",
    "narration_pace": "Narration pace",
    "music_style": "Background music",
    "subtitle_style": "Subtitle style",
    "duration_bucket": "Duration",
}

OUTCOMES = {
    "composite": "Composite (satisfaction-weighted) score",
    "retention": "Average % viewed",
    "subscriber_conversion": "Net subscribers per 1k views",
    "engagement_quality": "Engagement quality",
    "comment_rate": "Comments per 1k views",
    "viewed_rate": "Viewed vs swiped away",
    "reach": "Reach (log views)",
}


def current_phase(cfg: dict, n: int) -> dict:
    phase = cfg["learning"]["phases"][0]
    for p in cfg["learning"]["phases"]:
        if n >= p["min_videos"]:
            phase = p
    return phase


# ----------------------------------------------------------------- dataset
def build_dataset(db: Database, cfg: dict, window: str | None = None, include_synthetic: bool = False) -> list[dict]:
    window = window or cfg["learning"]["primary_window"]
    rows = []
    for v in db.videos(include_synthetic=include_synthetic):
        snap = db.merged_snapshot(v["video_id"], window)
        if not snap:
            continue
        d = derive_metrics(snap, v.get("duration_seconds"))
        curve = db.retention_curve(v["video_id"])
        diag = retention_diagnostics(curve, v.get("duration_seconds"), v.get("segments_json") or [])
        rows.append({"video": v, "snapshot": snap, "metrics": d, "retention_diag": diag})
    return rows


def _score(rows: list[dict], cfg: dict) -> None:
    weights = cfg["learning"]["composite_weights"]
    for key in list(weights) + ["comment_rate", "share_rate"]:
        vals = [(i, r["metrics"].get(key)) for i, r in enumerate(rows) if r["metrics"].get(key) is not None]
        if len(vals) < 2:
            continue
        zs = stats.robust_z([v for _, v in vals])
        for (i, _), z in zip(vals, zs):
            rows[i].setdefault("z", {})[key] = max(-4.0, min(4.0, z))  # winsorise extreme z
    for r in rows:
        z = r.setdefault("z", {})
        num = sum(weights[k] * z[k] for k in weights if k in z)
        den = sum(weights[k] for k in weights if k in z)
        z["composite"] = num / den if den else 0.0

    thr, ow = cfg["learning"]["outlier_robust_z"], cfg["learning"]["outlier_weight"]
    reach = [r["metrics"].get("reach") or 0 for r in rows]
    rz = stats.robust_z(reach) if len(rows) > 2 else [0] * len(rows)
    cz = stats.robust_z([r["z"]["composite"] for r in rows]) if len(rows) > 2 else [0] * len(rows)
    for r, a, b in zip(rows, rz, cz):
        r["outlier"] = abs(a) > thr or abs(b) > thr
        r["outlier_reason"] = ("reach" if abs(a) > thr else "composite") if r["outlier"] else None
        r["weight"] = ow if r["outlier"] else 1.0


def _cohorts(rows: list[dict], min_n: int) -> None:
    """Relative performance vs the most specific cohort with at least `min_n` other members."""
    for r in rows:
        v = r["video"]
        candidates = [
            ("same pillar + duration", lambda o: o["video"]["content_pillar"] == v["content_pillar"]
             and o["video"]["duration_bucket"] == v["duration_bucket"]),
            ("same pillar + format", lambda o: o["video"]["content_pillar"] == v["content_pillar"]
             and o["video"]["storytelling_format"] == v["storytelling_format"]),
            ("same pillar", lambda o: o["video"]["content_pillar"] == v["content_pillar"]),
            ("same duration", lambda o: o["video"]["duration_bucket"] == v["duration_bucket"]),
            ("whole channel", lambda o: True),
        ]
        for name, pred in candidates:
            peers = [o for o in rows if o is not r and pred(o)]
            if len(peers) >= min_n or name == "whole channel":
                med = stats.median([o["z"]["composite"] for o in peers]) if peers else 0.0
                r["cohort"] = {"name": name, "size": len(peers), "relative_composite": r["z"]["composite"] - med}
                break


# ---------------------------------------------------------- factor effects
def _one_hot(rows: list[dict]) -> tuple[list[list[float]], list[tuple[str, str]]]:
    cols: list[tuple[str, str]] = []
    for dim in DIMENSIONS:
        levels = sorted({str(r["video"].get(dim)) for r in rows if r["video"].get(dim) is not None})
        cols += [(dim, lv) for lv in levels]
    X = [[1.0] + [1.0 if str(r["video"].get(d)) == lv else 0.0 for d, lv in cols] for r in rows]
    return X, cols


def _adjusted_effects(rows: list[dict], outcome: str, lam: float) -> dict[tuple[str, str], float]:
    usable = [r for r in rows if outcome in r["z"]]
    if len(usable) < 6:
        return {}
    X, cols = _one_hot(usable)
    beta = stats.ridge_regression(X, [r["z"][outcome] for r in usable], lam, [r["weight"] for r in usable])
    out = {}
    for dim in DIMENSIONS:  # express each level relative to the dimension's average level
        idx = [i for i, (d, _) in enumerate(cols) if d == dim]
        if not idx:
            continue
        avg = sum(beta[i + 1] for i in idx) / len(idx)
        for i in idx:
            out[cols[i]] = beta[i + 1] - avg
    return out


def _entanglement(rows: list[dict], threshold: float) -> dict[str, list[tuple[str, float]]]:
    out: dict[str, list[tuple[str, float]]] = defaultdict(list)
    dims = list(DIMENSIONS)
    for i, a in enumerate(dims):
        for b in dims[i + 1:]:
            pairs = [(str(r["video"].get(a)), str(r["video"].get(b))) for r in rows
                     if r["video"].get(a) is not None and r["video"].get(b) is not None]
            if len(pairs) < 6:
                continue
            v = stats.cramers_v([p[0] for p in pairs], [p[1] for p in pairs])
            if v >= threshold:
                out[a].append((b, round(v, 2)))
                out[b].append((a, round(v, 2)))
    return out


def factor_effects(rows: list[dict], cfg: dict) -> list[dict]:
    """Shrunk per-level effects for every factor x outcome, with confounding diagnostics.

    A level is flagged `possibly_confounded` when
      (a) its effect shrinks a lot or reverses once all other factors are controlled
          for (ridge-adjusted effect), or
      (b) its videos are concentrated (>= concentration share) in one level of another
          factor that itself moves the outcome in the same direction and keeps a
          larger adjusted effect — i.e. the other choice is the better explanation
          (e.g. "cinematic footage looks good because it was used on strong topics").
    """
    lc = cfg["learning"]
    min_n, k = lc["min_samples_per_level"], lc["prior_strength"]
    conc = lc.get("concentration_share", 0.6)
    entangled = _entanglement(rows, lc["entanglement_threshold"])
    findings = []
    for outcome in OUTCOMES:
        usable = [r for r in rows if outcome in r["z"]]
        if len(usable) < 3:
            continue
        base_vals = [r["z"][outcome] for r in usable]
        base_mean = stats.mean(base_vals, [r["weight"] for r in usable])
        base_sd = stats.sd(base_vals) or 1.0
        adjusted = _adjusted_effects(rows, outcome, lc["ridge_lambda"])
        groups_by_dim: dict[str, dict[str, list[dict]]] = {}
        est_by: dict[tuple[str, str], dict] = {}
        for dim in DIMENSIONS:
            groups: dict[str, list[dict]] = defaultdict(list)
            for r in usable:
                if r["video"].get(dim) is not None:
                    groups[str(r["video"][dim])].append(r)
            if len(groups) < 2:
                continue
            groups_by_dim[dim] = groups
            for level, members in groups.items():
                est_by[(dim, level)] = stats.shrunk_level_estimate(
                    [m["z"][outcome] for m in members], [m["weight"] for m in members], base_mean, base_sd, k)
        for dim, groups in groups_by_dim.items():
            for level, members in groups.items():
                est = est_by[(dim, level)]
                adj = adjusted.get((dim, level))
                caveats = []
                if est["n"] < min_n:
                    caveats.append(f"only {est['n']} video(s); minimum is {min_n}")
                if any(m["outlier"] for m in members):
                    caveats.append(f"{sum(m['outlier'] for m in members)} outlier(s) down-weighted")
                confounded = False
                if adj is not None and abs(est["effect"]) > 0.1 and (adj * est["effect"] < 0 or abs(adj) < 0.4 * abs(est["effect"])):
                    confounded = True
                    caveats.append(f"effect shrinks or reverses after adjusting for other factors (adjusted {adj:+.2f})")
                for dim2 in groups_by_dim:
                    if dim2 == dim or len(members) < 2:
                        continue
                    counts = defaultdict(int)
                    for m in members:
                        counts[str(m["video"].get(dim2))] += 1
                    lv2, c = max(counts.items(), key=lambda x: x[1])
                    share = c / len(members)
                    other = est_by.get((dim2, lv2))
                    adj2 = adjusted.get((dim2, lv2))
                    if share < conc or not other or abs(other["effect"]) < 0.15 or other["effect"] * est["effect"] <= 0:
                        continue
                    # how concentrated is the other level in this one? (symmetry check)
                    back = sum(1 for m in groups_by_dim[dim2][lv2] if str(m["video"].get(dim)) == level) / max(1, len(groups_by_dim[dim2][lv2]))
                    caveats.append(f"{share:.0%} of these videos are {dim2}={lv2} (effect {other['effect']:+.2f}); "
                                   f"{back:.0%} of {lv2} videos use this {dim}")
                    if adj is not None and adj2 is not None and abs(adj2) > abs(adj):
                        confounded = True
                if entangled.get(dim):
                    caveats.append("entangled with " + ", ".join(f"{d} (V={v})" for d, v in entangled[dim]))
                    confounded = confounded or bool(adj is not None and abs(adj) < 0.5 * abs(est["effect"]))
                prob = est["prob_above_baseline"]
                findings.append({
                    "dimension": dim, "level": level, "outcome": outcome, "n": est["n"],
                    "n_effective": est["n_effective"], "raw_mean_z": est["raw_mean"], "effect": est["effect"],
                    "ci90": est["ci90"], "prob_above_baseline": prob, "adjusted_effect": adj,
                    "direction": "above" if est["effect"] > 0 else "below",
                    "confidence": stats.confidence_label(prob if est["effect"] > 0 else 1 - prob, est["n"], min_n),
                    "possibly_confounded": confounded, "caveats": caveats,
                })
    return findings


def actionable(findings: list[dict], cfg: dict, phase: dict, outcomes: tuple[str, ...] = ("composite",)) -> list[dict]:
    out = []
    for f in findings:
        if f["outcome"] not in outcomes or f["possibly_confounded"]:
            continue
        p = f["prob_above_baseline"] if f["effect"] > 0 else 1 - f["prob_above_baseline"]
        if f["n"] >= cfg["learning"]["min_samples_per_level"] and p >= phase["min_confidence_to_act"] \
                and f["confidence"] in ("moderate", "high"):
            out.append(f)
    return out


# ------------------------------------------------------- specialist views
def interaction_best(rows: list[dict], cfg: dict, outer: str, inner: str, outcome: str = "composite") -> dict:
    """Best `inner` level within each `outer` level (e.g. best hook per pillar). Shrunk, sample-gated."""
    min_n, k = cfg["learning"]["min_samples_per_level"], cfg["learning"]["prior_strength"]
    out = {}
    for o in sorted({str(r["video"].get(outer)) for r in rows}):
        sub = [r for r in rows if str(r["video"].get(outer)) == o and outcome in r["z"]]
        if len(sub) < min_n:
            out[o] = {"status": f"insufficient data ({len(sub)} videos)"}
            continue
        base = stats.mean([r["z"][outcome] for r in sub])
        levels = defaultdict(list)
        for r in sub:
            levels[str(r["video"].get(inner))].append(r)
        ranked = []
        for lv, mem in levels.items():
            est = stats.shrunk_level_estimate([m["z"][outcome] for m in mem], [m["weight"] for m in mem], base, 1.0, k)
            ranked.append((est["shrunk_mean"], lv, est["n"], est["prob_above_baseline"]))
        ranked.sort(reverse=True)
        best = ranked[0]
        out[o] = {"best": best[1], "n": best[2], "prob_above_pillar_avg": round(best[3], 2),
                  "status": "tentative" if best[2] < min_n else "supported",
                  "ranking": [(lv, n, round(m, 2)) for m, lv, n, _ in ranked]}
    return out


def duration_intelligence(rows: list[dict], cfg: dict) -> dict:
    """Per storytelling format: which duration bucket retains best (no universal 'shorter is better')."""
    return interaction_best(rows, cfg, "storytelling_format", "duration_bucket", "retention")


def segment_diagnostics(rows: list[dict], cfg: dict) -> dict:
    loss = defaultdict(list)
    early = []
    for r in rows:
        d = r.get("retention_diag") or {}
        for t, v in (d.get("loss_per_second_by_segment_type") or {}).items():
            loss[t].append(v)
        if d.get("early_dropoff") is not None:
            early.append(d["early_dropoff"])
    summary = {t: {"mean_loss_per_s": stats.mean(v), "n": len(v)} for t, v in loss.items()}
    flags = []
    min_n = cfg["learning"]["min_samples_per_level"]
    if "explanation" in summary and "example" in summary and summary["explanation"]["n"] >= min_n:
        e, x = summary["explanation"]["mean_loss_per_s"], summary["example"]["mean_loss_per_s"]
        if e > 1.3 * x:
            flags.append({"flag": "explanations_lose_viewers", "explanation_loss": e, "example_loss": x,
                          "detail": f"viewers leave {e / x:.1f}x faster during explanation segments than during examples"})
    if early and stats.mean(early) > 0.30 and len(early) >= min_n:
        flags.append({"flag": "high_early_dropoff", "mean_early_dropoff": stats.mean(early),
                      "detail": f"on average {stats.mean(early):.0%} of the starting audience is gone by 10% of the video"})
    return {"segments": summary, "mean_early_dropoff": stats.mean(early) if early else None, "flags": flags}


def topic_intelligence(rows: list[dict], findings: list[dict]) -> dict:
    by = defaultdict(dict)
    for f in findings:
        if f["dimension"] == "content_pillar":
            by[f["level"]][f["outcome"]] = f
    out = {}
    for pillar, fs in by.items():
        def tag(o):
            f = fs.get(o)
            return None if not f else {"effect": round(f["effect"], 2), "confidence": f["confidence"], "n": f["n"]}
        out[pillar] = {"attracts": tag("reach"), "retains": tag("retention"), "subscribers": tag("subscriber_conversion"),
                       "comments": tag("comment_rate"), "overall": tag("composite")}
    topics_done = defaultdict(list)
    for r in rows:
        topics_done[r["video"]["content_pillar"]].append(r["video"]["topic"])
    return {"pillars": out, "topics_covered": dict(topics_done)}


# ------------------------------------------------------------------ main
def analyse(db: Database, cfg: dict, window: str | None = None, include_synthetic: bool = False,
            record: bool = True) -> dict[str, Any]:
    window = window or cfg["learning"]["primary_window"]
    rows = build_dataset(db, cfg, window, include_synthetic)
    n = len(rows)
    phase = current_phase(cfg, n)
    result: dict[str, Any] = {"window": window, "n_videos": n, "phase": phase["name"],
                              "synthetic": include_synthetic, "rows": rows}
    if n < 3:
        result.update(findings=[], actionable=[], unknowns=["Not enough published videos with a "
                      f"{window} snapshot to analyse anything ({n})."], baseline={})
        return result
    _score(rows, cfg)
    _cohorts(rows, cfg["learning"]["min_samples_per_level"])
    rows.sort(key=lambda r: r["video"]["published_at"])
    comp = [r["z"]["composite"] for r in rows]
    ma = stats.moving_average(comp, cfg["learning"]["moving_average_window"])
    for r, m in zip(rows, ma):
        r["moving_avg"] = m
    findings = factor_effects(rows, cfg)
    act = actionable(findings, cfg, phase)
    raw_baseline = {k: stats.median([r["metrics"][k] for r in rows if r["metrics"].get(k) is not None])
                    for k in ("views", "retention", "subscriber_conversion", "engaged_rate", "viewed_rate", "comment_rate")
                    if any(r["metrics"].get(k) is not None for r in rows)}
    unknowns = []
    for dim in DIMENSIONS:
        levels = [f for f in findings if f["dimension"] == dim and f["outcome"] == "composite"]
        thin = [f["level"] for f in levels if f["n"] < cfg["learning"]["min_samples_per_level"]]
        if thin:
            unknowns.append(f"{DIMENSIONS[dim]}: too few videos to judge {', '.join(thin)}.")
        conf = [f["level"] for f in levels if f["possibly_confounded"]]
        if conf:
            unknowns.append(f"{DIMENSIONS[dim]}: apparent effect of {', '.join(conf)} may be caused by other factors.")
    if not any(r["metrics"].get("viewed_rate") is not None for r in rows):
        unknowns.append("Viewed-vs-swiped-away is unavailable (Studio-only metric); import Studio CSV exports to learn hook stopping power.")
    if not any(r.get("retention_diag") for r in rows):
        unknowns.append("No retention curves yet; segment-level pacing advice is unavailable.")
    result.update(
        findings=findings, actionable=act, baseline=raw_baseline,
        hook_by_pillar=interaction_best(rows, cfg, "content_pillar", "hook_type"),
        format_by_pillar=interaction_best(rows, cfg, "content_pillar", "storytelling_format"),
        duration=duration_intelligence(rows, cfg), segments=segment_diagnostics(rows, cfg),
        topics=topic_intelligence(rows, findings), unknowns=unknowns,
        trend={"first_ma": ma[0], "last_ma": ma[-1]},
        outliers=[r["video"]["video_id"] for r in rows if r["outlier"]],
    )
    if record:
        db.record_analysis_run(phase["name"], n, window, {
            "actionable": [(f["dimension"], f["level"], round(f["effect"], 3), f["confidence"]) for f in act],
            "unknowns": unknowns, "synthetic": include_synthetic})
    return result


def top_and_bottom(result: dict, k: int = 5) -> tuple[list[dict], list[dict]]:
    rows = [r for r in result.get("rows", []) if "z" in r]
    ranked = sorted(rows, key=lambda r: r["cohort"]["relative_composite"] if r.get("cohort") else r["z"]["composite"], reverse=True)
    return ranked[:k], ranked[-k:][::-1]


def fmt_effect(x: float | None) -> str:
    return "n/a" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:+.2f}"
