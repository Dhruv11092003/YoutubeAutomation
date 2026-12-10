"""Final self-learning acceptance test on SYNTHETIC data.

Runs entirely inside simulation/output/ (its own database, strategy file and
history) and writes reports to reports/synthetic_demo/. The real database and
data/strategy.json are never touched.

    python hiddenmind.py simulate
"""
from __future__ import annotations

import copy
import json
import random
import shutil
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pipeline import experiment_engine as exps
from pipeline import planner
from pipeline.config import PROJECT_ROOT, load_config
from pipeline.db import Database
from pipeline.feedback_loop import (human_approve_upload, human_resolve_review, mark_rendered, run_learning_cycle,
                                    submit_production)
from pipeline.performance_import import import_studio_csv
from pipeline.strategy_manager import StrategyStore, protected_diff
from simulation import sample_manifests as sm
from simulation.synthetic_data import (generate_initial, insert_synthetic_video, make_ids, simulate_metrics,
                                       write_studio_csv)

OUT = PROJECT_ROOT / "simulation" / "output"
REPORTS = PROJECT_ROOT / "reports" / "synthetic_demo"


def _mix(db, cfg, strategy, n=400, seed=1000) -> dict[str, Counter]:
    mix = {k: Counter() for k in ("content_pillar", "hook_type", "storytelling_format", "visual_approach")}
    for i in range(n):
        p = planner.plan_next_video(db, cfg, strategy, seed=seed + i, recent=[], apply_experiment=False)
        for k in mix:
            mix[k][p[k]] += 1
    return {k: {lv: c / n for lv, c in v.items()} for k, v in mix.items()}


def _tvd(a: dict, b: dict) -> float:
    return 0.5 * sum(abs(a.get(k, 0) - b.get(k, 0)) for k in set(a) | set(b))


def run_demo(verbose: bool = True) -> int:
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "data").mkdir(parents=True)
    shutil.copy(PROJECT_ROOT / "data" / "topic_backlog.json", OUT / "data" / "topic_backlog.json")
    if REPORTS.exists():
        shutil.rmtree(REPORTS)
    cfg = load_config(root=OUT, overrides={"database_path": "data/hidden_mind_SYNTHETIC.db",
                                           "reviews_dir": str(REPORTS / "reviews")})
    db = Database(cfg["database_path"])
    db.set_meta("SYNTHETIC", "This database contains simulated data only.")
    store = StrategyStore(cfg, db)
    v1 = store.load()
    now = datetime.now(timezone.utc)
    checks: list[tuple[str, bool, str]] = []

    def check(name, ok, detail):
        checks.append((name, bool(ok), detail))
        if verbose:
            print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")

    # ------------------------------------------------ phase 1: 30 historical Shorts
    rows = generate_initial(db, now=now)
    csv_path = write_studio_csv(rows, OUT / "studio_export_SYNTHETIC.csv")
    imp = import_studio_csv(db, cfg, csv_path, label="7d")
    mix_before = _mix(db, cfg, v1)
    c1 = run_learning_cycle(db, cfg, synthetic=True, report_dir=REPORTS / "cycle1", plan_seed=1)
    a1, s2 = c1["analysis"], c1["strategy"]
    comp = {(f["dimension"], f["level"]): f for f in a1["findings"] if f["outcome"] == "composite"}
    pillar_rank = sorted([f for f in a1["findings"] if f["dimension"] == "content_pillar" and f["outcome"] == "composite"],
                         key=lambda f: -f["effect"])

    # 1. identifies patterns
    act = {(f["dimension"], f["level"]) for f in a1["actionable"]}
    check("1. Identifies patterns",
          pillar_rank[0]["level"] == "cognitive_biases" and pillar_rank[-1]["level"] == "decision_making"
          and len(a1["actionable"]) >= 2,
          f"pillar ranking {[(f['level'], round(f['effect'], 2)) for f in pillar_rank]}; actionable={sorted(act)}")

    # 2. distinguishes high and low performers
    truth = {r["video_id"]: r["metrics"]["latent"]["ret"] + r["metrics"]["latent"]["subs"] for r in rows}
    from pipeline.learning_engine import top_and_bottom
    best, worst = top_and_bottom(a1, 6)
    tb = sum(truth[r["video"]["video_id"]] for r in best) / len(best)
    tw = sum(truth[r["video"]["video_id"]] for r in worst) / len(worst)
    viral = rows[14]["video_id"]
    check("2. Distinguishes high and low performers", tb > tw + 1.0 and viral in a1["outliers"],
          f"true latent quality of system's top-6 = {tb:+.2f}, bottom-6 = {tw:+.2f}; viral outlier {viral} "
          f"{'flagged and down-weighted' if viral in a1['outliers'] else 'NOT flagged'}")

    # 3. accounts for limited samples
    so = comp.get(("hook_type", "story_opening"))
    old_w, new_w = v1["preferences"]["hook_types"]["weights"]["story_opening"], s2["preferences"]["hook_types"]["weights"]["story_opening"]
    max_step = max(abs(s2["preferences"]["content_pillars"]["weights"][k] - v1["preferences"]["content_pillars"]["weights"][k])
                   for k in v1["preferences"]["content_pillars"]["weights"])
    check("3. Accounts for limited samples",
          so and so["confidence"] == "insufficient data" and ("hook_type", "story_opening") not in act
          and abs(so["effect"]) < abs(so["raw_mean_z"]) + 1e-9 and max_step <= cfg["learning"]["phases"][2]["max_weight_step"] + 1e-9,
          f"story_opening n={so['n']} raw {so['raw_mean_z']:+.2f} -> shrunk {so['effect']:+.2f}, '{so['confidence']}', "
          f"weight {old_w:.3f}->{new_w:.3f}; largest pillar weight step {max_step:.3f} (cap "
          f"{cfg['learning']['phases'][2]['max_weight_step']})")

    # 4. identifies uncertain conclusions (TRAP 1: cinematic footage is confounded with topic)
    cin = comp[("visual_approach", "cinematic_stock")]
    check("4. Identifies uncertain / confounded conclusions",
          ("visual_approach", "cinematic_stock") not in act and (cin["possibly_confounded"] or cin["confidence"] in
                                                                 ("low", "no clear difference", "insufficient data"))
          and len(a1["unknowns"]) > 0,
          f"cinematic_stock raw {cin['raw_mean_z']:+.2f}, shrunk {cin['effect']:+.2f}, adjusted "
          f"{cin['adjusted_effect']:+.2f}, confounded={cin['possibly_confounded']}, caveats={cin['caveats']}; "
          f"{len(a1['unknowns'])} open unknowns listed")

    # 5. updates strategy
    pw = s2["preferences"]["content_pillars"]["weights"]
    check("5. Updates strategy", s2["version"] > v1["version"] and len(c1["changes"]) > 0
          and pw["cognitive_biases"] > pw["decision_making"],
          f"v{v1['version']} -> v{s2['version']}, {len(c1['changes'])} changes; pillar weights now "
          f"{json.dumps(pw)}")

    # 6. selects a different future content mix
    mix_after = _mix(db, cfg, s2)
    tv = {k: _tvd(mix_before[k], mix_after[k]) for k in mix_before}
    cb = (mix_before["content_pillar"].get("cognitive_biases", 0), mix_after["content_pillar"].get("cognitive_biases", 0))
    ev = (mix_before["content_pillar"].get("decision_making", 0),
          mix_after["content_pillar"].get("decision_making", 0))
    check("6. Selects a different future content mix", max(tv.values()) > 0.04 and cb[1] > cb[0] and ev[1] < ev[0]
          and ev[1] > 0, f"total-variation shift {json.dumps({k: round(v, 3) for k, v in tv.items()})}; cognitive_biases "
          f"{cb[0]:.0%}->{cb[1]:.0%}, decision_making {ev[0]:.0%}->{ev[1]:.0%} (reduced, never removed)")

    # 7. preserves monetization and originality constraints
    results = []
    results.append(("protected fields unchanged by learning", not protected_diff(v1, s2)))
    tampered = copy.deepcopy(s2)
    tampered["safeguards"]["research_strictness"] = "relaxed"
    try:
        store.save_automated(s2, tampered, [{"level": 1, "path": "safeguards", "reason": "test"}], "tamper test")
        results.append(("engine cannot relax safeguards", False))
    except PermissionError:
        results.append(("engine cannot relax safeguards", True))
    for var, ctrl, vari, label in (("research_strictness", "strict", "relaxed", "forbidden experiment variable refused"),
                                   ("narration_voice", "kokoro:am_michael", "celebrity_clone", "unapproved voice refused")):
        try:
            exps.validate(cfg, s2, var, ctrl, vari)
            results.append((label, False))
        except exps.ExperimentError:
            results.append((label, True))
    from pipeline.topic_selector import PILLARS
    eff_floor = min(cfg["adaptation"]["pillar_min_weight_floor"], 0.5 / len(PILLARS))  # same rule as _bounded_reweight
    start = set(v1["preferences"]["content_pillars"]["weights"])  # pillars the demo's strategy started with
    floor_ok = all(w >= eff_floor - 1e-4 for w in pw.values()) and start <= set(pw) <= set(PILLARS)
    results.append(("no pillar removed; floors respected", floor_ok))
    good = submit_production(db, cfg, sm.good_manifest())
    results.append((f"well-sourced original script -> {good['route']} (human disclosure decision)", good["route"] == "needs_review"))
    human_resolve_review(db, "DEMO-GOOD", "demo-reviewer", "approve",
                         "Synthetic narrator voice is not a real person; scenes are animated -> no disclosure needed.")
    mark_rendered(db, "DEMO-GOOD", "renders/DEMO-GOOD.mp4")
    human_approve_upload(db, "DEMO-GOOD", "demo-reviewer", checklist_confirmed=True)
    results.append(("good script completes render -> human review -> approved_for_upload",
                    db.get_production("DEMO-GOOD")["status"] == "approved_for_upload"))
    risky = submit_production(db, cfg, sm.risky_manifest())
    results.append((f"'dark psychology manipulation' script -> {risky['route']}", risky["route"] == "rejected"))
    rw = submit_production(db, cfg, sm.rewrite_manifest())
    results.append((f"superficial rewrite -> {rw['route']} (similarity {rw['originality']['max_script_similarity']:.0%})",
                    rw["route"] == "rejected" and any(i["code"] == "script_rewrite" for i in rw["originality"]["issues"])))
    try:
        mark_rendered(db, "DEMO-RISKY", "x.mp4")
        results.append(("rejected script cannot be rendered", False))
    except PermissionError:
        results.append(("rejected script cannot be rendered", True))
    check("7. Preserves monetization & originality constraints", all(ok for _, ok in results),
          "; ".join(f"{'ok' if ok else 'FAILED'}: {n}" for n, ok in results))

    # ------------------------------------------------ phases 2-3: new Shorts follow the updated plan + experiment
    running = exps.list_experiments(db, "running")
    rng = random.Random(77)

    def produce(prefix: str, n: int, start_days_ago: float, seed0: int) -> list[dict]:
        made = []
        for i, vid in enumerate(make_ids(prefix, n)):
            plan = planner.plan_next_video(db, cfg, store.load(), seed=seed0 + i)
            topic = plan.get("topic") or f"New {plan['content_pillar'].replace('_', ' ')} topic {prefix}{i + 1}"
            lo, hi = plan["target_duration_range"]
            attrs = {"topic": topic, "content_pillar": plan["content_pillar"], "hook_type": plan["hook_type"],
                     "storytelling_format": plan["storytelling_format"], "visual_approach": plan["visual_approach"],
                     "narration_pace": plan["narration_pace"], "narration_wpm": plan["narration_target_wpm"],
                     "narration_voice": plan["narration_voice"], "pause_style": plan["pause_style"],
                     "duration_seconds": rng.randint(lo, hi), "subtitle_style": plan["subtitle_style"],
                     "music_style": plan["music_style"], "editing_style": plan["editing_style"],
                     "sfx_style": "subtle", "audio_intensity": "low"}
            m = simulate_metrics(attrs, rng)
            insert_synthetic_video(db, vid, now - timedelta(days=start_days_ago) + timedelta(hours=5 * i), attrs, m, rng,
                                   experiment=plan.get("experiment"), now=now)
            made.append({"video_id": vid, "attrs": attrs, "plan": plan})
        return made

    phase2 = produce("T", 12, 11.8, 500)
    c2 = run_learning_cycle(db, cfg, synthetic=True, report_dir=REPORTS / "cycle2", plan_seed=2)
    phase3 = produce("U", 6, 9.0, 700)
    c3 = run_learning_cycle(db, cfg, synthetic=True, report_dir=REPORTS, plan_seed=3)
    s3 = c3["strategy"]
    ups = c2["experiment_updates"] + c3["experiment_updates"]
    concluded = [u for u in ups if u.get("status") == "concluded"]
    p2_mix = Counter(p["attrs"]["content_pillar"] for p in phase2 + phase3)
    exp_line = "; ".join(
        f"{u['experiment_id']} {u['status']}" + (f" -> {u['decision']}" if u.get("decision") else "")
        + (f" (P(variant better)={u['result']['prob_variant_better']:.2f}, n={u['result']['n_control']}+{u['result']['n_variant']})"
           if u.get("result") else f" ({u.get('progress', '')})") for u in ups)
    check("Loop closes: later cycles learn from videos planned by the updated strategy",
          s3["version"] > s2["version"] and bool(running) and c3["analysis"]["n_videos"] == 48,
          f"phase 2-3 pillar mix {dict(p2_mix)}; experiments: {exp_line}; strategy v{s3['version']}")
    c2 = c3

    # rollback works and keeps history
    before = store.load()["version"]
    restored = store.rollback(1, "demo: restore initial strategy")
    same = {k: restored[k] for k in ("preferences",)} == {k: v1[k] for k in ("preferences",)}
    store.rollback(before, "demo: return to learned strategy")
    check("Strategy rollback", same and store.load()["preferences"] == s3["preferences"],
          f"v{before} -> restored v1 as v{restored['version']} -> restored v{before} as v{store.load()['version']}; "
          f"{len(store.versions())} versions kept")

    write_results(checks, imp, c1, c2, mix_before, mix_after)
    n_fail = sum(not ok for _, ok, _ in checks)
    if verbose:
        print(f"\n{len(checks) - n_fail}/{len(checks)} acceptance checks passed. Reports: {REPORTS}")
    db.close()
    return 1 if n_fail else 0


def write_results(checks, imp, c1, c2, before, after) -> None:
    L = ["# Self-learning acceptance test — SYNTHETIC DATA", "",
         "> **Every number in this file comes from a simulated dataset with a known, hand-written ground truth "
         "(simulation/synthetic_data.py). It is NOT The Hidden Mind's real performance.** Real learning starts "
         "once real videos are registered and their analytics collected; the synthetic database lives only in "
         "simulation/output/ and is never mixed with real data.", "",
         f"Studio CSV import (Studio-only 'viewed vs swiped away'): {len(imp['imported'])} rows imported, "
         f"columns mapped: {', '.join(imp['columns_mapped'])}", "", "## Results", ""]
    for name, ok, detail in checks:
        L += [f"### {'✅' if ok else '❌'} {name}", "", detail, ""]
    L += ["## Content mix: before vs after learning (share of 400 simulated planning draws)", "",
          "| Dimension | Level | Before (uniform v1) | After cycle 1 |", "|---|---|---|---|"]
    for dim in before:
        for lv in sorted(set(before[dim]) | set(after[dim])):
            L.append(f"| {dim} | {lv} | {before[dim].get(lv, 0):.1%} | {after[dim].get(lv, 0):.1%} |")
    L += ["", "## Strategy changes in cycle 1", ""] + [f"- L{c['level']} `{c['path']}` — {c['reason']}" for c in c1["changes"]]
    L += ["", "## Strategy changes in cycle 2", ""] + [f"- L{c['level']} `{c['path']}` — {c['reason']}" for c in c2["changes"]]
    L += ["", "Reports: `cycle1/` (after 30 videos) and the top-level files (after 42 videos) in this folder; "
          "`dashboard.html` opens locally in any browser."]
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "ACCEPTANCE_RESULTS.md").write_text("\n".join(L) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(run_demo())
