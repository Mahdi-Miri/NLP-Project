import json
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from config.settings import config
from src.dialogue.llm_prompts import answer_request, plan_request, shared_prefix

VERDICTS = ("consistent", "artist_mismatch", "location_mismatch", "city_mismatch", "out_of_scope_artist")
ANSWER_SCHEMA = {
    "type": "object",
    "properties": {"verdict": {"type": "string", "enum": list(VERDICTS)}, "answer": {"type": "string"}},
    "required": ["verdict", "answer"],
}

logger = logging.getLogger(__name__)

FORBIDDEN_KEYWORDS = re.compile(
    r"\b(create|merge|delete|detach|set|remove|drop|call|load|foreach|apoc|dbms|grant|deny|revoke|alter)\b", re.IGNORECASE
)
ALLOWED_START = re.compile(r"^\s*(MATCH|OPTIONAL\s+MATCH|WITH|UNWIND|RETURN)\b", re.IGNORECASE)
STRING_LITERAL = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"")
LIMIT_CLAUSE = re.compile(r"\bLIMIT\s+(\d+)\s*$", re.IGNORECASE)
MONTHS = {"january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12}
DOMAIN_WORDS = {"dbpedia", "naples"}
HEDGES = re.compile(r"\b(i think|probably|likely|perhaps|maybe|as far as i know)\b", re.IGNORECASE)

class LLMAnswer(BaseModel):
    ok: bool = False
    text: str = ""
    cypher: str = ""
    standalone_question: str = ""
    rows: List[Dict[str, Any]] = Field(default_factory=list)
    seconds: float = 0.0
    error: Optional[str] = None
    verdict: str = "consistent"


class OllamaChat:
    def __init__(self, model: Optional[str] = None, base_url: Optional[str] = None):
        import requests

        self.requests = requests
        self.model = model or config.llm.model
        self.base_url = (base_url or config.llm.base_url).rstrip("/")
        try:
            tags = requests.get(f"{self.base_url}/api/tags", timeout=3).json()
        except Exception as exc:
            raise RuntimeError(f"Ollama is not reachable at {self.base_url}") from exc
        installed = {m["name"] for m in tags.get("models", [])}
        if self.model not in installed and f"{self.model}:latest" not in installed:
            raise RuntimeError(f"Ollama model '{self.model}' is not installed (run: ollama pull {self.model})")

    def complete(self, messages: List[Dict[str, str]], schema: Optional[Dict[str, Any]] = None, max_tokens: Optional[int] = None, temperature: Optional[float] = None, seed: Optional[int] = None) -> str:
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "keep_alive": config.llm.keep_alive,
            "options": {
                "temperature": config.llm.temperature if temperature is None else temperature,
                "top_p": config.llm.top_p,
                "top_k": config.llm.top_k,
                "repeat_penalty": config.llm.repeat_penalty,
                "seed": config.llm.seed if seed is None else seed,
                "num_ctx": config.llm.num_ctx,
                "num_predict": max_tokens if max_tokens is not None else config.llm.answer_max_tokens,
            },
        }
        if schema is not None:
            payload["format"] = schema
        if "qwen3" in self.model:
            payload["think"] = False
        response = self.requests.post(f"{self.base_url}/api/chat", json=payload, timeout=config.llm.request_timeout_seconds)
        response.raise_for_status()
        content = response.json().get("message", {}).get("content", "")
        return re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()


RELATION_FOR_VARIABLE = {
    "l": ("a", "(a)-[:LOCATED_AT]->(l:Location)"),
    "p": ("a", "(p:Artist)-[:PAINTED]->(a)"),
    "s": ("a", "(a)-[:DEPICTS]->(s:Subject)"),
}
PRONOUN_ARTWORK = re.compile(r"\b(it|its|this (?:painting|work|piece|artwork)|that (?:painting|work|piece|artwork))\b", re.IGNORECASE)
PRONOUN_ARTIST = re.compile(r"\b(he|him|his|the painter|the artist)\b", re.IGNORECASE)
PRONOUN_PLACE = re.compile(r"(?<!\bis )(?<!\bare )(?<!\bwas )(?<!\bwere )\b(there|this (?:museum|church|venue)|that (?:museum|church|venue))\b", re.IGNORECASE)


def defined_variables(cypher: str) -> set:
    text = STRING_LITERAL.sub("''", cypher)
    names = set(re.findall(r"\((\w+)\s*(?::|\)|\{)", text))
    names |= set(re.findall(r"\[(\w+)\s*(?::|\])", text))
    names |= set(re.findall(r"\bAS\s+(\w+)", text, re.IGNORECASE))
    return names


def repair_cypher(cypher: str) -> Tuple[str, List[str]]:
    text = cypher.strip().rstrip(";").strip()
    applied: List[str] = []
    defined = defined_variables(text)
    used_after_match = set(re.findall(r"\b(\w+)\.\w+", STRING_LITERAL.sub("''", text)))
    return_match = re.search(r"\bRETURN\b", text, re.IGNORECASE)
    if not return_match:
        return text, applied
    for var in sorted(used_after_match - defined):
        relation = RELATION_FOR_VARIABLE.get(var)
        if relation and relation[0] in defined:
            clause = f"OPTIONAL MATCH {relation[1]} "
            text = text[: return_match.start()] + clause + text[return_match.start():]
            return_match = re.search(r"\bRETURN\b", text, re.IGNORECASE)
            applied.append(f"added {clause.strip()}")
    return text, applied


def retry_hint(error: str) -> str:
    low = error.lower()
    if "not defined" in low:
        return "A variable was used without being matched. Introduce every variable in a MATCH or OPTIONAL MATCH before using it, for example OPTIONAL MATCH (a)-[:LOCATED_AT]->(l:Location) for the venue l."
    if "patternexpression" in low or "pattern expression" in low or "multiple statements" in low or "more than one return" in low:
        return "Write one query: MATCH ... OPTIONAL MATCH ... WHERE ... RETURN ... LIMIT n, with a single RETURN at the very end. Never put relationship patterns inside RETURN or WHERE."
    if "no rows" in low:
        return "The query returned no rows, so a filter was too strict, probably a claim from the question used as a condition. Query again with ONLY the distinctive word of the work's title (or of the artist or venue the question is about): no artist, venue, city, in_naples or year filter. Return a.title, p.name, l.name, a.in_naples, so that the true facts can be compared with what the visitor said."
    if "invalid input" in low and "where" in low:
        return "WHERE is only valid right after MATCH, OPTIONAL MATCH or WITH, never after RETURN or after an AS alias."
    return "Use only the labels, properties and relationships described above and keep the query simple."


def extract_cypher(raw: str) -> str:
    text = raw.strip()
    if text.startswith("{"):
        try:
            return str(json.loads(text).get("cypher", ""))
        except ValueError:
            pass
    fence = re.search(r"```(?:cypher)?\s*(.*?)```", text, re.DOTALL | re.IGNORECASE)
    return (fence.group(1) if fence else text).strip()


def pronoun_resolved(question: str, state: Dict[str, Optional[str]]) -> str:
    resolved = question
    if state.get("active_artwork"):
        resolved = PRONOUN_ARTWORK.sub(f"'{state['active_artwork']}'", resolved)
    if state.get("active_artist"):
        artist = state["active_artist"]
        resolved = PRONOUN_ARTIST.sub(lambda m: f"{artist}'s" if m.group(1).lower() == "his" else artist, resolved)
    if state.get("active_location"):
        resolved = PRONOUN_PLACE.sub(state["active_location"], resolved)
    return resolved


def validate_cypher(cypher: str, max_rows: int) -> Tuple[bool, str]:
    text = cypher.strip().rstrip(";").strip()
    if not text:
        return False, "empty query"
    without_strings = STRING_LITERAL.sub("''", text)
    if ";" in without_strings:
        return False, "multiple statements are not allowed"
    if not ALLOWED_START.match(without_strings):
        return False, "query must start with MATCH, OPTIONAL MATCH, WITH, UNWIND or RETURN"
    forbidden = FORBIDDEN_KEYWORDS.search(without_strings)
    if forbidden:
        return False, f"forbidden keyword: {forbidden.group(1).upper()}"
    if not re.search(r"\bRETURN\b", without_strings, re.IGNORECASE):
        return False, "query has no RETURN"
    if LIMIT_CLAUSE.search(text):
        text = LIMIT_CLAUSE.sub(f"LIMIT {max_rows}", text)
    else:
        text = f"{text} LIMIT {max_rows}"
    return True, text


def verify_answer(answer: str, rows: List[Dict[str, Any]], question: str, name_groups: Optional[List[set]] = None, extra_allowed: Optional[set] = None) -> Tuple[bool, str]:
    if not answer.strip():
        return False, "empty answer"
    if HEDGES.search(answer):
        return False, "answer hedges or guesses"
    allowed = (json.dumps(rows, ensure_ascii=False) + " " + question).lower()
    for number in re.findall(r"\d+(?:[.,]\d+)?", answer):
        if number.replace(",", "") not in allowed.replace(",", ""):
            return False, f"number {number} is not in the retrieved rows"
    sentences = re.split(r"(?<=[.!?])\s+", answer)
    for sentence in sentences:
        words = [w.strip("'’") for w in re.findall(r"[A-Za-zÀ-ÿ'’][A-Za-zÀ-ÿ'’]*", sentence)]
        words = [w for w in words if w]
        for position, word in enumerate(words):
            if position == 0 or not word[0].isupper() or len(word) < 4:
                continue
            lowered = re.sub(r"['’]s$", "", word.lower())
            if lowered in MONTHS:
                if f"-{MONTHS[lowered]:02d}-" not in allowed:
                    return False, f"month '{word}' does not match a date in the retrieved rows"
                continue
            if lowered in allowed or lowered in DOMAIN_WORDS or lowered in (extra_allowed or set()):
                continue
            if any(lowered in group and any(other in allowed for other in group if other != lowered) for group in (name_groups or [])):
                continue
            return False, f"name '{word}' is not in the retrieved rows"
    return True, ""


class GraphRAGAnswerer:
    def __init__(self, graph: Any, entity_index: Any, chat: Optional[Any] = None):
        self.graph = graph
        self.index = entity_index
        self.chat = chat or OllamaChat()
        self._prefix = shared_prefix(graph, entity_index)
        prompt_tokens = sum(len(m["content"]) for m in self._prefix) // 3
        if prompt_tokens > 0.8 * config.llm.num_ctx:
            logger.warning("LLM prompt is about %d tokens, close to num_ctx=%d; raise config.llm.num_ctx", prompt_tokens, config.llm.num_ctx)
        self._name_groups = self._build_name_groups()
        self._scope_words = {t.lower().strip("'") for a in entity_index.artists for t in re.findall(r"[A-Za-zÀ-ÿ']+", a['name']) if len(t) >= 4}

    def _state_text(self, state: Dict[str, Optional[str]]) -> str:
        parts = [f"{k.replace('active_', 'active ')} = {v}" for k, v in state.items() if v]
        return "; ".join(parts) if parts else "empty"

    def _plan(self, question: str, state: Dict[str, Optional[str]], failed: Optional[Tuple[str, str, str]], attempt: int = 0) -> Dict[str, str]:
        messages = list(self._prefix)
        messages.append({"role": "user", "content": plan_request(self._state_text(state), question)})
        if failed:
            messages.append({"role": "assistant", "content": failed[0]})
            messages.append({
                "role": "user",
                "content": f"That query was rejected: {failed[2]}\nHint: {retry_hint(failed[2])}\nReturn only the corrected Cypher query for the same visitor question.",
            })
        retrying = attempt > 0
        raw = self.chat.complete(
            messages, None, config.llm.plan_max_tokens,
            temperature=config.llm.retry_temperature if retrying else None,
            seed=config.llm.seed + attempt if retrying else None,
        )
        return {"cypher": extract_cypher(raw), "raw": raw}

    @staticmethod
    def parse_answer(raw: str) -> Tuple[str, str]:
        try:
            data = json.loads(raw)
            verdict = str(data.get("verdict", "consistent"))
            answer = str(data.get("answer", "")).strip()
        except (ValueError, AttributeError):
            return "consistent", raw.strip()
        return (verdict if verdict in VERDICTS else "consistent"), answer

    def _verbalize(self, question: str, rows: List[Dict[str, Any]], rejected: Optional[Tuple[str, str]] = None) -> Tuple[str, str]:
        messages = list(self._prefix)
        messages.append({"role": "user", "content": answer_request(question, rows)})
        if rejected:
            messages.append({"role": "assistant", "content": json.dumps({"verdict": rejected[2], "answer": rejected[0]}, ensure_ascii=False)})
            messages.append({"role": "user", "content": f"That answer was rejected: {rejected[1]}.\nReturn the JSON again, using only facts that appear in the rows; do not name anything that is not in the rows or in the question."})
            raw = self.chat.complete(messages, ANSWER_SCHEMA, config.llm.answer_max_tokens, temperature=config.llm.retry_temperature, seed=config.llm.seed + 1)
        else:
            raw = self.chat.complete(messages, ANSWER_SCHEMA, config.llm.answer_max_tokens)
        return self.parse_answer(raw)

    def _build_name_groups(self) -> List[set]:
        names: List[str] = [a["name"] for a in self.index.artists]
        names += [a.get("birth_name") or "" for a in self.index.artists]
        names += [l["name"] for l in self.index.locations] + [l.get("italian_name") or "" for l in self.index.locations]
        names += [a["title"] for a in self.index.artworks] + [a.get("italian_title") or "" for a in self.index.artworks]
        groups = []
        for name in names:
            tokens = {t.lower() for t in re.findall(r"[A-Za-zÀ-ÿ']+", re.sub(r"\([^)]*\)", " ", name)) if len(t) >= 4}
            if tokens:
                groups.append(tokens)
        return groups

    def warm_up(self) -> None:
        try:
            self.chat.complete(list(self._prefix) + [{"role": "user", "content": plan_request("empty", "warm up")}], None, 8)
        except Exception as exc:
            logger.info("LLM warm-up skipped: %s", exc)

    def answer(self, question: str, state: Dict[str, Optional[str]]) -> LLMAnswer:
        started = time.time()
        result = LLMAnswer()
        failed: Optional[Tuple[str, str, str]] = None
        rows: List[Dict[str, Any]] = []
        empty_retry_used = False
        llm_question = pronoun_resolved(question, state)
        try:
            for attempt in range(config.llm.max_cypher_retries + 1):
                plan = self._plan(llm_question, state, failed, attempt)
                result.standalone_question = llm_question
                repaired, _ = repair_cypher(plan["cypher"])
                valid, cleaned = validate_cypher(repaired, config.llm.max_rows)
                result.cypher = cleaned if valid else plan["cypher"]
                if not valid:
                    failed = (plan["raw"], plan["cypher"], cleaned)
                    result.error = f"invalid query: {cleaned}"
                    continue
                try:
                    rows = self.graph.neo4j_store.run_read_only(cleaned, config.llm.query_timeout_seconds)
                except Exception as exc:
                    failed = (plan["raw"], cleaned, f"Neo4j error: {str(exc)[:300]}")
                    result.error = f"Cypher error: {str(exc)[:200]}"
                    continue
                if not rows and not empty_retry_used and attempt < config.llm.max_cypher_retries:
                    empty_retry_used = True
                    failed = (plan["raw"], cleaned, "the query returned no rows")
                    continue
                result.error = None
                break
            if result.error:
                return self._finish(result, started)

            result.rows = rows
            verdict, text = self._verbalize(result.standalone_question, rows)
            context = f"{question} {result.standalone_question}"
            ok, reason = verify_answer(text, rows, context, self._name_groups, self._scope_words)
            if not ok:
                verdict, text = self._verbalize(result.standalone_question, rows, rejected=(text, reason, verdict))
                ok, reason = verify_answer(text, rows, context, self._name_groups, self._scope_words)
            if ok and verdict == "consistent" and text.lower().startswith("to clarify"):
                ok, reason = False, "the verdict is consistent but the answer corrects the visitor"
                verdict, text = self._verbalize(result.standalone_question, rows, rejected=(text, reason, verdict))
                ok, reason = verify_answer(text, rows, context, self._name_groups, self._scope_words)
                if ok and verdict == "consistent" and text.lower().startswith("to clarify"):
                    ok, reason = False, "the verdict is still consistent although the answer corrects the visitor"
            if not ok:
                result.error = f"answer rejected by verifier: {reason}"
                result.text = text
                return self._finish(result, started)
            result.verdict = verdict
            result.ok = True
            result.text = text
        except Exception as exc:
            logger.warning("LLM mode failed: %s", exc)
            result.error = f"{type(exc).__name__}: {str(exc)[:200]}"
        return self._finish(result, started)

    @staticmethod
    def _finish(result: LLMAnswer, started: float) -> LLMAnswer:
        result.seconds = round(time.time() - started, 2)
        return result

    def entities_from_rows(self, rows: List[Dict[str, Any]]) -> Dict[str, Any]:
        text = " ".join(str(v) for row in rows for v in row.values() if isinstance(v, str)).lower()
        found: Dict[str, Any] = {"artwork": None, "artist": None, "location": None}
        if not text:
            return found
        for art in self.index.artworks:
            if any(re.search(r"\b" + re.escape(t) + r"\b", text) for t in self.index.work_titles(art)):
                found["artwork"] = art
                break
        for loc in self.index.locations:
            if loc["name"].lower() in text:
                found["location"] = loc
                break
        for name in self.index.artist_aliases:
            if name.lower() in text:
                found["artist"] = name
                break
        return found
