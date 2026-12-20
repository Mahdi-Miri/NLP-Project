import logging
import re
from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field

from src.dialogue.entity_index import EntityIndex, normalize_speech

logger = logging.getLogger(__name__)


class InconsistencyType(str, Enum):
    ARTIST_MISMATCH = "artist_mismatch"
    LOCATION_MISMATCH = "location_mismatch"
    CITY_MISMATCH = "city_mismatch"
    OUT_OF_SCOPE_ARTIST = "out_of_scope_artist"
    CONTEXTUAL_CONTRADICTION = "contextual_contradiction"
    NO_INCONSISTENCY = "no_inconsistency"


class InconsistencyReport(BaseModel):
    is_inconsistent: bool = False
    inconsistency_type: InconsistencyType = InconsistencyType.NO_INCONSISTENCY
    explanation: str = ""
    suggested_correction: str = ""
    claimed_entity: Optional[str] = None


class InconsistencyDetector:
    def __init__(self, graph_db: Any):
        self.graph = graph_db
        self.index = EntityIndex(graph_db)

    def detect_inconsistencies(
        self,
        query: str,
        dialogue_state: Optional[Dict[str, Any]] = None,
    ) -> InconsistencyReport:
        q_lower = normalize_speech(query)

        for check in (
            lambda: self._check_out_of_scope_artist(q_lower),
            lambda: self._check_non_neapolitan_artwork(q_lower),
            lambda: self._check_artist_attribution(q_lower, dialogue_state),
            lambda: self._check_location_venue(q_lower, dialogue_state),
            lambda: self._check_contextual_state(q_lower, dialogue_state),
        ):
            report = check()
            if report:
                return report

        return InconsistencyReport(is_inconsistent=False)

    def _scope_names(self) -> str:
        names = [a["name"] for a in self.index.artists]
        return " and ".join(names) if len(names) <= 2 else ", ".join(names[:-1]) + " and " + names[-1]

    def _check_out_of_scope_artist(self, query: str) -> Optional[InconsistencyReport]:
        given_names = self.index.given_names_of_scope_artists()
        for display, aliases in self.index.reference_aliases.items():
            for alias in sorted(aliases, key=len, reverse=True):
                pattern = r"\b" + re.escape(alias) + r"\b"
                for match in re.finditer(pattern, query):
                    if alias in given_names:
                        window = self._word_window(query, match, before_n=2, after_n=4)
                        scope_terms = [t for names in self.index.artist_aliases.values() for t in names]
                        if any(t in window for t in scope_terms):
                            continue
                    return InconsistencyReport(
                        is_inconsistent=True,
                        inconsistency_type=InconsistencyType.OUT_OF_SCOPE_ARTIST,
                        explanation=f"The artist '{display}' is outside the scope of this Neapolitan exhibition.",
                        suggested_correction=f"This system focuses strictly on {self._scope_names()} works visitable in Naples.",
                        claimed_entity=alias.title() if alias != display.lower() else display,
                    )
        return None

    def _word_window(self, query: str, match: re.Match, before_n: int, after_n: int) -> str:
        before = query[: match.start()].split()[-before_n:]
        after = query[match.end():].split()[:after_n]
        return " ".join(before + after)

    def _check_non_neapolitan_artwork(self, query: str) -> Optional[InconsistencyReport]:
        best: Optional[Dict[str, Any]] = None
        best_len = 0
        refers_to_naples_work = self.index.find_artwork(query) is not None
        for entry in self.index.elsewhere_titles:
            if refers_to_naples_work and entry["kind"] == "reference":
                continue
            for t in entry["titles"]:
                if len(t) > best_len and t in query and re.search(r"\b" + re.escape(t) + r"\b", query):
                    best, best_len = entry["item"], len(t)
        if best is None:
            return None
        where = best["location"] + (f", {best['city']}" if best.get("city") and best["city"] not in best["location"] else "")
        samples = ", ".join(f"'{a['title']}' at {a['location']}" for a in self.index.artworks[:3] if a.get("location"))
        suggestion = (
            f"If you are visiting Naples, you can see {self._scope_names()} works such as {samples}."
            if samples else "This system covers only works visitable in Naples."
        )
        return InconsistencyReport(
            is_inconsistent=True,
            inconsistency_type=InconsistencyType.CITY_MISMATCH,
            explanation=f"'{best['title']}' is not in Naples. DBpedia records it at {where}.",
            suggested_correction=suggestion,
            claimed_entity=f"{best['title']} in Naples",
        )

    def _matched_artwork(self, art: Dict[str, Any], query: str, dialogue_state: Optional[Dict[str, Any]]) -> bool:
        if self.index.title_in_query(art, query):
            return True
        fuzzy = self.index.find_artwork(query)
        if fuzzy is not None and fuzzy["uri"] == art["uri"]:
            return True
        if dialogue_state:
            active_art = dialogue_state.get("active_artwork")
            if active_art and active_art.get("title", "").lower() == art["title"].lower():
                return self._has_artwork_pronoun(query)
        return False

    def _check_artist_attribution(
        self, query: str, dialogue_state: Optional[Dict[str, Any]]
    ) -> Optional[InconsistencyReport]:
        for art in self.index.artworks:
            if not self._matched_artwork(art, query, dialogue_state):
                continue
            true_artist = art["artist"]
            other_artist = self.index.other_scope_artist(true_artist)
            if not other_artist:
                continue
            other_terms = self.index.artist_terms(other_artist)
            true_terms = self.index.artist_terms(true_artist)
            painted = f"painted '{art['title']}' around {art['year']}." if art.get("year") else f"painted '{art['title']}'."

            other_form = self.index.surface_form(other_terms, query)
            true_form = self.index.surface_form(true_terms, query)

            for term in ([other_form] if other_form else []):
                pattern = r"\b" + re.escape(term) + r"\b"
                if re.search(pattern, query):
                    if " or " in query and ("who" in query or "which" in query):
                        continue
                    if self._is_negated_before(query, pattern):
                        continue
                    return InconsistencyReport(
                        is_inconsistent=True,
                        inconsistency_type=InconsistencyType.ARTIST_MISMATCH,
                        explanation=f"'{art['title']}' was created by {true_artist}, not {other_artist}.",
                        suggested_correction=f"{true_artist} {painted}",
                        claimed_entity=f"Artist: {other_artist}",
                    )

            for term in ([true_form] if true_form else []):
                pattern = r"\b" + re.escape(term) + r"\b"
                if re.search(pattern, query) and self._is_negated_before(query, pattern):
                    return InconsistencyReport(
                        is_inconsistent=True,
                        inconsistency_type=InconsistencyType.ARTIST_MISMATCH,
                        explanation=f"'{art['title']}' was in fact created by {true_artist}.",
                        suggested_correction=f"{true_artist} {painted}",
                        claimed_entity=f"Artist: not {true_artist}",
                    )
        return None

    def _is_negated_before(self, query: str, term_pattern: str) -> bool:
        match = re.search(term_pattern, query)
        if not match:
            return False
        window = self._word_window(query, match, before_n=5, after_n=5)
        return bool(re.search(r"\b(?:not|n't|never|isn't|wasn't|didn't|doesn't)\b", window))

    def _check_location_venue(
        self, query: str, dialogue_state: Optional[Dict[str, Any]]
    ) -> Optional[InconsistencyReport]:
        for art in self.index.artworks:
            if not art.get("location") or not self._matched_artwork(art, query, dialogue_state):
                continue
            for venue in self.index.locations:
                if venue["uri"] == art.get("location_uri"):
                    continue
                if self.index.location_in_query(venue, query):
                    return InconsistencyReport(
                        is_inconsistent=True,
                        inconsistency_type=InconsistencyType.LOCATION_MISMATCH,
                        explanation=f"'{art['title']}' is not located at {venue['name']}. It is housed at {art['location']}.",
                        suggested_correction=f"To view '{art['title']}', visit {art['location']}" + (f" located at {art['address']}." if art.get("address") else "."),
                        claimed_entity=venue["name"],
                    )
        return None

    def _check_contextual_state(
        self, query: str, dialogue_state: Optional[Dict[str, Any]]
    ) -> Optional[InconsistencyReport]:
        if not dialogue_state:
            return None

        active_artwork = dialogue_state.get("active_artwork")
        active_artist = dialogue_state.get("active_artist")
        if not (active_artwork and active_artist):
            return None

        true_artist = active_artwork.get("artist") or active_artist
        other_artist = self.index.other_scope_artist(true_artist)
        if not other_artist or "instead" in query:
            return None
        mentions_other = self.index.surface_form(self.index.artist_terms(other_artist), query) is not None
        if mentions_other and ("his other work" in query or "did he also paint" in query):
            own = next((a for a in self.index.artworks if a["artist"] == other_artist), None)
            example = f" such as '{own['title']}'" if own else ""
            return InconsistencyReport(
                is_inconsistent=True,
                inconsistency_type=InconsistencyType.CONTEXTUAL_CONTRADICTION,
                explanation=f"We were previously discussing '{active_artwork.get('title')}' by {true_artist}.",
                suggested_correction=f"{other_artist} is a different artist who painted his own works{example}.",
                claimed_entity=f"{other_artist} for {active_artwork.get('title')}",
            )
        return None

    def _has_artwork_pronoun(self, query: str) -> bool:
        patterns = [
            r"\b(it|its|this|that)\b",
            r"\b(this|that|the)\s+(work|painting|canvas|piece|masterpiece)\b",
        ]
        return any(bool(re.search(p, query)) for p in patterns)
