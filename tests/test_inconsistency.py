import pytest
from src.data_pipeline.graph_db import NeapolitanArtGraph
from src.data_pipeline.sparql_client import DBpediaSPARQLClient
from src.dialogue.inconsistency import InconsistencyDetector, InconsistencyType


@pytest.fixture(scope="module")
def graph_instance():
    client = DBpediaSPARQLClient()
    corpus = client.fetch_neapolitan_corpus()
    graph = NeapolitanArtGraph()
    graph.populate(corpus)
    return graph


@pytest.fixture(scope="module")
def detector(graph_instance):
    return InconsistencyDetector(graph_instance)


def test_artist_mismatch_detection(detector):
    report = detector.detect_inconsistencies("Did Battistello Caracciolo paint The Seven Works of Mercy?")
    assert report.is_inconsistent is True
    assert report.inconsistency_type == InconsistencyType.ARTIST_MISMATCH
    assert "Caravaggio" in report.suggested_correction


def test_location_mismatch_detection(detector):
    report = detector.detect_inconsistencies("Can I visit The Seven Works of Mercy at Capodimonte?")
    assert report.is_inconsistent is True
    assert report.inconsistency_type == InconsistencyType.LOCATION_MISMATCH
    assert "Pio Monte della Misericordia" in report.suggested_correction


def test_city_mismatch_detection(detector):
    report = detector.detect_inconsistencies("Where can I see The Calling of Saint Matthew in Naples?")
    assert report.is_inconsistent is True
    assert report.inconsistency_type == InconsistencyType.CITY_MISMATCH
    assert "Rome" in report.explanation


def test_out_of_scope_artist(detector):
    report = detector.detect_inconsistencies("Are there works by Leonardo da Vinci in this Naples tour?")
    assert report.is_inconsistent is True
    assert report.inconsistency_type == InconsistencyType.OUT_OF_SCOPE_ARTIST


def test_consistent_query_passes(detector):
    report = detector.detect_inconsistencies("Tell me about The Seven Works of Mercy at Pio Monte della Misericordia.")
    assert report.is_inconsistent is False
    assert report.inconsistency_type == InconsistencyType.NO_INCONSISTENCY


def test_michelangelo_merisi_is_not_flagged_as_out_of_scope(detector):
    report = detector.detect_inconsistencies(
        "Tell me about Michelangelo Merisi da Caravaggio's Seven Works of Mercy."
    )
    assert report.is_inconsistent is False


def test_michelangelo_da_caravaggio_without_merisi_is_not_flagged(detector):
    report = detector.detect_inconsistencies(
        "Tell me about Michelangelo da Caravaggio's Seven Works of Mercy."
    )
    assert report.is_inconsistent is False


def test_real_michelangelo_mentioned_far_from_caravaggio_is_still_flagged(detector):
    report = detector.detect_inconsistencies(
        "Compare Michelangelo's Sistine Chapel ceiling with Caravaggio's Seven Works of Mercy."
    )
    assert report.is_inconsistent is True
    assert report.inconsistency_type == InconsistencyType.OUT_OF_SCOPE_ARTIST
    assert report.claimed_entity == "Michelangelo"


def test_second_unrelated_michelangelo_mention_is_still_flagged(detector):
    report = detector.detect_inconsistencies(
        "Michelangelo Merisi da Caravaggio painted the Seven Works of Mercy, "
        "and by the way Michelangelo also sculpted the David statue."
    )
    assert report.is_inconsistent is True
    assert report.inconsistency_type == InconsistencyType.OUT_OF_SCOPE_ARTIST
    assert report.claimed_entity == "Michelangelo"


def test_which_painter_disambiguation_is_not_flagged(detector):
    report = detector.detect_inconsistencies(
        "Which painter, Caravaggio or Battistello, made the Seven Works of Mercy?"
    )
    assert report.is_inconsistent is False


def test_negated_wrong_artist_claim_is_correctly_flagged(detector):
    report = detector.detect_inconsistencies(
        "I think the Seven Works of Mercy is NOT by Caravaggio, right?"
    )
    assert report.is_inconsistent is True
    assert report.inconsistency_type == InconsistencyType.ARTIST_MISMATCH


def test_negated_correct_statement_is_not_flagged(detector):
    report = detector.detect_inconsistencies(
        "Caravaggio did not paint the Baptism of Christ, correct?"
    )
    assert report.is_inconsistent is False


def test_negated_correct_statement_other_direction_is_not_flagged(detector):
    report = detector.detect_inconsistencies(
        "Battistello did not paint the Seven Works of Mercy, right?"
    )
    assert report.is_inconsistent is False


def test_negated_wrong_claim_about_true_artist_is_flagged(detector):
    report = detector.detect_inconsistencies(
        "The Baptism of Christ was not painted by Battistello, right?"
    )
    assert report.is_inconsistent is True
    assert report.inconsistency_type == InconsistencyType.ARTIST_MISMATCH


def test_battistello_work_attributed_to_caravaggio_is_flagged(detector):
    report = detector.detect_inconsistencies("Is the Baptism of Christ by Caravaggio?")
    assert report.is_inconsistent is True
    assert report.inconsistency_type == InconsistencyType.ARTIST_MISMATCH
    assert "Battistello Caracciolo" in report.explanation


def test_battistello_work_at_wrong_venue_is_flagged(detector):
    report = detector.detect_inconsistencies("Can I see Christ Washes the Disciples' Feet at Capodimonte?")
    assert report.is_inconsistent is True
    assert report.inconsistency_type == InconsistencyType.LOCATION_MISMATCH
    assert "Certosa di San Martino" in report.suggested_correction


def test_out_of_scope_sculptor_from_dbpedia_is_flagged(detector):
    report = detector.detect_inconsistencies("Did Bernini carve something for this tour?")
    assert report.is_inconsistent is True
    assert report.inconsistency_type == InconsistencyType.OUT_OF_SCOPE_ARTIST


def test_generic_reference_title_does_not_cause_false_city_mismatch(detector):
    report = detector.detect_inconsistencies("Tell me about the Liberation of Saint Peter.")
    assert report.is_inconsistent is False


def test_other_version_of_same_subject_is_not_flagged_for_a_naples_work(detector):
    report = detector.detect_inconsistencies("Is the Washing of the Feet in the Vomero?")
    assert report.is_inconsistent is False


def test_asr_misspelled_artist_name_is_still_caught(detector):
    report = detector.detect_inconsistencies("Did Caravagio paint the Baptism of Christ?")
    assert report.is_inconsistent is True
    assert report.inconsistency_type == InconsistencyType.ARTIST_MISMATCH


def test_short_title_and_wrong_venue_is_flagged(detector):
    report = detector.detect_inconsistencies("Can I see the Flagellation at Pio Monte?")
    assert report.is_inconsistent is True
    assert report.inconsistency_type == InconsistencyType.LOCATION_MISMATCH
    assert "Museo di Capodimonte" in report.suggested_correction
