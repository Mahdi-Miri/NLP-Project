import pytest
from src.data_pipeline.graph_db import NeapolitanArtGraph
from src.data_pipeline.sparql_client import DBpediaSPARQLClient
from src.dialogue.chatbot import NeapolitanArtChatbot


@pytest.fixture(scope="module")
def graph_instance():
    graph = NeapolitanArtGraph()
    corpus = DBpediaSPARQLClient().fetch_neapolitan_corpus(force_refresh=False)
    graph.populate(corpus)
    return graph


@pytest.fixture
def bot(graph_instance):
    return NeapolitanArtChatbot(graph=graph_instance)


def test_single_turn_artwork_inquiry(bot):
    res = bot.process_utterance("Tell me about The Flagellation of Christ.")
    assert "Caravaggio" in res.system_response
    assert "Capodimonte" in res.system_response
    assert res.active_artwork == "The Flagellation of Christ"
    assert res.active_artist == "Caravaggio"


def test_multi_turn_coreference(bot):
    bot.process_utterance("Where can I find The Seven Works of Mercy?")
    res2 = bot.process_utterance("Who painted it?")
    assert "Caravaggio" in res2.system_response
    assert res2.active_artwork == "The Seven Works of Mercy"


def test_artist_listing(bot):
    res = bot.process_utterance("What works by Battistello can I see in Naples?")
    assert "Baptism of Christ" in res.system_response
    assert "Christ Washes the Disciples' Feet" in res.system_response
    assert "Madonna of the Souls in Purgatory" in res.system_response
    assert res.active_artist == "Battistello Caracciolo"


def test_graph_contains_only_dbpedia_sourced_nodes(graph_instance):
    rows = graph_instance.neo4j_store.run_cypher(
        "MATCH (n) WHERE NOT n:Subject AND coalesce(n.source, '') <> 'DBpedia' RETURN count(n) AS bad"
    )
    assert rows[0]["bad"] == 0


def test_battistello_works_have_dbpedia_locations(graph_instance):
    works = graph_instance.get_artworks_by_artist("Battistello")
    assert len(works) >= 3
    assert all(w["location"] for w in works)


def test_artist_birth_question_uses_dbpedia(bot):
    bot.process_utterance("Tell me about Caravaggio.")
    res = bot.process_utterance("Where was he born?")
    assert "Milan" in res.system_response
    assert "1571" in res.system_response


def test_artwork_dimensions_from_dbpedia(bot):
    res = bot.process_utterance("What are the dimensions of The Seven Works of Mercy?")
    assert "390" in res.system_response and "260" in res.system_response


def test_death_question_with_question_mark_uses_dbpedia(bot):
    res = bot.process_utterance("When did Caravaggio die?")
    assert "1610-07-18" in res.system_response and "Porto Ercole" in res.system_response
