import difflib
import re
import unicodedata
from typing import Any, Dict, List, Optional, Set

STOPWORDS = {
    "the", "of", "and", "for", "with", "from", "that", "this", "his", "her", "their",
    "saint", "st", "san", "santa", "sant", "della", "delle", "dei", "del", "des",
    "museo", "museum", "palazzo", "chiesa", "church", "national", "nazionale", "gallerie",
    "naples", "napoli", "italy", "painting", "paintings", "work", "works", "piece", "canvas", "other",
    "artist", "artists", "painter", "painters", "visit", "tell", "about", "what", "where", "which",
    "can", "see", "show", "have", "does", "there", "was", "were", "who", "when", "how",
}
PARTICLES = {"da", "di", "de", "del", "della", "van", "von", "der", "den", "la", "le", "el"}


def fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower().replace("’", "'"))
    return "".join(c for c in text if not unicodedata.combining(c))


def normalize_speech(query: str) -> str:
    q = fold(query)
    q = re.sub(r"\b7\b", "seven", q)
    q = re.sub(r"\b1st\b", "first", q)
    q = re.sub(r"\b2nd\b", "second", q)
    q = re.sub(r"\bst\.?\s+", "saint ", q)
    return q


def tokens(text: str) -> List[str]:
    return re.findall(r"[a-z']+", fold(text))


def significant_tokens(text: str) -> List[str]:
    out = []
    for t in tokens(text):
        t = t.strip("'")
        if len(t) >= 4 and t not in STOPWORDS:
            out.append(t)
    return out


def compact(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def tokens_match(a: str, b: str) -> bool:
    if a == b:
        return True
    if len(a) >= 5 and len(b) >= 5:
        if a[:4] == b[:4] and difflib.SequenceMatcher(None, a, b).ratio() >= 0.7:
            return True
        return difflib.SequenceMatcher(None, a, b).ratio() >= 0.84
    return False


def strip_the(text: str) -> str:
    return text[4:] if text.startswith("the ") else text


class EntityIndex:
    def __init__(self, graph: Any):
        self.graph = graph
        self.artworks: List[Dict[str, Any]] = graph.get_all_artworks()
        self.elsewhere: List[Dict[str, Any]] = graph.get_artworks_elsewhere()
        self.reference_works: List[Dict[str, Any]] = graph.get_reference_works()
        self.locations: List[Dict[str, Any]] = graph.get_all_locations()
        self.artists: List[Dict[str, Any]] = graph.get_all_artists()

        self._work_tokens: Dict[str, Set[str]] = {}
        df: Dict[str, int] = {}
        for art in self.artworks:
            toks = set(significant_tokens(art["title"]))
            self._work_tokens[art["uri"]] = toks
            for t in toks:
                df[t] = df.get(t, 0) + 1
        self._df = df

        self.artist_aliases = self._build_artist_aliases()
        self.location_aliases = {loc["uri"]: self._build_location_aliases(loc) for loc in self.locations}
        self.reference_aliases = self._build_reference_aliases()
        self.elsewhere_titles = self._build_elsewhere_titles()

    def work_titles(self, art: Dict[str, Any]) -> List[str]:
        titles = [art["title"]]
        if art.get("italian_title"):
            titles.append(art["italian_title"])
        for t in art.get("other_titles") or []:
            titles.append(t)
        out = []
        for t in titles:
            tl = fold(t).strip()
            for v in (tl, strip_the(tl)):
                if v and v not in out:
                    out.append(v)
        return out

    def title_in_query(self, art: Dict[str, Any], query: str) -> bool:
        q = normalize_speech(query)
        return any(re.search(r"\b" + re.escape(t) + r"\b", q) for t in self.work_titles(art))

    def find_artwork(self, query: str) -> Optional[Dict[str, Any]]:
        q = normalize_speech(query)
        for art in self.artworks:
            if self.title_in_query(art, q):
                return art

        q_words = significant_tokens(q)
        best, best_score, second = None, 0.0, 0.0
        for art in self.artworks:
            toks = self._work_tokens[art["uri"]]
            matched = [t for t in toks if any(tokens_match(t, w) for w in q_words)]
            if not matched:
                continue
            distinctive = [t for t in matched if self._df.get(t, 1) == 1]
            if not distinctive and len(matched) < 2:
                continue
            score = len(matched) / len(toks) + 0.5 * len(distinctive)
            if score > best_score:
                best, second, best_score = art, best_score, score
            elif score > second:
                second = score
        if best is not None and best_score > second:
            return best
        return None

    def _build_artist_aliases(self) -> Dict[str, Set[str]]:
        aliases: Dict[str, Set[str]] = {}
        for a in self.artists:
            names: Set[str] = set()
            for source in (a["name"], a.get("italian_name") or "", a.get("birth_name") or ""):
                for t in significant_tokens(re.sub(r"\([^)]*\)", " ", source)):
                    names.add(t)
            aliases[a["name"]] = names
        return aliases

    def given_names_of_scope_artists(self) -> Set[str]:
        out: Set[str] = set()
        for a in self.artists:
            birth = re.sub(r"\([^)]*\)", " ", a.get("birth_name") or "")
            ts = significant_tokens(birth)
            if ts:
                out.add(ts[0])
        return out

    def find_artist(self, query: str) -> Optional[str]:
        q = normalize_speech(query)
        words = significant_tokens(q)
        hits = []
        for name, names in self.artist_aliases.items():
            if any(any(tokens_match(n, w) for w in words) for n in names if len(n) >= 6 or n in words):
                hits.append(name)
        if len(hits) == 1:
            return hits[0]
        return None

    def surface_form(self, terms: List[str], query: str) -> Optional[str]:
        q = normalize_speech(query)
        words = re.findall(r"[a-z']+", q)
        for term in terms:
            if re.search(r"\b" + re.escape(term) + r"\b", q):
                return term
        for term in terms:
            if len(term) < 6:
                continue
            for w in words:
                if tokens_match(term, w):
                    return w
        return None

    def artist_terms(self, artist_name: str) -> List[str]:
        return sorted(self.artist_aliases.get(artist_name, set()))

    def other_scope_artist(self, artist_name: str) -> Optional[str]:
        for a in self.artists:
            if a["name"] != artist_name:
                return a["name"]
        return None

    def _build_location_aliases(self, loc: Dict[str, Any]) -> Set[str]:
        aliases: Set[str] = set()
        for source in (loc["name"], loc.get("italian_name") or ""):
            low = fold(source)
            if not low:
                continue
            aliases.add(low)
            ts = tokens(low)
            core = [t for t in ts if t not in STOPWORDS and t not in {"di", "d'italia", "e", "real", "bosco"}]
            if len(core) >= 2:
                aliases.add(" ".join(core[:2]))
            for t in core:
                if len(t) >= 6:
                    aliases.add(t)
        return {a for a in aliases if len(a) >= 5}

    def location_in_query(self, loc: Dict[str, Any], query: str) -> bool:
        q = normalize_speech(query)
        qc = compact(q)
        for alias in self.location_aliases.get(loc["uri"], set()):
            if re.search(r"\b" + re.escape(alias) + r"\b", q):
                return True
            ac = compact(alias)
            if len(ac) >= 8 and ac in qc:
                return True
        return False

    def find_location(self, query: str) -> Optional[Dict[str, Any]]:
        for loc in self.locations:
            if self.location_in_query(loc, query):
                return loc
        return None

    def _build_reference_aliases(self) -> Dict[str, Set[str]]:
        scope_tokens: Set[str] = set()
        for names in self.artist_aliases.values():
            scope_tokens |= names
        scope_tokens -= self.given_names_of_scope_artists()
        for art in self.artworks + self.elsewhere:
            scope_tokens |= set(significant_tokens(art["title"]))
        for loc in self.locations:
            scope_tokens |= {a for a in self.location_aliases.get(loc["uri"], set())}
        out: Dict[str, Set[str]] = {}
        for ref in self.graph.get_reference_artists():
            name = ref["name"]
            clean = re.sub(r"\([^)]*\)", " ", name).strip()
            cands: Set[str] = set()
            for form in (clean, re.sub(r"\([^)]*\)", " ", ref.get("italian_name") or "").strip()):
                if not form:
                    continue
                low = fold(form)
                words = tokens(low)
                cands.add(low)
                sig = [w for w in words if len(w) >= 5 and w not in STOPWORDS]
                if len(words) == 1 and sig:
                    cands.add(words[0])
                elif len(words) >= 2 and sig:
                    last = words[-1]
                    if len(last) >= 5 and last not in STOPWORDS:
                        cands.add(last)
                    if (any(w in PARTICLES for w in words[1:-1]) or len(words) == 2) and len(words[0]) >= 6:
                        cands.add(words[0])
            cands = {c for c in cands if c not in scope_tokens and not any(c in t or t in c for t in scope_tokens if len(t) >= 5 and c != fold(clean))}
            if cands:
                out[clean] = cands
        return out

    def _build_elsewhere_titles(self) -> List[Dict[str, Any]]:
        naples_titles = [t for art in self.artworks for t in self.work_titles(art)]
        out = []
        for kind, items in (("scope_artist", self.elsewhere), ("reference", self.reference_works)):
            for item in items:
                if not item.get("location"):
                    continue
                titles = [t for t in self.work_titles(item) if len(t) >= 6]
                if kind == "reference":
                    titles = [t for t in titles if len(significant_tokens(t)) >= 2 or (len(significant_tokens(t)) == 1 and len(significant_tokens(t)[0]) >= 7)]
                if not titles:
                    continue
                if any(re.search(r"\b" + re.escape(t) + r"\b", nt) or re.search(r"\b" + re.escape(nt) + r"\b", t) for t in titles for nt in naples_titles):
                    continue
                out.append({"item": item, "titles": titles, "kind": kind})
        return out
