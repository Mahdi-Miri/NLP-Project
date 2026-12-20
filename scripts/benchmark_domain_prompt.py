import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import whisper
from src.speech.asr import DEFAULT_NEAPOLITAN_PROMPT, word_error_rate
from src.utils.audio_utils import load_and_normalize_audio

SAMPLES_DIR = PROJECT_ROOT / "data" / "accent_test_samples"
REF_PATH = SAMPLES_DIR / "reference_sentences.json"
if not REF_PATH.exists():
    print(f"{REF_PATH} not found: the ASR test sentences and recordings are no longer part of the project. "
          "The measured results of this experiment are kept in data/asr_domain_prompt_results.json.")
    sys.exit(0)
REFERENCES = json.loads(REF_PATH.read_text())

if not any((SAMPLES_DIR / f"{sid}.wav").exists() for sid in REFERENCES):
    print(f"No recordings found in {SAMPLES_DIR}. The .wav files are not in the repository (they are gitignored); add them to run this benchmark.")
    sys.exit(0)

PRE_DBPEDIA_PROMPT = (
    "Scholarly inquiries on Caravaggio (Michelangelo Merisi) and Battistello Caracciolo in Naples, Italy. "
    "Masterpieces: The Seven Works of Mercy, The Flagellation of Christ, The Martyrdom of Saint Ursula, "
    "The Liberation of Saint Peter, The Washing of the Feet, Christ at the Column, Trinitas Terrestris, "
    "Frescoes of the Chapel of the Assunta. "
    "Venues: Pio Monte della Misericordia, Museo Nazionale di Capodimonte, "
    "Gallerie d'Italia Palazzo Zevallos Stigliano, Certosa di San Martino, Chiesa della Pietà dei Turchini. "
    "Baroque, chiaroscuro, tenebrism, art history in Naples."
)

PROMPTS = {
    "dbpedia_derived_prompt": DEFAULT_NEAPOLITAN_PROMPT,
    "pre_dbpedia_hand_written_prompt": PRE_DBPEDIA_PROMPT,
    "no_prompt": None,
}

model = whisper.load_model("medium", device="cpu")
results = {}
for name, prompt in PROMPTS.items():
    kwargs = {
        "language": "en",
        "beam_size": 1,
        "temperature": (0.0, 0.2, 0.4, 0.6, 0.8, 1.0),
        "condition_on_previous_text": False,
        "fp16": False,
    }
    if prompt:
        kwargs["initial_prompt"] = prompt
    per_sentence = {}
    for sid, ref in REFERENCES.items():
        wav = SAMPLES_DIR / f"{sid}.wav"
        if not wav.exists():
            continue
        audio, _ = load_and_normalize_audio(str(wav), target_sr=16000)
        t0 = time.time()
        hyp = model.transcribe(audio, **kwargs)["text"].strip()
        per_sentence[sid] = {"wer": round(word_error_rate(ref, hyp), 1), "seconds": round(time.time() - t0, 2), "hyp": hyp}
    n = len(per_sentence)
    results[name] = {
        "avg_wer_percent": round(sum(v["wer"] for v in per_sentence.values()) / n, 1),
        "avg_seconds": round(sum(v["seconds"] for v in per_sentence.values()) / n, 2),
        "prompt": prompt,
        "per_sentence": per_sentence,
    }
    print(f"{name}: avg WER={results[name]['avg_wer_percent']}%  avg time={results[name]['avg_seconds']}s", flush=True)

out = PROJECT_ROOT / "data" / "asr_domain_prompt_results.json"
out.write_text(json.dumps(results, indent=2, ensure_ascii=False))
print(f"Saved to {out}")
