import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

project_root = Path(__file__).resolve().parent.parent
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))

from src.dialogue.chatbot import NeapolitanArtChatbot
from src.dialogue.inconsistency import InconsistencyDetector, InconsistencyType


def build_150_test_suite() -> List[Dict[str, Any]]:
    tests: List[Dict[str, Any]] = []

    caravaggio_works = [
        "The Seven Works of Mercy",
        "The Flagellation of Christ",
        "The Martyrdom of Saint Ursula",
        "Seven Works of Mercy",
        "Flagellation of Christ",
        "Martyrdom of Saint Ursula",
    ]
    battistello_works = [
        "Baptism of Christ",
        "Christ Washes the Disciples' Feet",
        "Madonna of the Souls in Purgatory",
        "The Baptism of Christ",
    ]

    for work in caravaggio_works:
        tests.append({
            "id": f"ART_MIS_{len(tests)+1:03d}",
            "category": "Artist Mismatch",
            "query": f"Did Battistello Caracciolo paint {work}?",
            "expected_inconsistent": True,
            "expected_type": "artist_mismatch",
            "expected_entities": ["Caravaggio", work],
        })
        tests.append({
            "id": f"ART_MIS_{len(tests)+1:03d}",
            "category": "Artist Mismatch",
            "query": f"Is {work} a masterpiece created by Caracciolo in Naples?",
            "expected_inconsistent": True,
            "expected_type": "artist_mismatch",
            "expected_entities": ["Caravaggio"],
        })
        tests.append({
            "id": f"ART_MIS_{len(tests)+1:03d}",
            "category": "Artist Mismatch",
            "query": f"Tell me about Battistello's {work}.",
            "expected_inconsistent": True,
            "expected_type": "artist_mismatch",
            "expected_entities": ["Caravaggio"],
        })

    for work in battistello_works[:4]:
        tests.append({
            "id": f"ART_MIS_{len(tests)+1:03d}",
            "category": "Artist Mismatch",
            "query": f"Did Caravaggio paint {work}?",
            "expected_inconsistent": True,
            "expected_type": "artist_mismatch",
            "expected_entities": ["Battistello Caracciolo"],
        })
        tests.append({
            "id": f"ART_MIS_{len(tests)+1:03d}",
            "category": "Artist Mismatch",
            "query": f"Can I see Caravaggio's {work} in Naples?",
            "expected_inconsistent": True,
            "expected_type": "artist_mismatch",
            "expected_entities": ["Battistello Caracciolo"],
        })
        tests.append({
            "id": f"ART_MIS_{len(tests)+1:03d}",
            "category": "Artist Mismatch",
            "query": f"Show me Caravaggio's canvas of {work}.",
            "expected_inconsistent": True,
            "expected_type": "artist_mismatch",
            "expected_entities": ["Battistello Caracciolo"],
        })

    location_pairs = [
        ("The Seven Works of Mercy", "Capodimonte", "Pio Monte della Misericordia"),
        ("The Seven Works of Mercy", "Palazzo Zevallos", "Pio Monte della Misericordia"),
        ("The Seven Works of Mercy", "Certosa di San Martino", "Pio Monte della Misericordia"),
        ("The Seven Works of Mercy", "Girolamini", "Pio Monte della Misericordia"),
        ("The Flagellation of Christ", "Pio Monte della Misericordia", "Museo di Capodimonte"),
        ("The Flagellation of Christ", "Palazzo Zevallos", "Museo di Capodimonte"),
        ("The Flagellation of Christ", "Certosa di San Martino", "Museo di Capodimonte"),
        ("The Martyrdom of Saint Ursula", "Pio Monte della Misericordia", "Palazzo Zevallos Stigliano"),
        ("The Martyrdom of Saint Ursula", "Capodimonte", "Palazzo Zevallos Stigliano"),
        ("The Martyrdom of Saint Ursula", "Certosa di San Martino", "Palazzo Zevallos Stigliano"),
        ("Baptism of Christ", "Capodimonte", "Girolamini, Naples"),
        ("Baptism of Christ", "Pio Monte della Misericordia", "Girolamini, Naples"),
        ("Baptism of Christ", "Certosa di San Martino", "Girolamini, Naples"),
        ("Christ Washes the Disciples' Feet", 'Pio Monte della Misericordia', 'Certosa di San Martino'),
        ("Christ Washes the Disciples' Feet", 'Capodimonte', 'Certosa di San Martino'),
        ("Christ Washes the Disciples' Feet", 'Girolamini', 'Certosa di San Martino'),
        ("Madonna of the Souls in Purgatory", "Pio Monte della Misericordia", "Museo di Capodimonte"),
        ("Madonna of the Souls in Purgatory", "Certosa di San Martino", "Museo di Capodimonte"),
        ("Madonna of the Souls in Purgatory", "Palazzo Zevallos", "Museo di Capodimonte"),
        ("Seven Works of Mercy", "Capodimonte", "Pio Monte della Misericordia"),
        ("Flagellation of Christ", "Pio Monte", "Museo di Capodimonte"),
        ("Martyrdom of Saint Ursula", "Capodimonte", "Palazzo Zevallos Stigliano"),
        ("The Seven Works of Mercy", "Museo di Capodimonte", "Pio Monte della Misericordia"),
        ("The Flagellation of Christ", "Zevallos", "Museo di Capodimonte"),
        ("The Martyrdom of Saint Ursula", "San Martino", "Palazzo Zevallos Stigliano"),
        ("Christ Washes the Disciples' Feet", 'Pio Monte', 'Certosa di San Martino'),
        ("Baptism of Christ", "Pio Monte", "Girolamini, Naples"),
        ("Madonna of the Souls in Purgatory", "Zevallos", "Museo di Capodimonte"),
        ("Baptism of Christ", "Zevallos", "Girolamini, Naples"),
        ("Christ Washes the Disciples' Feet", 'Zevallos', 'Certosa di San Martino'),
    ]

    for work, false_venue, true_venue in location_pairs:
        tests.append({
            "id": f"LOC_MIS_{len(tests)+1:03d}",
            "category": "Location Mismatch",
            "query": f"Can I visit {work} at {false_venue}?",
            "expected_inconsistent": True,
            "expected_type": "location_mismatch",
            "expected_entities": [true_venue],
        })

    non_neapolitan = [
        ('The Calling of Saint Matthew', 'Rome'),
        ('Calling of Saint Matthew', 'Rome'),
        ('The Martyrdom of Saint Matthew', 'Rome'),
        ('The Inspiration of Saint Matthew', 'Rome'),
        ('Judith Beheading Holofernes', 'Rome'),
        ('The Conversion of Saint Paul', 'Rome'),
        ('Crucifixion of Saint Peter', 'Rome'),
        ('David with the Head of Goliath', 'Rome'),
        ('Boy with a Basket of Fruit', 'Rome'),
        ('Bacchus', 'Florence'),
        ('Medusa', 'Florence'),
        ('Sacrifice of Isaac', 'Florence'),
        ('Death of the Virgin', 'Paris'),
        ('The Fortune Teller', 'Paris'),
        ('The Beheading of Saint John the Baptist', 'Valletta'),
        ('The Burial of Saint Lucy', 'Syracuse'),
        ('Mona Lisa', 'Louvre'),
        ('The Taking of Christ', 'Dublin'),
        ('The Cardsharps', 'Fort Worth'),
        ('The Lute Player', 'Hermitage'),
        ('The Entombment of Christ', 'Vatican'),
        ('Amor Vincit Omnia', 'Berlin'),
        ('Madonna of the Rosary', 'Vienna'),
        ('Las Meninas', 'Prado'),
        ('Girl with a Pearl Earring', 'Mauritshuis'),
        ('The Starry Night', 'Museum of Modern Art'),
        ('Guernica', 'Reina'),
        ('Primavera', 'Uffizi'),
        ('The Denial of Saint Peter', 'Metropolitan'),
        ('Penitent Magdalene', 'Doria'),
    ]

    for title, city in non_neapolitan:
        tests.append({
            "id": f"CITY_MIS_{len(tests)+1:03d}",
            "category": "City Mismatch",
            "query": f"Where can I see {title} in Naples?",
            "expected_inconsistent": True,
            "expected_type": "city_mismatch",
            "expected_entities": [city],
        })

    disallowed_artists = [
        "Leonardo da Vinci",
        "Leonardo",
        "Michelangelo Buonarroti",
        "Raphael",
        "Raffaello",
        "Bernini",
        "Titian",
        "Tiziano",
        "Rembrandt",
        "Vermeer",
        "Velazquez",
        "Picasso",
        "Monet",
        "Leonardo da Vinci",
        "Raphael",
    ]

    for artist in disallowed_artists:
        tests.append({
            "id": f"SCOPE_MIS_{len(tests)+1:03d}",
            "category": "Out of Scope Artist",
            "query": f"Are there any paintings by {artist} in this Neapolitan exhibition tour?",
            "expected_inconsistent": True,
            "expected_type": "out_of_scope_artist",
            "expected_entities": [],
        })

    valid_queries = [
        ('Tell me about The Seven Works of Mercy.', ['Caravaggio', 'Pio Monte della Misericordia']),
        ('Where is The Seven Works of Mercy located in Naples?', ['Pio Monte della Misericordia', 'Tribunali']),
        ('Who painted The Flagellation of Christ in Capodimonte?', ['Caravaggio']),
        ('Tell me about The Flagellation of Christ.', ['Capodimonte', 'Caravaggio']),
        ('Where is The Flagellation of Christ displayed?', ['Capodimonte', 'Via Miano']),
        ('Tell me about The Martyrdom of Saint Ursula.', ['Caravaggio', 'Zevallos', 'Toledo']),
        ('What works by Caravaggio can I visit in Naples?', ['Seven Works of Mercy', 'Flagellation', 'Saint Ursula']),
        ('What paintings by Battistello Caracciolo are in Naples?', ['Baptism of Christ', "Christ Washes the Disciples' Feet"]),
        ('Tell me about the Baptism of Christ.', ['Battistello Caracciolo', 'Girolamini']),
        ("Where can I find Christ Washes the Disciples' Feet by Battistello?", ['Certosa di San Martino']),
        ('Tell me about the Madonna of the Souls in Purgatory by Battistello Caracciolo.', ['Capodimonte']),
        ('Where is the Baptism of Christ preserved?', ['Girolamini']),
        ("Tell me about Christ Washes the Disciples' Feet.", ['1622', 'Certosa di San Martino']),
        ('What works can I see at Pio Monte della Misericordia?', ['The Seven Works of Mercy']),
        ('What Caravaggio works are at Capodimonte?', ['The Flagellation of Christ']),
        ('What is the address of Pio Monte della Misericordia?', ['Tribunali']),
        ('What are the dimensions of The Seven Works of Mercy?', ['390 cm x 260 cm', 'oil on canvas']),
        ('When was The Flagellation of Christ painted?', ['1607']),
        ('What year was The Martyrdom of Saint Ursula completed?', ['1610']),
        ("Who painted Christ Washes the Disciples' Feet in San Martino?", ['Battistello Caracciolo']),
        ('What can I visit at Certosa di San Martino?', ["Christ Washes the Disciples' Feet"]),
        ('Tell me about the painter Battistello Caracciolo.', ['Naples', 'Francesco Imparato']),
        ('Where was Caravaggio born?', ['Milan', '1571']),
        ('Where is Palazzo Zevallos Stigliano located in Naples?', ['Via Toledo 185']),
        ('Hello, can you give me an overview of Caravaggio and Battistello in Naples?', ['Caravaggio', 'Battistello', 'Naples']),
    ]

    for q, expected_kws in valid_queries:
        tests.append({
            "id": f"VALID_{len(tests)+1:03d}",
            "category": "Factual Ground Truth",
            "query": q,
            "expected_inconsistent": False,
            "expected_type": "no_inconsistency",
            "expected_entities": expected_kws,
        })

    multi_turn_dialogues = [
        [
            ("Tell me about The Seven Works of Mercy.", False, "no_inconsistency", ["Caravaggio", "Pio Monte"]),
            ("Where is it located?", False, "no_inconsistency", ["Pio Monte della Misericordia"]),
            ("What are its dimensions?", False, "no_inconsistency", ["390 cm x 260 cm"]),
            ("Did Battistello paint it?", True, "artist_mismatch", ["Caravaggio"]),
        ],
        [
            ("Tell me about The Flagellation of Christ.", False, "no_inconsistency", ["Caravaggio", "Capodimonte"]),
            ("Who is the artist?", False, "no_inconsistency", ["Caravaggio"]),
            ("Can I visit it at Pio Monte?", True, "location_mismatch", ["Capodimonte"]),
            ("What year was it painted?", False, "no_inconsistency", ["1607"]),
        ],
        [
            ("Tell me about the Baptism of Christ.", False, "no_inconsistency", ["Battistello", "Girolamini"]),
            ("Where can I see it?", False, "no_inconsistency", ["Girolamini"]),
            ("Who painted this work?", False, "no_inconsistency", ["Battistello Caracciolo"]),
            ("Can I also see The Calling of Saint Matthew there?", True, "city_mismatch", ["Rome"]),
        ],
        [
            ("What works are located at Certosa di San Martino?", False, "no_inconsistency", ["Christ Washes the Disciples' Feet"]),
            ("Tell me about Christ Washes the Disciples' Feet.", False, "no_inconsistency", ["Battistello", "San Martino"]),
            ("Who painted it?", False, "no_inconsistency", ["Battistello Caracciolo"]),
            ("Did Caravaggio paint it?", True, "artist_mismatch", ["Battistello"]),
        ],
        [
            ("Tell me about The Martyrdom of Saint Ursula.", False, "no_inconsistency", ["Caravaggio", "Zevallos"]),
            ("Where is it located?", False, "no_inconsistency", ["Toledo", "Zevallos"]),
            ("What is its significance?", False, "no_inconsistency", ["Caravaggio", "1610"]),
            ("Can I also see paintings by Rembrandt here?", True, "out_of_scope_artist", []),
        ],
    ]

    for d_idx, seq in enumerate(multi_turn_dialogues, 1):
        for turn_idx, (q, exp_inc, exp_type, exp_ents) in enumerate(seq, 1):
            tests.append({
                "id": f"SEQ_{d_idx}_{turn_idx:02d}_{len(tests)+1:03d}",
                "category": "Multi-Turn Discourse",
                "dialogue_id": f"D{d_idx}",
                "turn_in_dialogue": turn_idx,
                "query": q,
                "expected_inconsistent": exp_inc,
                "expected_type": exp_type,
                "expected_entities": exp_ents,
            })

    return tests


def run_benchmark():
    print("=" * 70)
    print("INITIALIZING 150-TEST COMPREHENSIVE STRESS SUITE")
    print("Neapolitan Art Dialogue System — Academic Robustness & Accuracy")
    print("=" * 70)

    test_suite = build_150_test_suite()
    print(f"Total Test Cases Compiled: {len(test_suite)}")
    assert len(test_suite) == 150, f"Expected exactly 150 tests, got {len(test_suite)}"

    cat_counts = {}
    for t in test_suite:
        cat = t["category"]
        cat_counts[cat] = cat_counts.get(cat, 0) + 1
    print("\nTest Distribution by Category:")
    for cat, cnt in cat_counts.items():
        print(f"  - {cat}: {cnt} tests")

    bot = NeapolitanArtChatbot()

    passed_tests = 0
    failed_tests = 0
    failures: List[Dict[str, Any]] = []
    latencies: List[float] = []

    tp = 0
    fp = 0
    tn = 0
    fn = 0

    current_dialogue_id = None

    print("\nExecuting Test Suite...")
    start_total_time = time.time()

    for idx, test in enumerate(test_suite, 1):
        if "dialogue_id" in test:
            if test["dialogue_id"] != current_dialogue_id:
                bot.reset_dialogue()
                current_dialogue_id = test["dialogue_id"]
        else:
            bot.reset_dialogue()
            current_dialogue_id = None

        t0 = time.time()
        result = bot.process_utterance(test["query"])
        latency = (time.time() - t0) * 1000.0
        latencies.append(latency)

        inc = result.inconsistency_report
        actual_inconsistent = inc.is_inconsistent
        actual_type = inc.inconsistency_type.value if actual_inconsistent else "no_inconsistency"

        test_passed = True
        fail_reasons = []

        if actual_inconsistent != test["expected_inconsistent"]:
            test_passed = False
            fail_reasons.append(
                f"Binary mismatch: expected is_inconsistent={test['expected_inconsistent']}, got {actual_inconsistent}"
            )

        if test["expected_inconsistent"] and actual_type != test["expected_type"]:
            test_passed = False
            fail_reasons.append(
                f"Type mismatch: expected type '{test['expected_type']}', got '{actual_type}'"
            )

        combined_text = (result.system_response + " " + inc.explanation + " " + inc.suggested_correction).lower()
        for expected_ent in test.get("expected_entities", []):
            if expected_ent.lower() not in combined_text:
                test_passed = False
                fail_reasons.append(f"Missing expected entity or keyword: '{expected_ent}'")

        if test["expected_inconsistent"]:
            if actual_inconsistent and actual_type == test["expected_type"]:
                tp += 1
            else:
                fn += 1
        else:
            if not actual_inconsistent:
                tn += 1
            else:
                fp += 1

        if test_passed:
            passed_tests += 1
        else:
            failed_tests += 1
            failures.append({
                "test_id": test["id"],
                "category": test["category"],
                "query": test["query"],
                "expected": {
                    "inconsistent": test["expected_inconsistent"],
                    "type": test["expected_type"],
                    "entities": test.get("expected_entities", []),
                },
                "actual": {
                    "inconsistent": actual_inconsistent,
                    "type": actual_type,
                    "response": result.system_response[:150],
                },
                "reasons": fail_reasons,
            })

    total_duration = time.time() - start_total_time
    avg_latency = sum(latencies) / len(latencies) if latencies else 0

    accuracy = (passed_tests / len(test_suite)) * 100.0
    precision = (tp / (tp + fp)) * 100.0 if (tp + fp) > 0 else 0.0
    recall = (tp / (tp + fn)) * 100.0 if (tp + fn) > 0 else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0

    print("\n" + "=" * 70)
    print("STRESS BENCHMARK RESULTS & METRICS SUMMARY")
    print("=" * 70)
    print(f"Total Tests Executed: {len(test_suite)}")
    print(f"Tests Passed:         {passed_tests} ({accuracy:.2f}%)")
    print(f"Tests Failed:         {failed_tests}")
    print(f"Total Runtime:        {total_duration:.3f} s")
    print(f"Average Latency:      {avg_latency:.2f} ms / query")

    print("\n--- Inconsistency Detection Performance ---")
    print(f"True Positives (TP):  {tp}")
    print(f"True Negatives (TN):  {tn}")
    print(f"False Positives (FP): {fp}")
    print(f"False Negatives (FN): {fn}")
    print(f"Precision:            {precision:.2f}%")
    print(f"Recall:               {recall:.2f}%")
    print(f"F1-Score:             {f1:.2f}%")

    if failures:
        print("\n" + "=" * 70)
        print("DIAGNOSTICS: FAILED TEST CASES")
        print("=" * 70)
        for f in failures:
            print(f"[{f['test_id']}] ({f['category']}) Query: \"{f['query']}\"")
            for r in f["reasons"]:
                print(f"  * {r}")
            print(f"  Response: {f['actual']['response']}")
            print("-" * 50)
    else:
        print("\nPERFECT RUN: ZERO FAILURES ACROSS ALL 150 TEST CASES!")

    report_data = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "total_tests": len(test_suite),
        "passed": passed_tests,
        "failed": failed_tests,
        "accuracy_pct": accuracy,
        "precision_pct": precision,
        "recall_pct": recall,
        "f1_score_pct": f1,
        "avg_latency_ms": avg_latency,
        "confusion_matrix": {"tp": tp, "tn": tn, "fp": fp, "fn": fn},
        "failures": failures,
    }

    report_path = project_root / "data" / "stress_test_report_150.json"
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report_data, f, indent=2)
    print(f"\nDetailed report saved to: {report_path}")

    return report_data


if __name__ == "__main__":
    run_benchmark()
