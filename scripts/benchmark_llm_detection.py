import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

from src.data_pipeline.graph_db import NeapolitanArtGraph
from src.dialogue.chatbot import NeapolitanArtChatbot
from stress_test_150 import build_150_test_suite


def verdict_of(result):
    return result.inconsistency_report.inconsistency_type.value if result.inconsistency_report.is_inconsistent else "no_inconsistency"


def main():
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else None
    suite = build_150_test_suite()[:limit]
    bot = NeapolitanArtChatbot(graph=NeapolitanArtGraph())
    if not bot.llm_available():
        print("LLM unavailable:", bot.llm_unavailable_reason)
        return
    t0 = time.time()
    bot.process_utterance("warm up", use_llm=True)
    print(f"warm-up: {time.time() - t0:.0f} s", flush=True)

    rows = []
    for i, test in enumerate(suite, 1):
        if test.get("turn_in_dialogue", 1) == 1:
            bot.reset_dialogue()
        started = time.time()
        result = bot.process_utterance(test["query"], use_llm=True)
        got = verdict_of(result)
        exp_inc = test["expected_inconsistent"]
        got_inc = got != "no_inconsistency"
        entities_ok = all(e.lower() in result.system_response.lower() for e in test.get("expected_entities", []))
        row = {
            "id": test["id"], "category": test["category"], "query": test["query"],
            "expected_inconsistent": exp_inc, "expected_type": test["expected_type"],
            "got_type": got, "binary_ok": exp_inc == got_inc,
            "type_ok": (not exp_inc) or got == test["expected_type"],
            "entities_ok": entities_ok, "source": result.answer_source,
            "seconds": round(time.time() - started, 1), "response": result.system_response[:200],
        }
        rows.append(row)
        flag = "ok " if row["binary_ok"] and row["type_ok"] else "BAD"
        print(f"[{i:3d}/{len(suite)}] {flag} {row['source'][:14]:14} {row['seconds']:5.1f}s exp={test['expected_type'][:12]:12} got={got[:12]:12} | {test['query'][:60]}", flush=True)

    llm_rows = [r for r in rows if r["source"] == "llm-graphrag"]
    tp = sum(1 for r in rows if r["expected_inconsistent"] and r["got_type"] != "no_inconsistency")
    fn = sum(1 for r in rows if r["expected_inconsistent"] and r["got_type"] == "no_inconsistency")
    fp = sum(1 for r in rows if not r["expected_inconsistent"] and r["got_type"] != "no_inconsistency")
    tn = sum(1 for r in rows if not r["expected_inconsistent"] and r["got_type"] == "no_inconsistency")
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    by_cat = defaultdict(lambda: [0, 0])
    for r in rows:
        by_cat[r["category"]][1] += 1
        by_cat[r["category"]][0] += int(r["binary_ok"] and r["type_ok"])
    summary = {
        "cases": len(rows), "correct_binary_and_type": sum(1 for r in rows if r["binary_ok"] and r["type_ok"]),
        "tp": tp, "fn": fn, "fp": fp, "tn": tn,
        "precision": round(100 * precision, 1), "recall": round(100 * recall, 1), "f1": round(100 * f1, 1),
        "answered_by_llm": len(llm_rows), "fell_back_to_rules": len(rows) - len(llm_rows),
        "median_seconds": sorted(r["seconds"] for r in rows)[len(rows) // 2],
        "by_category": {k: f"{v[0]}/{v[1]}" for k, v in by_cat.items()},
    }
    print("\n" + json.dumps(summary, indent=2))
    out = PROJECT_ROOT / "data" / "llm_detection_results.json"
    out.write_text(json.dumps({"summary": summary, "cases": rows}, indent=2, ensure_ascii=False))
    print(f"Saved to {out}")


if __name__ == "__main__":
    main()
