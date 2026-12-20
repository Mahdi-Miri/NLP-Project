import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.settings import config
from src.dialogue.chatbot import NeapolitanArtChatbot


def main():
    print("=" * 65)
    print("Neapolitan Art Conversational System (Academic CLI)")
    print("Works by Caravaggio & Battistello Caracciolo in Naples")
    print("Type 'exit' or 'quit' to terminate. Type 'reset' to clear context.")
    print("=" * 65)

    use_llm = "--llm" in sys.argv[1:]
    bot = NeapolitanArtChatbot()
    if use_llm:
        if bot.llm_available():
            print(f"LLM mode ON ({config.llm.model} via Ollama). The first answer warms up the model and is slower.")
        else:
            print(f"LLM mode requested but unavailable ({bot.llm_unavailable_reason}); using the rule-based engine.")
            use_llm = False

    while True:
        try:
            user_input = input("\nUser > ").strip()
            if not user_input:
                continue
            if user_input.lower() in ["exit", "quit"]:
                print("Session ended.")
                break
            if user_input.lower() == "reset":
                bot.reset_dialogue()
                print("Dialogue context reset to initial state.")
                continue

            result = bot.process_utterance(user_input, use_llm=use_llm)

            if result.inconsistency_report.is_inconsistent:
                inc = result.inconsistency_report
                print(f"\n[INCONSISTENCY DETECTED: {inc.inconsistency_type.value.upper()}]")
                print(f"Explanation: {inc.explanation}")
                print(f"Correction: {inc.suggested_correction}")

            print(f"\nSystem Response:\n{result.system_response}")
            source = result.answer_source + (f", {result.llm_seconds} s" if result.llm_seconds else "")
            print(f"[Answer engine: {source}]")
            if result.llm_cypher:
                print(f"[Cypher: {result.llm_cypher}]")
            if result.llm_note:
                print(f"[LLM fallback reason: {result.llm_note}]")
            print(f"\n[Dialogue State: Artist='{result.active_artist}', Artwork='{result.active_artwork}', Location='{result.active_location}']")

        except KeyboardInterrupt:
            print("\nExiting...")
            break


if __name__ == "__main__":
    main()
