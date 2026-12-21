import json

import pytest

from src.data_pipeline.graph_db import NeapolitanArtGraph
from src.dialogue.chatbot import NeapolitanArtChatbot
from src.dialogue.graph_rag import GraphRAGAnswerer, pronoun_resolved, repair_cypher, validate_cypher, verify_answer


def is_plan_request(messages):
    last_task = next(m["content"] for m in reversed(messages) if m["content"].startswith("TASK:"))
    return last_task.startswith("TASK: PLAN")


class FakeChat:
    def __init__(self, cyphers, answer):
        self.cyphers = list(cyphers)
        self.answer = answer
        self.calls = 0

    def complete(self, messages, schema=None, max_tokens=None, temperature=None, seed=None):
        self.calls += 1
        if is_plan_request(messages):
            return self.cyphers.pop(0) if len(self.cyphers) > 1 else self.cyphers[0]
        return self.answer


GOOD_CYPHER = (
    "MATCH (a:Artwork) WHERE toLower(a.title) CONTAINS 'flagellation' "
    "OPTIONAL MATCH (a)-[:LOCATED_AT]->(l:Location) RETURN a.title AS title, a.year AS year, l.name AS venue"
)


@pytest.fixture(scope="module")
def graph():
    return NeapolitanArtGraph()


def make_bot(graph, chat):
    bot = NeapolitanArtChatbot(graph=graph)
    bot._graph_rag = GraphRAGAnswerer(graph, bot.index, chat=chat)
    return bot


@pytest.mark.parametrize(
    "cypher",
    [
        "MATCH (n) DETACH DELETE n",
        "MATCH (n) SET n.title = 'x' RETURN n",
        "CREATE (n:Artist {name: 'x'}) RETURN n",
        "MERGE (n:Artist {name: 'x'}) RETURN n",
        "CALL dbms.components() YIELD name RETURN name",
        "MATCH (n) RETURN n; MATCH (m) RETURN m",
        "DROP CONSTRAINT artwork_uri_unique",
        "MATCH (n) WHERE n.title = 'x'",
    ],
)
def test_validator_rejects_unsafe_or_incomplete_queries(cypher):
    ok, _ = validate_cypher(cypher, 25)
    assert ok is False


def test_validator_adds_and_caps_limit_and_ignores_keywords_inside_strings():
    ok, cleaned = validate_cypher("MATCH (a:Artwork) WHERE a.title CONTAINS 'set' RETURN a.title", 25)
    assert ok and cleaned.endswith("LIMIT 25")
    ok, cleaned = validate_cypher("MATCH (a:Artwork) RETURN a.title LIMIT 5000", 25)
    assert ok and cleaned.endswith("LIMIT 25")
    ok, cleaned = validate_cypher("MATCH (a:Artwork) RETURN a.title LIMIT 1", 25)
    assert ok and cleaned.endswith("LIMIT 25")


def test_neo4j_session_is_read_only(graph):
    with pytest.raises(Exception):
        graph.neo4j_store.run_read_only("CREATE (n:Intruder {name: 'x'}) RETURN n", 5)
    assert graph.neo4j_store.run_cypher("MATCH (n:Intruder) RETURN count(n) AS c")[0]["c"] == 0


def test_verifier_accepts_grounded_answer_and_rejects_invented_facts():
    rows = [{"title": "The Flagellation of Christ", "year": 1607, "venue": "Museo di Capodimonte", "died": "1635-12-23"}]
    question = "Where is the flagellation?"
    assert verify_answer("The Flagellation of Christ was painted in 1607 and hangs in the Museo di Capodimonte.", rows, question)[0]
    assert not verify_answer("The Flagellation of Christ was painted in 1610.", rows, question)[0]
    assert not verify_answer("It hangs in the Louvre.", rows, question)[0]
    assert verify_answer("It hangs in the Museo di Capodimonte in Naples.", rows, question)[0]
    assert not verify_answer("He died in March.", rows, question)[0]
    assert verify_answer("He died in December.", rows, question)[0]
    assert not verify_answer("It is probably in Capodimonte, I think.", rows, question)[0]
    assert verify_answer("The Flagellation of Christ is one of Caravaggio's works at the Museo di Capodimonte.", [{"artist": "Caravaggio", "venue": "Museo di Capodimonte", "title": "The Flagellation of Christ"}], question)[0]


def test_llm_mode_answers_from_graph_rows_and_updates_state(graph):
    chat = FakeChat([GOOD_CYPHER], "The Flagellation of Christ was painted in 1607 and hangs in the Museo di Capodimonte.")
    bot = make_bot(graph, chat)
    result = bot.process_utterance("Where is that painting with the whipping?", use_llm=True)
    assert result.answer_source == "llm-graphrag"
    assert "Capodimonte" in result.system_response
    assert result.llm_cypher and "LIMIT" in result.llm_cypher
    assert result.active_artwork == "The Flagellation of Christ"
    assert result.active_location == "Museo di Capodimonte"


def test_llm_mode_off_never_calls_the_llm(graph):
    chat = FakeChat([GOOD_CYPHER], "ignored")
    bot = make_bot(graph, chat)
    result = bot.process_utterance("Tell me about the Flagellation of Christ", use_llm=False)
    assert chat.calls == 0
    assert result.answer_source == "rule-based"


def test_invalid_query_is_retried_once_then_succeeds(graph):
    chat = FakeChat(["MATCH (n) DETACH DELETE n", GOOD_CYPHER], "The Flagellation of Christ was painted in 1607 and hangs in the Museo di Capodimonte.")
    result = make_bot(graph, chat).process_utterance("Where is the Flagellation?", use_llm=True)
    assert result.answer_source == "llm-graphrag"


def test_unsafe_queries_fall_back_to_rule_based_engine(graph):
    chat = FakeChat(["MATCH (n) DETACH DELETE n"], "ignored")
    result = make_bot(graph, chat).process_utterance("Tell me about the Flagellation of Christ", use_llm=True)
    assert result.answer_source == "rule-based (LLM fallback)"
    assert "Capodimonte" in result.system_response
    assert "forbidden keyword" in (result.llm_note or "")
    assert graph.neo4j_store.run_cypher("MATCH (n:Artwork) RETURN count(n) AS c")[0]["c"] == 81


def test_answer_that_invents_facts_is_rejected_and_falls_back(graph):
    chat = FakeChat([GOOD_CYPHER], "The Flagellation of Christ was painted in 1999 in Paris.")
    result = make_bot(graph, chat).process_utterance("Tell me about the Flagellation of Christ", use_llm=True)
    assert result.answer_source == "rule-based (LLM fallback)"
    assert "verifier" in (result.llm_note or "")


def test_inconsistency_detector_still_runs_first_in_llm_mode(graph):
    chat = FakeChat([GOOD_CYPHER], "unused")
    result = make_bot(graph, chat).process_utterance("Did Battistello paint the Seven Works of Mercy?", use_llm=True)
    assert result.inconsistency_report.is_inconsistent is True
    assert result.answer_source == "inconsistency detector"
    assert chat.calls == 0


def test_ollama_not_running_makes_llm_mode_unavailable_without_breaking_the_bot(graph, monkeypatch):
    bot = NeapolitanArtChatbot(graph=graph)
    monkeypatch.setattr("src.dialogue.graph_rag.OllamaChat.__init__", lambda self, model=None, base_url=None: (_ for _ in ()).throw(RuntimeError("Ollama is not reachable")))
    result = bot.process_utterance("Tell me about the Flagellation of Christ", use_llm=True)
    assert result.answer_source == "rule-based (LLM fallback)"
    assert "unavailable" in (result.llm_note or "")


def test_planner_prompt_describes_the_whole_database_and_has_few_shot_examples(graph):
    from src.dialogue.llm_prompts import shared_prefix

    bot = NeapolitanArtChatbot(graph=graph)
    messages = shared_prefix(graph, bot.index)
    system = messages[0]["content"]
    for label in ("Artist", "Artwork", "Location", "City", "Subject", "ReferenceArtist", "ReferenceWork"):
        assert f"(:{label})" in system
    for relationship in ("PAINTED", "LOCATED_AT", "IN_CITY", "DEPICTS"):
        assert relationship in system
    for art in bot.index.artworks:
        assert art["title"] in system
    for loc in bot.index.locations:
        assert loc["name"] in system
    assert "in_naples" in system and "read-only" in system.lower()
    plan_pairs = [i for i in range(1, len(messages), 2) if messages[i]["content"].startswith("TASK: PLAN")]
    answer_pairs = [i for i in range(1, len(messages), 2) if messages[i]["content"].startswith("TASK: ANSWER")]
    assert len(plan_pairs) >= 12 and len(answer_pairs) >= 5
    assert "TASK: PLAN" in system and "TASK: ANSWER" in system
    for i in plan_pairs:
        cypher = messages[i + 1]["content"]
        assert not cypher.lstrip().startswith("{")
        ok, _ = validate_cypher(cypher, 25)
        assert ok, cypher
        assert bot.graph.neo4j_store.run_read_only(cypher, 8) is not None


def test_ollama_client_sends_schema_and_deterministic_options(monkeypatch):
    from src.dialogue import graph_rag

    sent = {}

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"message": {"content": "<think>x</think>{\"a\": 1}"}}

    class FakeRequests:
        @staticmethod
        def get(url, timeout):
            class R:
                @staticmethod
                def json():
                    return {"models": [{"name": "qwen2.5:7b"}]}
            return R()

        @staticmethod
        def post(url, json, timeout):
            sent.update(json)
            return Resp()

    monkeypatch.setitem(__import__("sys").modules, "requests", FakeRequests)
    chat = graph_rag.OllamaChat(model="qwen2.5:7b")
    out = chat.complete([{"role": "user", "content": "hi"}], {"type": "object"})
    assert out == '{"a": 1}'
    assert sent["format"] == {"type": "object"}
    assert sent["options"]["temperature"] == 0.0 and sent["stream"] is False
    assert sent["options"]["repeat_penalty"] == 1.0
    assert sent["options"]["top_p"] == 0.8 and sent["options"]["top_k"] == 20
    assert sent["options"]["num_predict"] > 0 and sent["options"]["seed"] == 7


def test_verifier_ignores_quotes_around_titles():
    rows = [{"title": "Baptism of Christ", "venue": "Girolamini"}]
    assert verify_answer("'Baptism of Christ' is at Girolamini.", rows, "Where is the Baptism of Christ?")[0]


def test_verifier_accepts_other_words_of_the_same_entity_name_but_not_unrelated_names():
    rows = [{"n": 3}]
    groups = [{"battistello", "caracciolo"}, {"pio", "monte", "della", "misericordia"}, {"caravaggio"}]
    ok, _ = verify_answer("Three works by Battistello Caracciolo are on display.", rows, "How many works by Battistello can I see?", groups)
    assert ok
    ok, _ = verify_answer("It is at Pio Monte della Misericordia.", [{"venue": "x"}], "Which of his works can I see at Pio Monte?", groups)
    assert ok
    ok, _ = verify_answer("Three works by Caravaggio are on display.", rows, "How many works by Battistello can I see?", groups)
    assert not ok


def test_repair_adds_missing_optional_match_for_undefined_variable():
    bad = "MATCH (p:Artist)-[:PAINTED]->(a:Artwork {in_naples: true}) RETURN a.title AS title, l.name AS venue LIMIT 5"
    fixed, applied = repair_cypher(bad)
    assert applied and "OPTIONAL MATCH (a)-[:LOCATED_AT]->(l:Location)" in fixed
    assert validate_cypher(fixed, 25)[0]
    untouched, applied = repair_cypher("MATCH (a:Artwork) RETURN a.title AS t LIMIT 5")
    assert applied == [] and untouched.startswith("MATCH")


def test_pronouns_are_replaced_by_the_active_entity_but_not_existential_there():
    state = {"active_artwork": "Madonna of the Souls in Purgatory", "active_artist": "Battistello Caracciolo", "active_location": "Museo di Capodimonte"}
    assert pronoun_resolved("Who made it and where is it?", state) == "Who made 'Madonna of the Souls in Purgatory' and where is 'Madonna of the Souls in Purgatory'?"
    assert "Battistello Caracciolo's other work" in pronoun_resolved("what is his other work", state)
    assert "is there parking" in pronoun_resolved("is there parking", state)
    assert pronoun_resolved("what else is there?", {"active_artwork": None, "active_artist": None, "active_location": None}) == "what else is there?"


def test_verifier_guided_retry_rewrites_a_rejected_answer(graph):
    class TwoStepChat(FakeChat):
        def complete(self, messages, schema=None, max_tokens=None, temperature=None, seed=None):
            self.calls += 1
            if is_plan_request(messages):
                return GOOD_CYPHER
            return "The Flagellation of Christ was painted in 1999." if self.calls == 2 else "The Flagellation of Christ was painted in 1607."

    chat = TwoStepChat([GOOD_CYPHER], "")
    result = make_bot(graph, chat).process_utterance("When was the Flagellation painted?", use_llm=True)
    assert result.answer_source == "llm-graphrag"
    assert "1607" in result.system_response and "1999" not in result.system_response


def test_extract_cypher_accepts_plain_text_fences_and_json():
    from src.dialogue.graph_rag import extract_cypher

    assert extract_cypher("MATCH (a:Artwork) RETURN a.title") == "MATCH (a:Artwork) RETURN a.title"
    assert extract_cypher("```cypher\nMATCH (a:Artwork) RETURN a.title\n```") == "MATCH (a:Artwork) RETURN a.title"
    assert extract_cypher('{"cypher": "MATCH (a) RETURN a.title"}') == "MATCH (a) RETURN a.title"


def llm_json(verdict, answer):
    return json.dumps({"verdict": verdict, "answer": answer})


def test_llm_verdict_adds_an_inconsistency_the_rules_do_not_catch(graph):
    chat = FakeChat([GOOD_CYPHER], llm_json("artist_mismatch", "The Flagellation of Christ is by Caravaggio, not by Battistello."))
    bot = make_bot(graph, chat)
    result = bot.process_utterance("Where is the flagellation hanging nowadays?", use_llm=True)
    assert result.inconsistency_report.is_inconsistent is True
    assert result.inconsistency_report.inconsistency_type.value == "artist_mismatch"
    assert result.answer_source == "llm-graphrag"
    assert bot.tracker.get_state().active_artwork is None


def test_consistent_verdict_updates_state_and_invalid_verdict_counts_as_consistent(graph):
    answer = "The Flagellation of Christ was painted in 1607 and hangs in the Museo di Capodimonte."
    for verdict in ("consistent", "nonsense"):
        bot = make_bot(graph, FakeChat([GOOD_CYPHER], llm_json(verdict, answer)))
        result = bot.process_utterance("Where is the flagellation hanging nowadays?", use_llm=True)
        assert result.inconsistency_report.is_inconsistent is False
        assert result.active_artwork == "The Flagellation of Christ"


def test_rule_detector_wins_before_the_llm_and_templates_are_the_last_resort(graph):
    chat = FakeChat(["MATCH (n) DETACH DELETE n"], "ignored")
    bot = make_bot(graph, chat)
    first = bot.process_utterance("Did Battistello paint the Seven Works of Mercy?", use_llm=True)
    assert first.answer_source == "inconsistency detector" and chat.calls == 0
    second = bot.process_utterance("Tell me about the Flagellation of Christ", use_llm=True)
    assert second.answer_source == "rule-based (LLM fallback)"
