"""Hindi TTS worker, run inside /tmp/venv_indic (see tts_engine.ensure_indic_venv).

Usage: python hindi_tts_worker.py job.json
job = {"engine": "indic_parler"|"indicf5", "texts": [...], "out_dir": "...", "description": "...",
       "seed": 1234, "ref_audio": "...", "ref_text": "..."}
Writes out_dir/part_XX.wav and out_dir/result_<engine>.json = {"files": [...], "sample_rate": n}.

Indic Parler-TTS (ai4bharat/indic-parler-tts, Apache-2.0): each sentence is generated separately
with the same speaker description and seed, which keeps one consistent storyteller voice.
IndicF5 (ai4bharat/IndicF5, MIT): reference-audio voice cloning, used only for the benchmark.
"""
import json
import re
import sys
from pathlib import Path

import numpy as np


def sentences(text: str) -> list[str]:
    parts = [p.strip() for p in re.split(r"(?<=[।?!\.])\s+", text) if p.strip()]
    out = []
    for p in parts:  # Parler drifts on very long inputs: keep chunks under ~25 words
        words = p.split()
        while len(words) > 25:
            cut = max(i for i, w in enumerate(words[:25]) if w.endswith((",", "،")) or i == 12) + 1
            out.append(" ".join(words[:cut]))
            words = words[cut:]
        out.append(" ".join(words))
    return out or [text]


def write(path: Path, audio: np.ndarray, sr: int) -> None:
    import soundfile as sf
    sf.write(str(path), np.clip(audio, -1, 1).astype(np.float32), sr, subtype="PCM_16")


def prompt_tokenizer(auto, name: str):
    """The Indic Parler prompt tokenizer.

    Its default load goes through transformers' protobuf schema, which needs protobuf >= 5.26,
    while parler-tts pins protobuf < 5 (ImportError: cannot import name 'runtime_version').
    The legacy sentencepiece load needs no protobuf and gives the same tokens for plain
    sentences (legacy only changes text that follows a special token; prompts have none).
    """
    try:
        return auto.from_pretrained(name)
    except ImportError as exc:
        print(f"[indic_parler] default tokenizer load failed ({exc}); using the sentencepiece load", flush=True)
        return auto.from_pretrained(name, use_fast=False, legacy=True)


def run_parler(job: dict, out: Path) -> tuple[list[str], int]:
    import torch
    from parler_tts import ParlerTTSForConditionalGeneration
    from transformers import AutoTokenizer, set_seed
    device = "cuda" if torch.cuda.is_available() else "cpu"
    name = "ai4bharat/indic-parler-tts"
    model = ParlerTTSForConditionalGeneration.from_pretrained(name).to(device)
    tok = prompt_tokenizer(AutoTokenizer, name)
    desc_tok = AutoTokenizer.from_pretrained(model.config.text_encoder._name_or_path)
    sr = model.config.sampling_rate
    desc = desc_tok(job["description"], return_tensors="pt").to(device)
    files = []
    for i, text in enumerate(job["texts"]):
        pieces = []
        for sent in sentences(text):
            set_seed(int(job.get("seed", 1234)))
            prompt = tok(sent, return_tensors="pt").to(device)
            with torch.inference_mode():
                gen = model.generate(input_ids=desc.input_ids, attention_mask=desc.attention_mask,
                                     prompt_input_ids=prompt.input_ids, prompt_attention_mask=prompt.attention_mask)
            pieces.append(gen.cpu().numpy().squeeze().astype(np.float32))
            pieces.append(np.zeros(int(0.08 * sr), np.float32))
        path = out / f"part_{i:02d}.wav"
        write(path, np.concatenate(pieces), sr)
        files.append(str(path))
        print(f"[indic_parler] {i + 1}/{len(job['texts'])}", flush=True)
    return files, sr


def run_indicf5(job: dict, out: Path) -> tuple[list[str], int]:
    from transformers import AutoModel
    model = AutoModel.from_pretrained("ai4bharat/IndicF5", trust_remote_code=True)
    sr = 24000
    files = []
    for i, text in enumerate(job["texts"]):
        audio = model(text, ref_audio_path=job["ref_audio"], ref_text=job["ref_text"])
        audio = np.asarray(audio)
        if audio.dtype == np.int16:
            audio = audio.astype(np.float32) / 32768.0
        path = out / f"f5_part_{i:02d}.wav"
        write(path, audio.astype(np.float32), sr)
        files.append(str(path))
    return files, sr


def main() -> int:
    job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    engine = job["engine"]
    if any(x in engine.lower() for x in ("xtts", "mms")):
        raise SystemExit("non-commercial TTS models are not allowed")
    out = Path(job["out_dir"])
    out.mkdir(parents=True, exist_ok=True)
    files, sr = run_indicf5(job, out) if engine == "indicf5" else run_parler(job, out)
    (out / f"result_{engine}.json").write_text(json.dumps({"files": files, "sample_rate": sr}), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
