import json
import statistics
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import config
from src.data_pipeline.graph_db import NeapolitanArtGraph
from src.dialogue.chatbot import NeapolitanArtChatbot

CASES = [
    {"cat": "direct fact", "turns": ["Where is the Flagellation of Christ?"], "all": ["Capodimonte"]},
    {"cat": "direct fact", "turns": ["Who painted the Baptism of Christ?"], "all": ["Battistello"]},
    {"cat": "direct fact", "turns": ["When was The Martyrdom of Saint Ursula painted?"], "all": ["1610"]},
    {"cat": "direct fact", "turns": ["What are the dimensions of the Seven Works of Mercy?"], "all": ["390", "260"]},
    {"cat": "paraphrase", "turns": ["Which painter made the picture that hangs at Pio Monte?"], "all": ["Caravaggio"]},
    {"cat": "paraphrase", "turns": ["How big is the Flagellation canvas?"], "all": ["286", "213"]},
    {"cat": "paraphrase", "turns": ["What is the street address of the museum that holds the Madonna of the Souls in Purgatory?"], "all": ["Via Miano"]},
    {"cat": "paraphrase", "turns": ["I am near Via Toledo, is there anything by Caravaggio around?"], "all": ["Ursula"]},
    {"cat": "asr noise", "turns": ["where is the flagelation of christ"], "all": ["Capodimonte"]},
    {"cat": "asr noise", "turns": ["who painted the seven works for mercy"], "all": ["Caravaggio"]},
    {"cat": "filter / aggregate", "turns": ["Which Caravaggio paintings in Naples were painted before 1608?"], "all": ["Seven Works", "Flagellation"], "absent": ["Ursula"]},
    {"cat": "filter / aggregate", "turns": ["Which paintings in Naples were painted in 1607?"], "all": ["Seven Works", "Flagellation"]},
    {"cat": "filter / aggregate", "turns": ["How many works by Battistello can I see in Naples?"], "any": ["3", "three"]},
    {"cat": "filter / aggregate", "turns": ["Which museum in Naples has works by both painters?"], "all": ["Capodimonte"]},
    {"cat": "filter / aggregate", "turns": ["Which venue in Naples holds the most paintings?"], "all": ["Capodimonte"]},
    {"cat": "filter / aggregate", "turns": ["Which of the paintings in Naples have no recorded year?"], "all": ["Baptism", "Madonna"]},
    {"cat": "filter / aggregate", "turns": ["Which painting in Naples depicts Saint Ursula?"], "all": ["Ursula"]},
    {"cat": "artist facts", "turns": ["Where was Battistello born and who taught him?"], "all": ["Naples", "Imparato"]},
    {"cat": "artist facts", "turns": ["Who was Caravaggio's teacher?"], "all": ["Peterzano"]},
    {"cat": "venue facts", "turns": ["What is the website of Capodimonte?"], "all": ["museocapodimonte"]},
    {"cat": "venue facts", "turns": ["When was Pio Monte della Misericordia founded?"], "all": ["1602"]},
    {"cat": "multi-turn", "turns": ["Tell me about the Madonna of the Souls in Purgatory", "Who made it and where is it?"], "all": ["Battistello", "Capodimonte"]},
    {"cat": "multi-turn", "turns": ["Tell me about Caravaggio", "Which of his works can I see at Pio Monte?"], "all": ["Seven Works"]},
    {"cat": "not in graph", "turns": ["Can I see the Liberation of Saint Peter in Naples?"], "any": ["no record", "not record", "does not", "no information", "not found", "could not"]},
    {"cat": "not in graph", "turns": ["What is the medium of the Baptism of Christ?"], "any": ["no record", "not record", "does not", "no information"]},
    {"cat": "not in graph", "turns": ["Which painter lived longer, Caravaggio or Battistello?"], "all": ["Battistello"]},
]


def passed(case, response):
    low = response.lower()
    if "all" in case and not all(k.lower() in low for k in case["all"]):
        return False
    if "any" in case and not any(k.lower() in low for k in case["any"]):
        return False
    if any(k.lower() in low for k in case.get("absent", [])):
        return False
    return True


def run_engine(bot, use_llm):
    out = []
    for case in CASES:
        bot.reset_dialogue()
        result = None
        for turn in case["turns"]:
            result = bot.process_utterance(turn, use_llm=use_llm)
        out.append({
            "category": case["cat"],
            "question": case["turns"][-1],
            "correct": passed(case, result.system_response),
            "source": result.answer_source,
            "seconds": result.llm_seconds,
            "cypher": result.llm_cypher,
            "note": result.llm_note,
            "response": result.system_response,
        })
    return out


def summarize(model, rule, llm):
    n = len(CASES)
    used = [x for x in llm if x["source"] == "llm-graphrag"]
    seconds = [x["seconds"] for x in used if x["seconds"]]
    return {
        "model": model,
        "questions": n,
        "rule_based_correct": sum(x["correct"] for x in rule),
        "llm_mode_correct": sum(x["correct"] for x in llm),
        "llm_answered_without_fallback": len(used),
        "llm_correct_without_fallback": sum(x["correct"] for x in used),
        "llm_fallbacks": n - len(used),
        "median_seconds": round(statistics.median(seconds), 2) if seconds else None,
        "max_seconds": round(max(seconds), 2) if seconds else None,
    }


def main():
    models = sys.argv[1].split(",") if len(sys.argv) > 1 else [config.llm.model]
    graph = NeapolitanArtGraph()
    all_results = {}
    rule = None
    for model in models:
        config.llm.model = model
        bot = NeapolitanArtChatbot(graph=graph)
        if not bot.llm_available():
            print(f"[{model}] LLM mode unavailable: {bot.llm_unavailable_reason}")
            continue
        if rule is None:
            rule = run_engine(bot, False)
        bot.process_utterance("warm up", use_llm=True)
        llm = run_engine(bot, True)
        summary = summarize(model, rule, llm)
        all_results[model] = {"summary": summary, "llm_mode": llm}
        print(f"\n=== {model} ===")
        print(f"{'category':20} {'n':>3} {'rule-based':>11} {'LLM mode':>9}")
        for cat in sorted({c["cat"] for c in CASES}):
            idx = [i for i, c in enumerate(CASES) if c["cat"] == cat]
            print(f"{cat:20} {len(idx):>3} {sum(rule[i]['correct'] for i in idx):>8}/{len(idx):<2} {sum(llm[i]['correct'] for i in idx):>6}/{len(idx):<2}")
        print(json.dumps(summary, indent=2))
        for x in llm:
            if not x["correct"] or x["source"] != "llm-graphrag":
                print(f"  - [{x['source']}] correct={x['correct']}: {x['question']}\n      {x['response'][:140]}\n      note: {x['note']}")
    out = PROJECT_ROOT / "data" / "llm_mode_results.json"
    out.write_text(json.dumps({"rule_based": rule, "models": all_results}, indent=2, ensure_ascii=False))
    print(f"\nSaved to {out}")


if __name__ == "__main__":
    main()
