"""Weekly / monthly Markdown reports and a local, dependency-free HTML dashboard."""
from __future__ import annotations

import html
import json
from datetime import date
from pathlib import Path
from typing import Any

from . import experiment_engine as exps
from .db import Database
from .learning_engine import DIMENSIONS, OUTCOMES, fmt_effect, top_and_bottom

SYNTH_BANNER = ("> **SYNTHETIC DATA — SIMULATION ONLY.** Every number below comes from a generated dataset used to "
                "demonstrate the learning engine. None of it describes The Hidden Mind's real channel.")


def _label(r: dict) -> str:
    v = r["video"]
    return f"{v.get('title') or v['topic']} ({v['video_id']})"


def five_questions(a: dict, changes: list[dict]) -> dict[str, list[str]]:
    act = a.get("actionable", [])
    pos = [f for f in act if f["effect"] > 0]
    neg = [f for f in act if f["effect"] < 0]
    conf = [f for f in a.get("findings", []) if f["possibly_confounded"] and f["outcome"] == "composite" and abs(f["effect"]) > 0.2]
    out = {
        "What are viewers responding to?": [f"{DIMENSIONS[f['dimension']]} = **{f['level']}** ({OUTCOMES[f['outcome']]} "
                                            f"{f['effect']:+.2f} SD, {f['confidence']} confidence, n={f['n']})" for f in pos]
        or ["No pattern is strong enough yet to say."],
        "What are viewers ignoring?": [f"{DIMENSIONS[f['dimension']]} = **{f['level']}** ({OUTCOMES[f['outcome']]} "
                                       f"{f['effect']:+.2f} SD, {f['confidence']} confidence, n={f['n']})" for f in neg]
        or ["No consistent under-performer identified yet."],
        "Why might the difference exist?": [],
        "What should we change in the next videos?": [f"{c['path']}: {c['reason']}" for c in changes if c.get("path") != "learning_phase"]
        or ["No strategy change this cycle (evidence below the action threshold)."],
        "How can we improve without sacrificing originality, accuracy or monetization suitability?": [
            "All changes are bounded Level-1 reweights; no level is ever removed automatically and safeguards are protected fields.",
            "Winning styles are varied, not copied (originality engine rejects repeated sequences, hooks and rewrites).",
            "Every planned video still passes research, advertiser, copyright, disclosure and editorial gates before render.",
        ],
    }
    seg = (a.get("segments") or {}).get("flags", [])
    why = out["Why might the difference exist?"]
    for f in seg:
        why.append(f"Retention curves: {f['detail']}.")
    for f in pos[:3]:
        if f["adjusted_effect"] is not None:
            why.append(f"{f['level']} keeps an adjusted effect of {f['adjusted_effect']:+.2f} after controlling for the other "
                       "factors — consistent with a real contribution, but still an association, not proof of cause.")
    for f in conf[:4]:
        why.append(f"Apparent effect of {f['level']} ({DIMENSIONS[f['dimension']]}) is probably explained by other choices "
                   f"made at the same time: {'; '.join(f['caveats'])}.")
    if not why:
        why.append("Not enough evidence to propose explanations yet.")
    return out


def _evidence_table(findings: list[dict], outcome: str = "composite") -> list[str]:
    rows = [f for f in findings if f["outcome"] == outcome]
    rows.sort(key=lambda f: (f["dimension"], -f["effect"]))
    L = ["| Factor | Level | n | Shrunk effect (SD) | 90% interval | Adjusted | Confidence | Caveats |",
         "|---|---|---|---|---|---|---|---|"]
    for f in rows:
        L.append(f"| {DIMENSIONS[f['dimension']]} | {f['level']} | {f['n']} | {f['effect']:+.2f} | "
                 f"{f['ci90'][0]:+.2f} … {f['ci90'][1]:+.2f} | {fmt_effect(f['adjusted_effect'])} | {f['confidence']}"
                 f"{' ⚠ confounded?' if f['possibly_confounded'] else ''} | {'; '.join(f['caveats']) or '—'} |")
    return L


def weekly_report(db: Database, cfg: dict, a: dict, changes: list[dict], exp_updates: list[dict], path: Path) -> Path:
    L = [f"# The Hidden Mind — weekly performance report", "", f"Generated {date.today().isoformat()} · "
         f"window **{a['window']}** (videos compared at the same age) · **{a['n_videos']}** videos · "
         f"learning phase **{a['phase']}**", ""]
    if a.get("synthetic"):
        L += [SYNTH_BANNER, ""]
    if a["n_videos"] < 3:
        L += ["Not enough data yet. " + " ".join(a.get("unknowns", []))]
        path.write_text("\n".join(L) + "\n", encoding="utf-8")
        return path
    b = a.get("baseline", {})
    L += ["## Channel baseline (medians)", "",
          f"- Views: {b.get('views', 0):,.0f} · Avg % viewed: {b.get('retention', 0):.1f}% · "
          f"Net subs / 1k views: {b.get('subscriber_conversion', 0):.2f} · Engaged-view rate: "
          f"{(b.get('engaged_rate') or 0):.0%}" + (f" · Viewed (vs swiped): {b['viewed_rate']:.1f}%" if b.get("viewed_rate") else ""),
          f"- Composite moving average: {a['trend']['first_ma']:+.2f} → {a['trend']['last_ma']:+.2f}", ""]
    q = five_questions(a, changes)
    best, worst = top_and_bottom(a, 5)
    L += ["## 1. What worked", ""]
    L += [f"- {x}" for x in q["What are viewers responding to?"]]
    L += ["", "Top videos relative to similar videos (cohort-adjusted):", ""]
    L += [f"- {_label(r)} — {r['cohort']['relative_composite']:+.2f} vs {r['cohort']['name']} (n={r['cohort']['size']})"
          + (" · outlier, down-weighted" if r["outlier"] else "") for r in best]
    L += ["", "## 2. What did not work", ""]
    L += [f"- {x}" for x in q["What are viewers ignoring?"]]
    L += ["", "Weakest videos relative to similar videos:", ""]
    L += [f"- {_label(r)} — {r['cohort']['relative_composite']:+.2f} vs {r['cohort']['name']}"
          + (" · outlier, down-weighted" if r["outlier"] else "") for r in worst]
    L += ["", "## 3. Evidence", "",
          "Effects are empirical-Bayes estimates in standard deviations of the composite score, shrunk toward the "
          "channel baseline (small samples stay near zero). *Adjusted* = ridge regression controlling for all other "
          "factors at once. These are associations, not causal proof.", ""]
    L += _evidence_table(a["findings"])
    L += ["", "### Why might the difference exist?", ""] + [f"- {x}" for x in q["Why might the difference exist?"]]
    L += ["", "## 4. What changed in the strategy", ""]
    real = [c for c in changes]
    L += [f"- **L{c['level']}** `{c['path']}` — {c['reason']}" for c in real] or ["- No changes this cycle."]
    L += ["", "## 5. What should be tested next", ""]
    for e in exps.list_experiments(db, "running"):
        L.append(f"- **Running** {e['experiment_id']} {e['name']}: {e['control']} vs {e['variant']} — {e['hypothesis']}")
    for u in exp_updates:
        if u.get("status") == "collecting":
            L.append(f"  - progress: {u['progress']}")
        if u.get("status") == "concluded":
            L.append(f"- **Concluded** {u['experiment_id']}: {u['decision']} (P(variant better) = "
                     f"{u['result']['prob_variant_better']:.2f})")
    for e in exps.list_experiments(db, "proposed")[:5]:
        L.append(f"- Queued {e['experiment_id']} {e['name']} ({e['origin']})")
    L += ["", "## 6. What the system still does not know", ""] + [f"- {u}" for u in a.get("unknowns", [])]
    L += ["", "## The five questions", ""]
    for k, v in q.items():
        L += [f"**{k}**", ""] + [f"- {x}" for x in v] + [""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(L) + "\n", encoding="utf-8")
    return path


def monthly_report(db: Database, cfg: dict, a: dict, strategy: dict, store, path: Path) -> Path:
    L = ["# The Hidden Mind — monthly strategy report", "", f"Generated {date.today().isoformat()} · strategy "
         f"**v{strategy['version']}** · phase **{strategy.get('learning_phase')}** · data: {strategy.get('data_source')}", ""]
    if a.get("synthetic"):
        L += [SYNTH_BANNER, ""]
    prefs = strategy["preferences"]
    L += ["## Current learned preferences", ""]
    for key, title in (("content_pillars", "Content pillars"), ("hook_types", "Hooks"), ("storytelling_formats", "Storytelling"),
                       ("visual_approaches", "Visuals"), ("editing_styles", "Editing"), ("music_styles", "Music"),
                       ("subtitle_styles", "Subtitles")):
        block = prefs[key]
        L += [f"### {title}", "", "| Level | Weight | Confidence |", "|---|---|---|"]
        for lv, w in sorted(block["weights"].items(), key=lambda x: -x[1]):
            L.append(f"| {lv} | {w:.1%} | {block['confidence'].get(lv, '—')} |")
        L.append("")
    if prefs["hook_types"].get("by_pillar"):
        L += ["Best-supported hook per pillar: " + ", ".join(f"{p} → {h}" for p, h in prefs["hook_types"]["by_pillar"].items()), ""]
    n = prefs["narration"]
    L += ["### Narration", "", f"- Primary voice `{n['primary_voice']}`, approved fallback `{n['fallback_voice']}`, target "
          f"{n['target_wpm']} wpm, pauses: {n['pause_style']}", "", "### Duration", ""]
    L += [f"- {f}: {r[0]}–{r[1]} s" for f, r in prefs["duration"]["by_format"].items()]
    sg = prefs["script_guidelines"]
    L += ["", "### Script & visual guidelines", "", f"- Explanations ≤ {sg['max_explanation_seconds']} s; first example by "
          f"{sg['first_example_by_second']} s; hook ≤ {sg['hook_max_seconds']} s",
          f"- Scene matching: {prefs['visual_guidelines']['scene_matching']}; max stock share "
          f"{prefs['visual_guidelines']['max_stock_share']:.0%}; vary winning style: "
          f"{prefs['visual_guidelines']['prefer_variations_of_winning_style']}", ""]
    L += ["## Strategy version history", ""]
    for nte in strategy.get("notes", [])[-10:]:
        L.append(f"- v{nte['version']} · {nte['at']} · {nte['note']}")
    L += ["", "## Changes logged (most recent first)", ""]
    for c in db.strategy_changes(25):
        L.append(f"- v{c['version']} L{c['level']} `{c['path']}` [{c['status']}] — {c['reason']}")
    L += ["", "## Experiments", ""]
    for e in exps.list_experiments(db):
        res = e.get("result") or {}
        L.append(f"- {e['experiment_id']} **{e['name']}** [{e['status']}] {e['control']} vs {e['variant']}"
                 + (f" → {e['decision']} (P={res.get('prob_variant_better', 0):.2f})" if e.get("decision") else ""))
    L += ["", "## Waiting for your approval (Level 3)", ""]
    pend = [p for p in store.pending() if p["status"] == "pending"]
    L += [f"- {p['id']} {p['kind']}: {p['summary']}" for p in pend] or ["- Nothing."]
    L += ["", "## Safeguards (protected — not modifiable by the learning engine)", ""]
    L += [f"- {k}: {v}" for k, v in strategy["safeguards"].items()]
    L += [f"- {k}: {v}" for k, v in strategy["permissions"].items()]
    L += ["", "## What the system still does not know", ""] + [f"- {u}" for u in a.get("unknowns", [])]
    L += ["", "Rollback: `python hiddenmind.py strategy rollback <version>` restores any earlier version as a new version."]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(L) + "\n", encoding="utf-8")
    return path


# ------------------------------------------------------------------- HTML
CSS = """
:root{color-scheme:light;--page:#f9f9f7;--surface:#fcfcfb;--ink:#0b0b0b;--ink2:#52514e;--muted:#898781;--grid:#e6e5e0;
--pos:#2a78d6;--neg:#e34948;--neutral:#c9c8c2;--s1:#2a78d6;--s2:#eb6834;--warn-bg:#fff6dc;--warn-ink:#6b4a00;--border:#e6e5e0}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){color-scheme:dark;--page:#0d0d0d;--surface:#1a1a19;--ink:#f0efec;
--ink2:#c3c2b7;--muted:#898781;--grid:#2c2c2a;--pos:#3987e5;--neg:#e66767;--neutral:#4a4a46;--s1:#3987e5;--s2:#d95926;
--warn-bg:#3a2e0b;--warn-ink:#f5d58a;--border:#2c2c2a}}
:root[data-theme="dark"]{color-scheme:dark;--page:#0d0d0d;--surface:#1a1a19;--ink:#f0efec;--ink2:#c3c2b7;--muted:#898781;
--grid:#2c2c2a;--pos:#3987e5;--neg:#e66767;--neutral:#4a4a46;--s1:#3987e5;--s2:#d95926;--warn-bg:#3a2e0b;--warn-ink:#f5d58a;--border:#2c2c2a}
*{box-sizing:border-box}body{margin:0;background:var(--page);color:var(--ink);font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}
main{max-width:1120px;margin:0 auto;padding:24px 16px 64px}h1{font-size:26px;margin:0 0 4px}h2{font-size:18px;margin:36px 0 10px}
.sub{color:var(--ink2);margin:0 0 16px}.banner{background:var(--warn-bg);color:var(--warn-ink);padding:12px 14px;border-radius:8px;margin:12px 0;font-weight:600}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px}
.tile{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:14px}.tile b{display:block;font-size:24px}
.tile span{color:var(--ink2);font-size:13px}.card{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:16px;margin:10px 0;overflow-x:auto}
.grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,460px),1fr));gap:12px}
table{border-collapse:collapse;width:100%;font-size:13.5px}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--border);vertical-align:top}
th{color:var(--ink2);font-weight:600}th.num,td.num{text-align:right;font-variant-numeric:tabular-nums}
svg text{fill:var(--ink2);font-size:12px}svg .axis{stroke:var(--grid)}svg .zero{stroke:var(--muted);stroke-dasharray:3 3}
.legend{display:flex;gap:16px;flex-wrap:wrap;color:var(--ink2);font-size:13px;margin:4px 0 8px}.legend i{display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:6px;vertical-align:-1px}
details summary{cursor:pointer;color:var(--ink2);font-size:13px;margin-top:6px}ul{padding-left:20px}li{margin:3px 0}
#tip{position:fixed;pointer-events:none;background:var(--ink);color:var(--surface);padding:6px 8px;border-radius:6px;font-size:12.5px;display:none;max-width:280px;z-index:9}
.hit{fill:transparent;cursor:default}code{font-size:12.5px}
"""

JS = """
const tip=document.getElementById('tip');
document.querySelectorAll('[data-tip]').forEach(el=>{
 el.addEventListener('mousemove',e=>{tip.textContent=el.dataset.tip;tip.style.display='block';
  const x=Math.min(e.clientX+14,innerWidth-290);tip.style.left=x+'px';tip.style.top=(e.clientY+14)+'px'});
 el.addEventListener('mouseleave',()=>tip.style.display='none');});
"""


def _e(s: Any) -> str:
    return html.escape(str(s))


def _forest(findings: list[dict], dim: str, outcome: str = "composite", min_n: int = 4) -> str:
    rows = sorted([f for f in findings if f["dimension"] == dim and f["outcome"] == outcome], key=lambda f: -f["effect"])
    if not rows:
        return "<p class='sub'>No comparison yet — only one level of this factor has been used (or too few videos).</p>"
    W, rowh, left, right = 520, 30, 170, 70
    H = rowh * len(rows) + 30
    lo = min(-1.0, min(f["ci90"][0] for f in rows))
    hi = max(1.0, max(f["ci90"][1] for f in rows))
    sx = lambda v: left + (v - lo) / (hi - lo) * (W - left - right)  # noqa: E731
    parts = [f"<svg viewBox='0 0 {W} {H}' width='100%' role='img' aria-label='{_e(DIMENSIONS[dim])} effects'>",
             f"<line class='zero' x1='{sx(0):.1f}' x2='{sx(0):.1f}' y1='4' y2='{H - 22}'/>",
             f"<text x='{sx(0):.1f}' y='{H - 6}' text-anchor='middle'>baseline</text>",
             f"<text x='{sx(lo):.1f}' y='{H - 6}'>{lo:+.1f}</text><text x='{sx(hi):.1f}' y='{H - 6}' text-anchor='end'>{hi:+.1f} SD</text>"]
    for i, f in enumerate(rows):
        y = 16 + i * rowh
        thin = f["n"] < min_n
        color = "var(--neutral)" if thin or f["possibly_confounded"] or abs(f["effect"]) < 0.05 else ("var(--pos)" if f["effect"] > 0 else "var(--neg)")
        tag = " · thin data" if thin else (" · confounded?" if f["possibly_confounded"] else "")
        tipx = (f"{f['level']}: {f['effect']:+.2f} SD (90% {f['ci90'][0]:+.2f}…{f['ci90'][1]:+.2f}), n={f['n']}, "
                f"adjusted {fmt_effect(f['adjusted_effect'])}, {f['confidence']}{tag}")
        parts += [f"<text x='{left - 8}' y='{y + 4}' text-anchor='end'>{_e(f['level'])}</text>",
                  f"<line x1='{sx(f['ci90'][0]):.1f}' x2='{sx(f['ci90'][1]):.1f}' y1='{y}' y2='{y}' stroke='{color}' stroke-width='2' stroke-linecap='round'/>",
                  f"<circle cx='{sx(f['effect']):.1f}' cy='{y}' r='5' fill='{color}' stroke='var(--surface)' stroke-width='2'/>",
                  f"<text x='{W - right + 8}' y='{y + 4}'>{f['effect']:+.2f}{'*' if thin else ''}</text>",
                  f"<rect class='hit' x='0' y='{y - 13}' width='{W}' height='26' data-tip='{_e(tipx)}'/>"]
    parts.append("</svg>")
    table = "".join(f"<tr><td>{_e(f['level'])}</td><td class='num'>{f['n']}</td><td class='num'>{f['effect']:+.2f}</td>"
                    f"<td class='num'>{f['ci90'][0]:+.2f} … {f['ci90'][1]:+.2f}</td><td class='num'>{fmt_effect(f['adjusted_effect'])}</td>"
                    f"<td>{_e(f['confidence'])}</td></tr>" for f in rows)
    return ("".join(parts) + "<details><summary>Table view</summary><table><tr><th>Level</th><th>n</th><th>Effect</th>"
            f"<th>90% interval</th><th>Adjusted</th><th>Confidence</th></tr>{table}</table></details>")


def _trend(rows: list[dict]) -> str:
    rows = [r for r in rows if "z" in r]
    if len(rows) < 2:
        return "<p class='sub'>Not enough videos.</p>"
    W, H, l, b, t = 1000, 240, 44, 30, 12
    ys = [r["z"]["composite"] for r in rows]
    lo, hi = min(min(ys), -1.5), max(max(ys), 1.5)
    sx = lambda i: l + i * (W - l - 16) / (len(rows) - 1)  # noqa: E731
    sy = lambda v: t + (hi - v) / (hi - lo) * (H - t - b)  # noqa: E731
    ma = " ".join(f"{sx(i):.1f},{sy(r['moving_avg']):.1f}" for i, r in enumerate(rows))
    p = [f"<svg viewBox='0 0 {W} {H}' width='100%' role='img' aria-label='Composite score per video over time'>",
         f"<line class='zero' x1='{l}' x2='{W - 10}' y1='{sy(0):.1f}' y2='{sy(0):.1f}'/>",
         f"<text x='{l - 6}' y='{sy(0) + 4:.1f}' text-anchor='end'>0</text>",
         f"<text x='{l - 6}' y='{sy(hi) + 4:.1f}' text-anchor='end'>{hi:+.1f}</text>",
         f"<text x='{l - 6}' y='{sy(lo) + 4:.1f}' text-anchor='end'>{lo:+.1f}</text>",
         f"<polyline points='{ma}' fill='none' stroke='var(--s2)' stroke-width='2' stroke-linejoin='round'/>"]
    for i, r in enumerate(rows):
        v = r["video"]
        tipx = (f"{v.get('title') or v['topic']} · {v['content_pillar']} · {v['hook_type']} · composite "
                f"{r['z']['composite']:+.2f}" + (" · outlier (down-weighted)" if r["outlier"] else ""))
        p.append(f"<circle cx='{sx(i):.1f}' cy='{sy(r['z']['composite']):.1f}' r='{6 if r['outlier'] else 4.5}' "
                 f"fill='{'var(--surface)' if r['outlier'] else 'var(--s1)'}' stroke='var(--s1)' stroke-width='2'/>")
        p.append(f"<circle class='hit' cx='{sx(i):.1f}' cy='{sy(r['z']['composite']):.1f}' r='12' data-tip='{_e(tipx)}'/>")
    p.append(f"<text x='{l}' y='{H - 8}'>oldest</text><text x='{W - 12}' y='{H - 8}' text-anchor='end'>newest</text></svg>")
    return ("<div class='legend'><span><i style='background:var(--s1)'></i>Video composite score</span>"
            "<span><i style='background:var(--s2)'></i>Moving average</span><span><i style='border:2px solid var(--s1)'></i>"
            "Outlier (down-weighted)</span></div>" + "".join(p))


def _five_html(q: dict) -> str:
    out = []
    for k, v in q.items():
        items = "".join("<li>" + _e(x.replace("**", "")) + "</li>" for x in v)
        out.append(f"<p><b>{_e(k)}</b></p><ul>{items}</ul>")
    return "".join(out)


def dashboard(db: Database, cfg: dict, a: dict, strategy: dict, changes: list[dict], store, path: Path) -> Path:
    best, worst = top_and_bottom(a, 6)
    b = a.get("baseline", {})
    min_n = cfg["learning"]["min_samples_per_level"]
    q = five_questions(a, changes) if a["n_videos"] >= 3 else {}

    def vtable(rows):
        return ("<table><tr><th>Video</th><th>Pillar</th><th>Hook</th><th>Format</th><th class='num'>Views</th>"
                "<th class='num'>Avg % viewed</th><th class='num'>Net subs/1k</th><th class='num'>vs cohort</th></tr>" + "".join(
                    f"<tr><td>{_e(r['video'].get('title') or r['video']['topic'])}{' ⚑' if r['outlier'] else ''}</td>"
                    f"<td>{_e(r['video']['content_pillar'])}</td><td>{_e(r['video']['hook_type'])}</td>"
                    f"<td>{_e(r['video']['storytelling_format'])}</td><td class='num'>{(r['metrics'].get('views') or 0):,.0f}</td>"
                    f"<td class='num'>{(r['metrics'].get('retention') or 0):.1f}</td>"
                    f"<td class='num'>{(r['metrics'].get('subscriber_conversion') or 0):.2f}</td>"
                    f"<td class='num'>{r['cohort']['relative_composite']:+.2f}</td></tr>" for r in rows) + "</table>")

    def weights(block):
        return "<table><tr><th>Level</th><th class='num'>Weight</th><th>Confidence</th></tr>" + "".join(
            f"<tr><td>{_e(k)}</td><td class='num'>{v:.1%}</td><td>{_e(block['confidence'].get(k, '—'))}</td></tr>"
            for k, v in sorted(block["weights"].items(), key=lambda x: -x[1])) + "</table>"

    prefs = strategy["preferences"]
    nar = prefs["narration"]
    exps_html = "".join(f"<li><b>{_e(e['experiment_id'])}</b> {_e(e['name'])} — <i>{_e(e['status'])}</i>: "
                        f"{_e(e['control'])} vs {_e(e['variant'])}. {_e(e['hypothesis'])}</li>"
                        for e in exps.list_experiments(db) if e["status"] in ("running", "proposed"))
    done_html = "".join(f"<li>{_e(e['experiment_id'])} {_e(e['name'])} → <b>{_e(e['decision'])}</b></li>"
                        for e in exps.list_experiments(db, "concluded"))
    changes_html = "".join(f"<li>v{c['version']} · L{c['level']} · <code>{_e(c['path'])}</code> [{_e(c['status'])}] — "
                           f"{_e(c['reason'])}</li>" for c in db.strategy_changes(15))
    pend = [p for p in store.pending() if p["status"] == "pending"]
    seg = a.get("segments") or {}
    seg_rows = "".join(f"<tr><td>{_e(k)}</td><td class='num'>{v['mean_loss_per_s']:.2%}</td><td class='num'>{v['n']}</td></tr>"
                       for k, v in sorted((seg.get("segments") or {}).items(), key=lambda x: -x[1]["mean_loss_per_s"]))
    body = f"""
<main>
<h1>The Hidden Mind — learning dashboard</h1>
<p class='sub'>Generated {date.today().isoformat()} · window {_e(a['window'])} · {a['n_videos']} videos · phase <b>{_e(a['phase'])}</b>
 · strategy v{strategy['version']}</p>
{"<div class='banner'>SYNTHETIC DATA — simulation only. These are not The Hidden Mind's real results.</div>" if a.get('synthetic') else ""}
<div class='tiles'>
 <div class='tile'><span>Videos analysed</span><b>{a['n_videos']}</b><span>{_e(a['phase'])} phase</span></div>
 <div class='tile'><span>Median avg % viewed</span><b>{b.get('retention', 0):.1f}%</b><span>retention</span></div>
 <div class='tile'><span>Median net subs / 1k views</span><b>{b.get('subscriber_conversion', 0):.2f}</b><span>subscriber conversion</span></div>
 <div class='tile'><span>Median views at {_e(a['window'])}</span><b>{b.get('views', 0):,.0f}</b><span>lowest-weighted signal</span></div>
 <div class='tile'><span>Median viewed vs swiped</span><b>{(str(round(b['viewed_rate'],1)) + '%') if b.get('viewed_rate') else 'n/a'}</b><span>Studio CSV metric</span></div>
</div>
<h2>Composite score over time</h2><div class='card'>{_trend(a.get('rows', []))}
<p class='sub'>Composite = weighted robust z-scores: retention 30%, subscriber conversion 25%, engaged rate 15%, engagement quality 15%, reach 10%, viewed rate 5%.</p></div>
<h2>1. Best-performing videos (vs similar videos)</h2><div class='card'>{vtable(best)}</div>
<h2>2. Underperforming videos</h2><div class='card'>{vtable(worst)}</div>
<p class='sub'>Effects below: shrunk estimates in SD of the composite score with 90% intervals. Blue = above baseline, red = below,
 grey = thin data (n &lt; {min_n}, marked *), possibly confounded, or ~0. Associations, not causes.</p>
<div class='grid2'>
 <div class='card'><h2 style='margin-top:0'>3. Content pillars</h2>{_forest(a.get('findings', []), 'content_pillar', min_n=min_n)}</div>
 <div class='card'><h2 style='margin-top:0'>4. Hook types</h2>{_forest(a.get('findings', []), 'hook_type', min_n=min_n)}</div>
 <div class='card'><h2 style='margin-top:0'>5. Storytelling formats</h2>{_forest(a.get('findings', []), 'storytelling_format', min_n=min_n)}</div>
 <div class='card'><h2 style='margin-top:0'>6. Retention by duration</h2>{_forest(a.get('findings', []), 'duration_bucket', 'retention', min_n=min_n)}</div>
 <div class='card'><h2 style='margin-top:0'>7. Subscriber conversion by format</h2>{_forest(a.get('findings', []), 'storytelling_format', 'subscriber_conversion', min_n=min_n)}</div>
 <div class='card'><h2 style='margin-top:0'>8. Visual approach</h2>{_forest(a.get('findings', []), 'visual_approach', min_n=min_n)}</div>
 <div class='card'><h2 style='margin-top:0'>9a. Narration voice</h2>{_forest(a.get('findings', []), 'narration_voice', 'retention', min_n=min_n)}</div>
 <div class='card'><h2 style='margin-top:0'>9b. Narration pace</h2>{_forest(a.get('findings', []), 'narration_pace', 'retention', min_n=min_n)}</div>
</div>
<div class='card'><b>Where viewers leave (retention curves)</b><table><tr><th>Segment type</th><th class='num'>Audience lost per second</th><th class='num'>Videos</th></tr>{seg_rows}</table>
<ul>{''.join(f"<li>{_e(f['detail'])}</li>" for f in seg.get('flags', [])) or '<li>No pacing problem detected.</li>'}</ul></div>
<h2>10. Current content strategy</h2>
<div class='grid2'><div class='card'><b>Pillars</b>{weights(prefs['content_pillars'])}</div><div class='card'><b>Hooks</b>{weights(prefs['hook_types'])}</div>
<div class='card'><b>Storytelling</b>{weights(prefs['storytelling_formats'])}</div><div class='card'><b>Visuals</b>{weights(prefs['visual_approaches'])}</div></div>
<div class='card'><ul><li>Narration: <code>{_e(nar['primary_voice'])}</code> (fallback <code>{_e(nar['fallback_voice'])}</code>), {nar['target_wpm']} wpm, {_e(nar['pause_style'])} pauses</li>
<li>Durations: {', '.join(f"{_e(k)} {v[0]}–{v[1]}s" for k, v in prefs['duration']['by_format'].items())}</li>
<li>Explanations ≤ {prefs['script_guidelines']['max_explanation_seconds']}s · first example by {prefs['script_guidelines']['first_example_by_second']}s</li>
<li>Hook per pillar: {_e(json.dumps(prefs['hook_types'].get('by_pillar', {})))}</li>
<li>Explore next: {_e('; '.join(u['pillar'] for u in strategy.get('underexplored_topics', [])) or '—')}</li></ul></div>
<h2>11. Recent strategy changes</h2><div class='card'><ul>{changes_html or '<li>None yet.</li>'}</ul>
<b>Waiting for your approval (Level 3)</b><ul>{''.join(f"<li>{_e(p['id'])}: {_e(p['summary'])}</li>" for p in pend) or '<li>Nothing.</li>'}</ul></div>
<h2>12. Upcoming experiments</h2><div class='card'><ul>{exps_html or '<li>None.</li>'}</ul><b>Concluded</b><ul>{done_html or '<li>None yet.</li>'}</ul></div>
<h2>The five questions</h2><div class='card'>{_five_html(q)}</div>
<h2>What the system still does not know</h2><div class='card'><ul>{''.join(f'<li>{_e(u)}</li>' for u in a.get('unknowns', []))}</ul></div>
</main><div id='tip'></div>"""
    doc = (f"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
           f"<title>Hidden Mind Learning</title><style>{CSS}</style></head><body>{body}<script>{JS}</script></body></html>")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(doc, encoding="utf-8")
    return path
