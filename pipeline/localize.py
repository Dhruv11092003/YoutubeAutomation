"""Make another-language version of a finished, verified Short (first: Hindi for the Hindi channel).

    HM_LANG=hi python -m pipeline.localize            # every English Short finished in this run
    HM_LANG=hi python -m pipeline.localize --source work/HM-20261118-12

Nothing is researched again. The verified English script is adapted (not word-for-word translated) into natural
spoken Hindi, then checked: a second pass compares every Hindi line with the English one and refuses added or
missing facts or changed numbers (one retry, otherwise the Hindi version is not made). The same original
illustrations are reused; narration, captions, on-screen text, music timing, QC, metadata, Drive delivery and the
private upload are redone for the other channel (channels/<lang>.json: voice, Drive folder, upload key).
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
from pathlib import Path

from . import log

L = log.get(__name__)
TEXT_KEYS = {"text", "title", "caption", "headline", "kicker", "label", "finding", "marker_label", "caption_after",
             "emphasis", "left", "right"}
LATER = ("narration", "audio", "render", "qc", "monetization", "metadata", "package", "deliver", "upload", "record")
DROP = ("narration", "timing", "audio", "video", "subtitles", "captions", "thumbnail", "qc", "monetization", "metadata",
        "package", "final_status", "review_reasons", "delivery", "youtube")

ADAPT_PROMPT = """Adapt this YouTube Short into natural spoken {language} for viewers in {country}.
It is narrated by a voice actor, so write exactly what should be SAID (and short on-screen labels).
Rules:
- {script_rule}
- Keep every fact, number, name and the meaning of each line exactly. Add nothing. Remove nothing.
- Spoken {language} runs longer than English: keep each line about as short as the original. Keep the first line punchy.
- Numbers as digits. Study names and researcher names as they are (in {script_name} letters).
- Items whose id starts with "c" or "g" are on-screen text: at most 4 words each.
Items: {items}
Return JSON {{"items": [{{"id": "...", "text": "..."}}]}} with every id."""

CHECK_PROMPT = """Compare each English line with its {language} adaptation. Translate the {language} back to English in your
head, then judge: same meaning, no added or missing fact, same numbers and names? Small wording changes and
natural phrasing are fine. Pairs: {pairs}
Return JSON {{"results": [{{"id": "...", "ok": true, "problem": ""}}]}} with every id."""

LANGS = {"hi": {"language": "Hindi", "country": "India", "script_name": "Devanagari",
                "script_rule": "Devanagari script. Everyday Hindustani the way people really talk on YouTube (use common "
                               "English words like रिसर्च, स्टडी, ब्रेन, टेस्ट written in Devanagari when that is how "
                               "people say them). Never stiff, bookish Hindi."}}


def _spec_texts(spec, path=""):
    if isinstance(spec, dict):
        for k, v in spec.items():
            p = f"{path}.{k}" if path else k
            if isinstance(v, str) and k in TEXT_KEYS and re.search(r"[A-Za-z]", v):
                yield p, v
            elif isinstance(v, (dict, list)):
                yield from _spec_texts(v, p)
    elif isinstance(spec, list):
        for i, v in enumerate(spec):
            yield from _spec_texts(v, f"{path}[{i}]")


def _set_path(spec, path, value):
    parts = re.findall(r"[^.\[\]]+|\[\d+\]", path)
    cur = spec
    for part in parts[:-1]:
        cur = cur[int(part[1:-1])] if part.startswith("[") else cur[part]
    last = parts[-1]
    if last.startswith("["):
        cur[int(last[1:-1])] = value
    else:
        cur[last] = value


def collect_items(board: dict) -> dict[str, str]:
    items = {}
    for i, sc in enumerate(board["scenes"]):
        items[f"n{i}"] = sc["narration"]
        if sc.get("callout"):
            items[f"c{i}"] = sc["callout"]
        for p, v in _spec_texts(sc.get("spec") or {}):
            items[f"g{i}:{p}"] = v
    return items


def apply_items(board: dict, script: dict, tr: dict[str, str]) -> None:
    for i, sc in enumerate(board["scenes"]):
        sc["narration"] = tr[f"n{i}"]
        if f"c{i}" in tr:
            sc["callout"] = tr[f"c{i}"]
        for key, val in tr.items():
            if key.startswith(f"g{i}:"):
                _set_path(sc["spec"], key.split(":", 1)[1], val)
    if len(script.get("scenes", [])) == len(board["scenes"]):
        for i, sc in enumerate(script["scenes"]):
            sc["narration"] = tr[f"n{i}"]
    script["hook"] = board["scenes"][0]["narration"]


def adapt(llm, items: dict[str, str], code: str) -> dict[str, str]:
    cfg = LANGS[code]
    feedback = ""
    for attempt in range(2):
        r = llm.json(ADAPT_PROMPT.format(items=json.dumps([{"id": k, "text": v} for k, v in items.items()], ensure_ascii=False),
                                         **cfg) + feedback, temperature=0.4, purpose=f"localize:{code}:{attempt}")
        tr = {x["id"]: str(x.get("text", "")).strip() for x in r.get("items", []) if isinstance(x, dict) and x.get("id")}
        missing = [k for k in items if not tr.get(k)]
        if missing:
            feedback = f"\nYou left out ids {missing}; return every id."
            continue
        pairs = [{"id": k, "english": items[k], cfg["language"].lower(): tr[k]} for k in items if k.startswith("n")]
        chk = llm.json(CHECK_PROMPT.format(language=cfg["language"], pairs=json.dumps(pairs, ensure_ascii=False)),
                       temperature=0.0, purpose=f"localize_check:{attempt}")
        bad = [x for x in chk.get("results", []) if isinstance(x, dict) and x.get("ok") is False]
        if not bad:
            return tr
        L.info(f"{cfg['language']} adaptation round {attempt + 1}: {len(bad)} line(s) changed the meaning; retrying")
        feedback = "\nFix these lines (meaning must match the English exactly): " + json.dumps(bad, ensure_ascii=False)
    raise RuntimeError(f"{cfg['language']} adaptation did not keep the meaning after 2 tries; not producing it")


def finished_sources(work_dir: Path) -> list[Path]:
    out = []
    for st in sorted(work_dir.glob("HM-*/state.json")):
        if re.search(r"-[A-Z]{2}$", st.parent.name):
            continue
        s = json.loads(st.read_text(encoding="utf-8"))
        if "record" in s.get("done", []) and not s["data"].get("plan", {}).get("localized_from"):
            out.append(st.parent)
    return out


def localize(src: Path, code: str, settings, llm) -> dict:
    from .make_short import Production
    from .youtube_upload import should_upload
    st = json.loads((src / "state.json").read_text(encoding="utf-8"))
    d = st["data"]
    ok, why = should_upload(d.get("qc", {}), d.get("monetization", {}))
    if not ok:
        return {"source": src.name, "status": f"skipped: English version failed checks ({why})"}
    pid = f"{src.name}-{code.upper()}"
    dst = settings.work_dir / pid
    if (dst / "state.json").exists() and "record" in json.loads((dst / "state.json").read_text())["done"]:
        return {"source": src.name, "status": "already done", "production_id": pid}
    data = copy.deepcopy(d)
    for k in DROP:
        data.pop(k, None)
    tr = adapt(llm, collect_items(data["storyboard"]), code)
    apply_items(data["storyboard"], data["script"], tr)
    data["plan"].update(localized_from=src.name, language=code, narration_voice=settings.channel["voice"]["primary"],
                        narration_target_wpm=settings.channel["voice"]["target_wpm"])
    done = [s for s in st["done"] if s not in LATER]
    dst.mkdir(parents=True, exist_ok=True)
    (dst / "state.json").write_text(json.dumps({"production_id": pid, "done": done, "data": data}, ensure_ascii=False,
                                               indent=1, default=str), encoding="utf-8")
    L.info(f"[{pid}] {LANGS[code]['language']} script ready: " + " | ".join(sc["narration"] for sc in data["storyboard"]["scenes"]))
    return Production(pid, settings, llm).run()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lang", default=os.environ.get("HM_LANG", "hi"))
    ap.add_argument("--source", action="append", help="production folder(s); default: every finished one in work/")
    a = ap.parse_args(argv)
    os.environ["HM_LANG"] = a.lang
    from .llm import get_llm
    from .settings import load_settings
    log.setup()
    s = load_settings()
    sources = [Path(x) for x in a.source] if a.source else finished_sources(s.work_dir)
    if not sources:
        print("no finished Short to adapt")
        return 0
    llm, rc = get_llm(s.gemini_model), 0
    for src in sources:
        try:
            r = localize(src, a.lang, s, llm)
        except Exception as exc:
            L.error(f"{src.name}: {a.lang} version failed: {exc}")
            r, rc = {"source": src.name, "status": f"failed: {str(exc)[:200]}"}, 1
        print(json.dumps(r, ensure_ascii=False, default=str))
    return rc


if __name__ == "__main__":
    sys.exit(main())
