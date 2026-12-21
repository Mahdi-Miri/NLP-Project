import logging
import re
import threading
from typing import Any, Dict, List, Optional, Tuple
from pydantic import BaseModel

from src.data_pipeline.graph_db import NeapolitanArtGraph
from src.dialogue.entity_index import EntityIndex
from src.dialogue.graph_rag import GraphRAGAnswerer
from src.dialogue.inconsistency import InconsistencyDetector, InconsistencyReport, InconsistencyType
from src.dialogue.state_tracker import DialogueStateTracker

logger = logging.getLogger(__name__)


class ChatbotTurnResult(BaseModel):
    user_utterance: str
    system_response: str
    inconsistency_report: InconsistencyReport
    active_artist: Optional[str] = None
    active_artwork: Optional[str] = None
    active_location: Optional[str] = None
    answer_source: str = "rule-based"
    llm_cypher: Optional[str] = None
    llm_note: Optional[str] = None
    llm_seconds: Optional[float] = None


class NeapolitanArtChatbot:
    def __init__(self, graph: Optional[NeapolitanArtGraph] = None):
        self.graph = graph or NeapolitanArtGraph()
        self.detector = InconsistencyDetector(self.graph)
        self.tracker = DialogueStateTracker()
        self.index = EntityIndex(self.graph)
        self._graph_rag: Optional[GraphRAGAnswerer] = None
        self.llm_unavailable_reason: Optional[str] = None
        self._warming = False
        self._last_failed_cypher: Optional[str] = None

    def _get_graph_rag(self) -> Optional[GraphRAGAnswerer]:
        if self._graph_rag is None and self.llm_unavailable_reason is None:
            try:
                self._graph_rag = GraphRAGAnswerer(self.graph, self.index)
            except Exception as exc:
                self.llm_unavailable_reason = f"{type(exc).__name__}: {exc}"
        return self._graph_rag

    def llm_available(self) -> bool:
        return self._get_graph_rag() is not None

    def warm_up_llm(self) -> None:
        rag = self._get_graph_rag()
        if rag is not None and not self._warming:
            self._warming = True
            threading.Thread(target=rag.warm_up, daemon=True).start()

    def process_utterance(self, utterance: str, use_llm: bool = False) -> ChatbotTurnResult:
        clean_utterance = utterance.strip()
        state = self.tracker.get_state()
        state_dict = {
            "active_artist": state.active_artist,
            "active_artwork": state.active_artwork,
            "active_location": state.active_location,
        }

        inconsistency = self.detector.detect_inconsistencies(clean_utterance, state_dict)

        if inconsistency.is_inconsistent:
            response_text = self._format_inconsistency_response(inconsistency)
            self.tracker.update_with_turn(
                user_utterance=clean_utterance,
                system_response=response_text,
                inconsistency=inconsistency,
            )
            return ChatbotTurnResult(
                user_utterance=clean_utterance,
                system_response=response_text,
                inconsistency_report=inconsistency,
                active_artist=state.active_artist,
                active_artwork=state.active_artwork.get("title") if state.active_artwork else None,
                active_location=state.active_location.get("name") if state.active_location else None,
                answer_source="inconsistency detector",
            )

        fallback_note: Optional[str] = None
        if use_llm:
            llm_turn, fallback_note = self._answer_with_llm(clean_utterance, state)
            if llm_turn is not None:
                return llm_turn

        anaphora = self.tracker.resolve_anaphora(clean_utterance)

        identified_artwork = self._extract_artwork(clean_utterance) or anaphora.get("artwork")
        identified_artist = self._extract_artist(clean_utterance) or anaphora.get("artist")
        identified_location = self._extract_location(clean_utterance) or anaphora.get("location")
        if identified_location:
            identified_location = self._location_record(identified_location.get("uri") or identified_location.get("name")) or identified_location

        response_text = self._generate_response(
            utterance=clean_utterance,
            artwork=identified_artwork,
            artist=identified_artist,
            location=identified_location,
        )

        self.tracker.update_with_turn(
            user_utterance=clean_utterance,
            system_response=response_text,
            artwork=identified_artwork,
            artist=identified_artist,
            location=identified_location,
            inconsistency=inconsistency,
        )

        curr_state = self.tracker.get_state()
        return ChatbotTurnResult(
            user_utterance=clean_utterance,
            system_response=response_text,
            inconsistency_report=inconsistency,
            answer_source="rule-based (LLM fallback)" if fallback_note else "rule-based",
            llm_note=fallback_note,
            llm_cypher=self._last_failed_cypher if fallback_note else None,
            active_artist=curr_state.active_artist,
            active_artwork=curr_state.active_artwork.get("title") if curr_state.active_artwork else None,
            active_location=curr_state.active_location.get("name") if curr_state.active_location else None,
        )

    def _answer_with_llm(self, utterance: str, state: Any) -> Tuple[Optional[ChatbotTurnResult], Optional[str]]:
        rag = self._get_graph_rag()
        if rag is None:
            return None, f"LLM mode unavailable ({self.llm_unavailable_reason})"
        names = {
            "active_artist": state.active_artist,
            "active_artwork": state.active_artwork.get("title") if state.active_artwork else None,
            "active_location": state.active_location.get("name") if state.active_location else None,
        }
        result = rag.answer(utterance, names)
        if not result.ok:
            self._last_failed_cypher = result.cypher
            return None, result.error
        if result.verdict != "consistent":
            report = InconsistencyReport(
                is_inconsistent=True,
                inconsistency_type=InconsistencyType(result.verdict),
                explanation=result.text,
            )
            self.tracker.update_with_turn(user_utterance=utterance, system_response=result.text, inconsistency=report)
            current = self.tracker.get_state()
        else:
            report = InconsistencyReport(is_inconsistent=False)
            entities = rag.entities_from_rows(result.rows)
            self.tracker.update_with_turn(
                user_utterance=utterance,
                system_response=result.text,
                artwork=entities["artwork"],
                artist=entities["artist"],
                location=entities["location"],
            )
            current = self.tracker.get_state()
        return (
            ChatbotTurnResult(
                user_utterance=utterance,
                system_response=result.text,
                inconsistency_report=report,
                active_artist=current.active_artist,
                active_artwork=current.active_artwork.get("title") if current.active_artwork else None,
                active_location=current.active_location.get("name") if current.active_location else None,
                answer_source="llm-graphrag",
                llm_cypher=result.cypher,
                llm_seconds=result.seconds,
            ),
            None,
        )

    def _format_inconsistency_response(self, inc: InconsistencyReport) -> str:
        if inc.explanation and inc.suggested_correction:
            return f"To clarify, {inc.explanation} {inc.suggested_correction}"
        return inc.explanation or inc.suggested_correction or "I noticed an inconsistency in that statement."

    def _extract_artwork(self, query: str) -> Optional[Dict[str, Any]]:
        return self.index.find_artwork(query)

    def _extract_artist(self, query: str) -> Optional[str]:
        return self.index.find_artist(query)

    def _extract_location(self, query: str) -> Optional[Dict[str, Any]]:
        return self.index.find_location(query)

    def _location_record(self, name_or_uri: Optional[str]) -> Dict[str, Any]:
        for loc in self.index.locations:
            if name_or_uri and (loc["uri"] == name_or_uri or loc["name"] == name_or_uri):
                return loc
        return {}

    @staticmethod
    def _join(parts: List[str]) -> str:
        parts = [p for p in parts if p]
        if len(parts) <= 1:
            return "".join(parts)
        return ", ".join(parts[:-1]) + " and " + parts[-1]

    def _quoted(self, titles: List[str]) -> str:
        return self._join(["'" + t + "'" for t in titles])

    def _artwork_facts(self, art: Dict[str, Any]) -> str:
        bits = []
        if art.get("year"):
            bits.append(f"painted in {art['year']}")
        if art.get("medium"):
            bits.append(f"executed in {art['medium'].lower()}")
        if art.get("dimensions"):
            bits.append(f"measuring {art['dimensions']}")
        return self._join(bits)

    def _artwork_place(self, art: Dict[str, Any]) -> str:
        loc = art.get("location") or ""
        if not loc:
            return ""
        addr = art.get("address") or ""
        return f"{loc} ({addr})" if addr else loc

    def _generate_response(
        self,
        utterance: str,
        artwork: Optional[Dict[str, Any]],
        artist: Optional[str],
        location: Optional[Dict[str, Any]],
    ) -> str:
        u_lower = utterance.lower()

        if artwork:
            title = artwork["title"]
            who = artwork["artist"]
            place = self._artwork_place(artwork)
            facts = self._artwork_facts(artwork)
            loc_rec = self._location_record(artwork.get("location_uri"))

            if any(w in u_lower for w in ["where", "location", "address", "visit", "venue", "how to see", "find"]):
                if place:
                    resp = f"'{title}' by {who} is on display at {place}."
                    if loc_rec.get("website"):
                        resp += f" More information: {loc_rec['website']}."
                    return resp + (f" It was {facts}." if facts else "")
                return f"DBpedia does not record where '{title}' by {who} is displayed."

            if any(w in u_lower for w in ["who painted", "who is the artist", "author", "creator", "painter"]):
                resp = f"'{title}' was created by {who}" + (f" in {artwork['year']}" if artwork.get("year") else "") + "."
                return resp + (f" You can view it in Naples at {artwork['location']}." if artwork.get("location") else "")

            if any(w in u_lower for w in ["dimension", "size", "measure", "height", "width", "medium", "canvas"]):
                parts = []
                if artwork.get("medium"):
                    parts.append(f"is executed in {artwork['medium'].lower()}")
                if artwork.get("dimensions"):
                    parts.append(f"measures {artwork['dimensions']}")
                if parts:
                    return f"'{title}' " + " and ".join(parts) + (f". It is on display at {artwork['location']}." if artwork.get("location") else ".")
                return f"DBpedia has no medium or dimensions recorded for '{title}'."

            if any(w in u_lower for w in ["significance", "meaning", "importance", "history", "about this", "context"]):
                text = artwork.get("abstract") or artwork.get("description") or ""
                resp = f"Regarding '{title}', DBpedia describes it as: {text}. " if text else f"Regarding '{title}', "
                resp += f"It is a work by {who}" + (f", {facts}" if facts else "") + "."
                return resp + (f" It is preserved at {artwork['location']} in Naples." if artwork.get("location") else "")

            if any(w in u_lower for w in ["year", "when", "date", "period", "completed"]):
                if artwork.get("year"):
                    return f"'{title}' was painted by {who} in {artwork['year']}." + (f" It can be viewed in Naples at {artwork['location']}." if artwork.get("location") else "")
                return f"DBpedia does not record the year of '{title}' by {who}."

            lead = f"'{title}'"
            if artwork.get("italian_title"):
                lead += f" ({artwork['italian_title']})"
            lead += f" is a work by {who}" + (f", {facts}" if facts else "") + "."
            paragraphs = [lead]
            if place:
                paragraphs.append(f"It is on display in Naples at {place}.")
            if artwork.get("description"):
                paragraphs.append(f"DBpedia describes it as: {artwork['description']}.")
            return "\n\n".join(paragraphs)

        if location:
            loc_name = location["name"]
            addr = location.get("address") or ""
            paragraphs = [f"{loc_name} is located in Naples" + (f" at {addr}." if addr else ".")]
            if location.get("description"):
                paragraphs[0] += f" DBpedia describes it as: {location['description']}."
            extra = []
            if location.get("established"):
                extra.append(f"it was established in {location['established']}")
            if location.get("latitude") is not None and location.get("longitude") is not None:
                extra.append(f"its coordinates are {location['latitude']:.4f}, {location['longitude']:.4f}")
            if extra:
                paragraphs.append(self._join(extra).capitalize() + ".")
            if location.get("website"):
                paragraphs.append(f"Official website: {location['website']}")
            works_here = [a for a in self.index.artworks if a.get("location_uri") == location["uri"]]
            if works_here:
                lines = [f"- '{w['title']}' by {w['artist']}" + (f" ({w['year']})" if w.get("year") else "") for w in works_here]
                if len(works_here) == 1:
                    paragraphs.append(f"On display here in our collection is {lines[0][2:]}.")
                else:
                    paragraphs.append(f"In this collection, you can visit {len(works_here)} cataloged works:\n" + "\n".join(lines))
            else:
                names = self._join([a["name"] for a in self.index.artists])
                paragraphs.append(f"No works by {names} are cataloged at this location.")
            return "\n\n".join(paragraphs)

        if artist:
            works = self.graph.get_artworks_by_artist(artist)
            info = next((a for a in self.index.artists if a["name"].lower() == artist.lower()), {})
            paragraphs = []

            if re.search(r"\b(born|birth|birthplace|native)\b", u_lower) and (info.get("birth_date") or info.get("birth_place")):
                resp = f"{artist} was born"
                if info.get("birth_place"):
                    resp += f" in {info['birth_place']}"
                if info.get("birth_date"):
                    resp += f" on {info['birth_date']}"
                return resp + "."
            if re.search(r"\b(die|died|dies|death|dead)\b", u_lower) and (info.get("death_date") or info.get("death_place")):
                resp = f"{artist} died"
                if info.get("death_place"):
                    resp += f" in {info['death_place']}"
                if info.get("death_date"):
                    resp += f" on {info['death_date']}"
                return resp + "."

            is_bio_query = any(
                w in u_lower
                for w in ["who is", "who was", "biography", "movement", "style", "life", "tell me about", "about who", "who he", "who she", "trained", "teacher"]
            )
            if is_bio_query:
                sentence = info.get("name", artist)
                if info.get("birth_name"):
                    sentence = f"{info['birth_name']}, known as {info['name']},"
                if info.get("description"):
                    sentence += f" is described on DBpedia as: {info['description']}."
                else:
                    sentence += " is an artist documented on DBpedia."
                paragraphs.append(sentence)
                life = []
                if info.get("birth_date"):
                    life.append(f"born on {info['birth_date']}" + (f" in {info['birth_place']}" if info.get("birth_place") else ""))
                if info.get("death_date"):
                    life.append(f"died on {info['death_date']}" + (f" in {info['death_place']}" if info.get("death_place") else ""))
                if life:
                    paragraphs.append("He was " + " and ".join(life) + ".")
                if info.get("movement"):
                    paragraphs.append(f"His movement: {info['movement']}.")
                if info.get("training"):
                    paragraphs.append(f"According to DBpedia he trained under {info['training']}.")
            if works:
                paragraphs.append(f"You can visit {len(works)} works by {artist} in the urban area of Naples:")
                paragraphs.append("\n".join(
                    f"- '{a['title']}'" + (f" ({a['year']})" if a.get("year") else "") + (f" at {a['location']}" if a.get("location") else "")
                    for a in works
                ))
                paragraphs.append("Feel free to ask about any of these paintings or their locations.")
            else:
                paragraphs.append(f"No works by {artist} are cataloged in Naples in DBpedia.")
            return "\n\n".join(paragraphs)

        if any(w in u_lower for w in ["hello", "hi", "help", "guide", "overview", "what can you do", "intro"]):
            lines = []
            for a in self.index.artists:
                titles = [w["title"] for w in self.index.artworks if w["artist"] == a["name"]]
                example = f" (e.g. {self._quoted(titles[:3])})" if titles else ""
                lines.append(f"- {a['name']}: {len(titles)} works in Naples{example}")
            return (
                "Welcome to the Neapolitan Artistic Heritage Guide. All of my knowledge comes from DBpedia, "
                "queried with SPARQL and stored in a Neo4j graph.\n\n"
                "Our catalog includes:\n" + "\n".join(lines) + "\n"
                f"- Historic sites: {len(self.index.locations)} museums and churches in Naples.\n\n"
                "You can ask about specific paintings, artist biographies, venues, or where to see a work."
            )

        examples = [w["title"] for w in self.index.artworks[:3]]
        venues = [l["name"] for l in self.index.locations[:2]]
        return (
            "I could not identify a specific artwork, artist, or venue from your question. "
            f"You can ask about works such as {self._quoted(examples)}, "
            f"or about venues like {self._join(venues)}."
        )

    def reset_dialogue(self):
        self.tracker.reset()
