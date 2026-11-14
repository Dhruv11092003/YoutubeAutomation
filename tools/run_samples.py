#!/usr/bin/env python3
"""Produce the three required sample Shorts with real services and write a comparison report.

  1. a cognitive-bias story          (pillar cognitive_biases, format bias_demonstration)
  2. a famous psychology experiment  (pillar psych_experiments, format experiment_story)
  3. a neuroscience/memory explainer (pillar memory_perception, format neuroscience_explainer)

    python tools/run_samples.py            # needs GEMINI_API_KEY + PEXELS_API_KEY (Drive optional)
Writes reports/SAMPLE_REVIEW.md. Daily generation stays disabled until you approve the samples
(set "samples_approved": true in channel.json).
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline import log, make_short  # noqa: E402
from pipeline.llm import get_llm  # noqa: E402
from pipeline.settings import ROOT, load_settings  # noqa: E402

SAMPLES = [
    {"label": "Cognitive bias story", "content_pillar": "cognitive_biases", "storytelling_format": "bias_demonstration",
     "hook_type": "relatable_situation"},
    {"label": "Famous psychology experiment", "content_pillar": "psych_experiments", "storytelling_format": "experiment_story",
     "hook_type": "experiment_opening"},
    {"label": "Neuroscience / memory explainer", "content_pillar": "memory_perception", "storytelling_format": "neuroscience_explainer",
     "hook_type": "contradiction"},
]


def row(label, st):
    d = st.get("data", {})
    qc, mon, ed, fact = d.get("qc", {}), d.get("monetization", {}), d.get("editorial", {}), d.get("fact", {})
    board = d.get("storyboard", {}).get("scenes", [])
    types = [s.get("visual_type") for s in board]
    checks = {c["name"]: c for c in qc.get("checks", [])}
    rub = ed.get("rubric", {})
    def r(q):
        return (rub.get(q) or {}).get("score", "—")
    return {
        "label": label, "id": st.get("production_id"), "title": d.get("metadata", {}).get("title", "—"),
        "topic": d.get("topic", {}).get("topic", "—"), "status": d.get("final_status", st.get("error", "failed")[:80] if st.get("error") else "—"),
        "accuracy": f"{fact.get('verdict', '—')} · {sum(c['status'] == 'supported' for c in fact.get('checks', []))}/{len(fact.get('checks', []))} claims verified",
        "originality": checks.get("originality_full", {}).get("detail", "—"),
        "voice": f"{d.get('narration', {}).get('voice', '—')} · {d.get('narration', {}).get('wpm', 0):.0f} wpm · natural-narration score {r('natural_narration')}/5",
        "visual_relevance": f"{types.count('stock')} stock / {types.count('graphic')} graphic / {types.count('still')} still; relevance check "
                            f"{'✅' if checks.get('asset_relevance', {}).get('passed') else '❌'}",
        "motion_graphics": ", ".join(sorted({s.get('template') for s in board if s.get('visual_type') == 'graphic'})) or "—",
        "editing": f"{len(board)} scenes; transitions {[s.get('transition_out') for s in board]}",
        "music": f"{d.get('plan', {}).get('music_style')} ({d.get('storyboard', {}).get('music_mood')}); voice margin {d.get('audio', {}).get('voice_music_margin_db')} dB",
        "subtitles": f"{d.get('look', {}).get('subtitle_style')} · {checks.get('subtitles_present', {}).get('detail', '—')}",
        "brand": f"accent {d.get('look', {}).get('accent_name')} · {d.get('look', {}).get('bg_variant')} · {d.get('look', {}).get('layout')}",
        "monetization": f"{mon.get('route', '—')} (internal risk {mon.get('risk_score', '—')})",
        "qc": f"{qc.get('score', '—')}/100", "editorial": f"{ed.get('average', '—')}/5",
        "reasons": d.get("review_reasons", []),
    }


def main() -> int:
    log.setup()
    s = load_settings()
    llm = get_llm(s.gemini_model)
    rows = []
    for spec in SAMPLES:
        pid = make_short.new_production_id(s.work_dir)
        (s.work_dir / pid).mkdir(parents=True, exist_ok=True)
        steer = {k: v for k, v in spec.items() if k != "label"}
        try:
            make_short.Production(pid, s, llm, steer).run()
        except Exception as exc:
            print(f"{spec['label']} failed: {exc}")
        st = json.loads((s.work_dir / pid / "state.json").read_text())
        rows.append(row(spec["label"], st))
    dims = [("Production ID", "id"), ("Title", "title"), ("Topic", "topic"), ("Delivery status", "status"), ("Accuracy", "accuracy"),
            ("Originality", "originality"), ("Voice", "voice"), ("Visual relevance", "visual_relevance"),
            ("Motion graphics", "motion_graphics"), ("Editing", "editing"), ("Music", "music"), ("Subtitles", "subtitles"),
            ("Brand identity", "brand"), ("Monetization risk", "monetization"), ("QC score", "qc"), ("Editor rubric", "editorial")]
    L = ["# Sample production review", "", f"Generated {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC with real services.", "",
         "| | " + " | ".join(r["label"] for r in rows) + " |", "|---|" + "---|" * len(rows)]
    for name, key in dims:
        L.append(f"| **{name}** | " + " | ".join(str(r[key]).replace("|", "/") for r in rows) + " |")
    L += ["", "## Why a sample needs review", ""]
    for r in rows:
        L += [f"**{r['label']}**", ""] + [f"- {x}" for x in r["reasons"] or ["nothing flagged"]] + [""]
    L += ["## Your decision", "", "1. Watch the three videos (Google Drive or `output/HiddenMind/`).",
          "2. Decide the narrator-voice disclosure policy in `channel.json` (`disclosure_policy.synthetic_narrator_voice`).",
          "3. If they meet your bar, set `\"samples_approved\": true` in `channel.json` — daily generation starts on the next schedule.",
          "4. If not, tell me what to change; nothing is published automatically."]
    out = ROOT / "reports" / "SAMPLE_REVIEW.md"
    out.write_text("\n".join(L) + "\n", encoding="utf-8")
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
