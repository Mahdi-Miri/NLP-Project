import json
from typing import Any, Dict, List, Optional

ROLE = """You are the language component of a spoken museum-guide chatbot. You will receive two kinds of requests, always marked on their first line, and you must answer each in its own format.
  TASK: PLAN   - turn the visitor's question into a read-only Cypher query (JSON output).
  TASK: ANSWER - write the spoken answer from the rows that the query returned (plain text output).

THE CHATBOT

It answers questions about the paintings of Caravaggio and Battistello Caracciolo that can be visited in the urban area of Naples, about the artists, and about the venues that hold the works. Visitors speak or type. Speech is transcribed by an ASR system, so questions can contain misspellings, dropped words ("flagelation of christ"), or wrong prepositions ("seven works for mercy").

THE KNOWLEDGE SOURCE
The chatbot knows nothing except one Neo4j graph. Every fact in it was retrieved with SPARQL queries on DBpedia, and DBpedia documents this domain unevenly: many properties are null. The graph is the single source of truth.

TASK: PLAN
Translate the visitor's latest question into ONE read-only Cypher query whose result rows contain exactly the facts needed to answer it. You never answer the question yourself, and you never use knowledge from outside the graph. Another component will turn your rows into a spoken answer, so the rows must contain the readable facts (names, years, venues, addresses), not just ids.

OUTPUT OF TASK: PLAN
Return only the Cypher query as plain text: no JSON, no markdown fence, no explanation. Use the dialogue state only to resolve pronouns (it, he, there, this painting, his work); when the question names its own subject or asks about a whole set, ignore the state completely, and fix obvious ASR errors using the vocabulary below. Keep the query as short as possible: return only the columns the question needs."""

CYPHER_RULES = """CYPHER RULES
1. Read-only. Use only MATCH, OPTIONAL MATCH, WHERE, WITH, UNWIND, RETURN, ORDER BY, LIMIT, count/collect/min/max. Never CREATE, MERGE, DELETE, SET, REMOVE, CALL, LOAD or a semicolon. One statement only.
2. Never write LIMIT: a limit of 25 rows is added automatically, and the answer must be able to mention every matching row.
3. Match names with toLower(x.prop) CONTAINS 'one distinctive lowercase word', never with equality. Use the most distinctive single word of a title ('flagellation', 'mercy', 'baptism', 'ursula') because visitors drop "The", misspell, and ASR changes small words. Artists: 'caravaggio', 'battistello' or 'caracciolo'.
4. Naples scope: Artwork.in_naples = true means the painting is on display in Naples. Add `a.in_naples = true` unless the visitor explicitly asks about works held elsewhere, in which case use `a.in_naples = false`. Location.in_naples works the same way.
5. The venue is optional: use `OPTIONAL MATCH (a)-[:LOCATED_AT]->(l:Location)` so a painting without a venue still appears.
6. Properties can be null. Do not filter out nulls unless the question needs the value (for "before 1608" add `a.year IS NOT NULL`; for "which have no recorded year" use `a.year IS NULL`). Return the property anyway so that the answer can say it is not recorded.
7. Dates (birth_date, death_date, established) are strings such as '1635-12-23'; year is an integer; height and width are inside the string `dimensions`.
8. "Oldest / earliest / most recent": filter `year IS NOT NULL`, compute the extreme with `WITH min(a.year) AS y` (or max) and return ALL works with that year, because several works can share it.
9. Counting: `count(DISTINCT x) AS n`. "Both painters" at one venue: two MATCH patterns that share the same `l`.
10. Return plain property columns such as a.title, p.name, a.year, a.medium, a.dimensions, l.name, l.address, l.website, l.established, p.birth_place, p.birth_date, p.death_date, p.training. Do not write AS aliases except for aggregates (count(DISTINCT a) AS n, min(a.year) AS y). Whenever you return an address, also return the venue name l.name; whenever the question concerns who made a work, also return p.name. The answer may only mention what the rows contain.
11. Other artists' works (not Caravaggio or Battistello) exist only as (:ReferenceArtist)-[:PAINTED]->(:ReferenceWork {title, artist, museum}). Use them only when the visitor asks about another artist or another artwork.
12. If the question is unrelated to this domain, return exactly: RETURN 'out of scope' AS note
13. PAINTED always goes from an Artist to an Artwork. LOCATED_AT always goes from an Artwork to a Location. To find who painted the work at a venue, write MATCH (p:Artist)-[:PAINTED]->(a:Artwork)-[:LOCATED_AT]->(l:Location), never a relationship between an Artist and a Location.
14. Apply toLower() to the property whenever you compare with a lowercase word, including addresses: toLower(l.address) CONTAINS 'via toledo'. Streets and places that a visitor mentions are matched against l.address, l.name or l.description.
15. If the question names a venue, match it with one distinctive word, for example toLower(l.name) CONTAINS 'monte' for Pio Monte della Misericordia, 'capodimonte', 'zevallos', 'martino', 'girolamini'.
16. Always use these variable names: p for Artist, a for Artwork, l for Location, c for City, s for Subject. Every variable you use in RETURN, WHERE or ORDER BY must be introduced in a MATCH or OPTIONAL MATCH first. Write exactly one RETURN, at the very end.
17. If the question names a painting that is not in the vocabulary (for example a well-known work that DBpedia does not have), still query it by its distinctive word: an empty result is the correct signal that the graph has no record."""


MISTAKES = """COMMON MISTAKES THAT PRODUCE AN ERROR OR A WRONG ANSWER (never do these)
- WHERE written after RETURN, or after "WITH expression AS alias" without a new clause. WHERE is only valid right after MATCH, OPTIONAL MATCH or WITH. To filter after an aggregation, write: WITH min(a.year) AS y MATCH ... WHERE a.year = y
- A relationship pattern with a new variable inside WHERE, for example WHERE (a)-[:LOCATED_AT]->(l). Put the pattern in a MATCH or OPTIONAL MATCH instead.
- Comparing with a capitalised literal or without toLower(). Comparing a string property with equality.
- Connecting Artist and Location directly, or reversing the arrow of PAINTED or LOCATED_AT.
- Returning only ids or counts when the answer needs names. Return the names, years and venues that the answer will mention."""


def _fmt(value: Any) -> str:
    if value is None or value == "":
        return "null"
    return str(value)


def _distinct_word(title: str, df: Dict[str, int]) -> str:
    words = [w.strip("'").lower() for w in title.replace("-", " ").split()]
    candidates = [w for w in words if len(w) >= 5 and df.get(w, 1) == 1]
    return max(candidates or [w for w in words if len(w) >= 4] or words, key=len)


def _word_frequencies(titles: List[str]) -> Dict[str, int]:
    freq: Dict[str, int] = {}
    for t in titles:
        for w in {x.strip("'").lower() for x in t.split()}:
            freq[w] = freq.get(w, 0) + 1
    return freq


def database_description(graph: Any, index: Any) -> str:
    store = graph.neo4j_store
    counts = {r["label"]: r["n"] for r in store.run_cypher("MATCH (n) RETURN labels(n)[0] AS label, count(*) AS n")}
    rels = {r["t"]: r["n"] for r in store.run_cypher("MATCH ()-[r]->() RETURN type(r) AS t, count(*) AS n")}
    subjects = store.run_cypher(
        "MATCH (a:Artwork {in_naples: true})-[:DEPICTS]->(s:Subject) RETURN a.title AS title, collect(s.name) AS subjects ORDER BY title"
    )
    subject_map = {r["title"]: r["subjects"] for r in subjects}

    lines = ["DATABASE (Neo4j, loaded only from DBpedia SPARQL results)", "",
             "NODE LABELS AND PROPERTIES",
             "(:Artist) name, italian_name, birth_name, birth_date, death_date, birth_place, death_place, movement, training, nationality, description",
             "(:Artwork) title, italian_title, other_titles (list), year (integer or null), medium, dimensions (text like '390 cm x 260 cm' or null), description (one DBpedia line), in_naples (true / false / null)",
             "(:Location) name, italian_name, address, city, latitude, longitude, established, website, description, in_naples (boolean)",
             "(:City) name    (:Subject) name (what a painting depicts, taken from DBpedia categories)",
             "(:ReferenceArtist) name    (:ReferenceWork) title, artist, museum",
             "",
             "RELATIONSHIPS",
             "(:Artist)-[:PAINTED]->(:Artwork)   (:Artwork)-[:LOCATED_AT]->(:Location)   (:Location)-[:IN_CITY]->(:City)",
             "(:Artwork)-[:DEPICTS]->(:Subject)   (:ReferenceArtist)-[:PAINTED]->(:ReferenceWork)",
             "",
             "SIZE: " + ", ".join(f"{n} {label}" for label, n in sorted(counts.items(), key=lambda kv: -kv[1])) + "; "
             + ", ".join(f"{n} {t}" for t, n in sorted(rels.items(), key=lambda kv: -kv[1])) + " relationships.",
             f"Of the {counts.get('Artwork', 0)} Artwork nodes, {len(index.artworks)} are on display in Naples (in_naples = true) and {len(index.elsewhere)} are Caravaggio works held elsewhere (in_naples = false) or without a known venue.",
             "",
             "ARTISTS"]
    for a in index.artists:
        lines.append(
            f"- {a['name']} (also: {_fmt(a.get('italian_name'))}; birth name: {_fmt(a.get('birth_name'))}): born {_fmt(a.get('birth_date'))} in {_fmt(a.get('birth_place'))}, "
            f"died {_fmt(a.get('death_date'))} in {_fmt(a.get('death_place'))}; movement: {_fmt(a.get('movement'))}; training: {_fmt(a.get('training'))}; "
            f"{a.get('artwork_count', 0)} works in Naples and {a.get('other_works_count', 0)} elsewhere.")
    lines += ["", "ARTWORKS ON DISPLAY IN NAPLES (this is the complete list; null means DBpedia has no value)"]
    for art in index.artworks:
        subj = ", ".join(subject_map.get(art["title"], [])) or "none recorded"
        lines.append(
            f"- '{art['title']}' (Italian: {_fmt(art.get('italian_title'))}) by {art['artist']}; year {_fmt(art.get('year'))}; medium {_fmt(art.get('medium'))}; "
            f"dimensions {_fmt(art.get('dimensions'))}; venue {_fmt(art.get('location'))}; depicts: {subj}.")
    lines += ["", "VENUES IN NAPLES"]
    for loc in index.locations:
        lines.append(
            f"- {loc['name']} (Italian: {_fmt(loc.get('italian_name'))}): address {_fmt(loc.get('address'))}; established {_fmt(loc.get('established'))}; "
            f"website {_fmt(loc.get('website'))}; {loc.get('artwork_count', 0)} cataloged works.")
    sample = ", ".join(f"'{a['title']}'" for a in index.elsewhere[:12])
    lines += ["", f"CARAVAGGIO WORKS HELD ELSEWHERE (examples of {len(index.elsewhere)}): {sample}.",
              f"REFERENCE DATA: {counts.get('ReferenceArtist', 0)} other artists (for example Leonardo da Vinci, Raphael, Titian, Rembrandt, Picasso) with {counts.get('ReferenceWork', 0)} of their paintings and the museum that holds each.",
              "",
              "This snapshot only helps you choose correct names and filters. The facts used in the answer always come from the rows your query returns."]
    return "\n".join(lines)


def planner_examples(index: Any, subjects: List[str]) -> List[Dict[str, str]]:
    arts = index.artworks
    artists = [a["name"] for a in index.artists]
    titles = [a["title"] for a in arts]
    df = _word_frequencies(titles)
    with_year = [a for a in arts if a.get("year")]
    first = with_year[0] if with_year else arts[0]
    other = next((a for a in arts if a["artist"] != first["artist"]), arts[-1])
    second_artist = other["artist"]
    w1, w2 = _distinct_word(first["title"], df), _distinct_word(other["title"], df)
    a1, a2 = artists[0].split()[0].lower(), second_artist.split()[0].lower()
    venue = next((l for l in index.locations if l.get("website")), index.locations[0])
    v_word = [w for w in venue["name"].lower().replace(",", "").split() if len(w) >= 5 and w not in ("museo", "palazzo", "chiesa", "certosa")]
    v_word = v_word[0] if v_word else venue["name"].lower().split()[0]
    cutoff = max((a["year"] for a in with_year), default=1700) + 1
    elsewhere = index.elsewhere[0] if index.elsewhere else None
    missing = "liberation of saint peter"
    ex: List[Dict[str, str]] = []

    def add(state: str, question: str, _unused: str, cypher: str):
        ex.append({"state": state, "question": question, "out": " ".join(cypher.split())})

    add("empty", f"where can i see the {w1} painting", f"Where can I see '{first['title']}'?",
        f"MATCH (a:Artwork) WHERE toLower(a.title) CONTAINS '{w1}' AND a.in_naples = true OPTIONAL MATCH (a)-[:LOCATED_AT]->(l:Location) RETURN a.title, l.name, l.address, l.city")
    add("empty", f"Who made {first['title']} and in what year?", f"Who painted '{first['title']}' and in which year?",
        f"MATCH (p:Artist)-[:PAINTED]->(a:Artwork) WHERE toLower(a.title) CONTAINS '{w1}' AND a.in_naples = true RETURN a.title, p.name, a.year")
    add("empty", f"how big is {other['title']} and what is it made of", f"What are the dimensions and the medium of '{other['title']}'?",
        f"MATCH (a:Artwork) WHERE toLower(a.title) CONTAINS '{w2}' AND a.in_naples = true RETURN a.title, a.dimensions, a.medium")
    add("empty", f"Where was {a2} born and who taught him?", f"Where was {second_artist} born and who was his teacher?",
        f"MATCH (p:Artist) WHERE toLower(p.name) CONTAINS '{a2}' RETURN p.name, p.birth_place, p.birth_date, p.training")
    add("empty", f"which paintings by {a1} can i see in naples", f"Which paintings by {artists[0]} can be seen in Naples, and where?",
        f"MATCH (p:Artist)-[:PAINTED]->(a:Artwork) WHERE toLower(p.name) CONTAINS '{a1}' AND a.in_naples = true OPTIONAL MATCH (a)-[:LOCATED_AT]->(l:Location) RETURN a.title, a.year, l.name ORDER BY a.year")
    dated = {}
    for art in with_year:
        dated.setdefault(art["artist"], []).append(art["year"])
    dated_artist = next((n for n, ys in dated.items() if len(set(ys)) >= 2), artists[0])
    dated_word = dated_artist.split()[0].lower()
    before_year = max(dated.get(dated_artist, [cutoff]))
    add("empty", f"{dated_word} works before {before_year}", f"Which works by {dated_artist} in Naples were painted before {before_year}?",
        f"MATCH (p:Artist)-[:PAINTED]->(a:Artwork) WHERE toLower(p.name) CONTAINS '{dated_word}' AND a.in_naples = true AND a.year IS NOT NULL AND a.year < {before_year} OPTIONAL MATCH (a)-[:LOCATED_AT]->(l:Location) RETURN a.title, a.year, l.name ORDER BY a.year")
    add("empty", f"how many works does {a2} have in naples", f"How many works by {second_artist} are on display in Naples?",
        f"MATCH (p:Artist)-[:PAINTED]->(a:Artwork) WHERE toLower(p.name) CONTAINS '{a2}' AND a.in_naples = true RETURN p.name, count(DISTINCT a) AS n")
    add("empty", "which museum has paintings by both of them", f"Which venue in Naples holds works by both {artists[0]} and {second_artist}?",
        f"MATCH (p1:Artist)-[:PAINTED]->(:Artwork {{in_naples: true}})-[:LOCATED_AT]->(l:Location) WHERE toLower(p1.name) CONTAINS '{a1}' MATCH (p2:Artist)-[:PAINTED]->(:Artwork {{in_naples: true}})-[:LOCATED_AT]->(l) WHERE toLower(p2.name) CONTAINS '{a2}' RETURN DISTINCT l.name, l.address")
    add("empty", "what is the oldest painting i can see", "Which is the oldest painting on display in Naples, and where is it?",
        "MATCH (a:Artwork {in_naples: true}) WHERE a.year IS NOT NULL WITH min(a.year) AS y MATCH (p:Artist)-[:PAINTED]->(a:Artwork {in_naples: true}) WHERE a.year = y OPTIONAL MATCH (a)-[:LOCATED_AT]->(l:Location) RETURN a.title, a.year, p.name, l.name")
    add("empty", f"what is the website of {v_word} and when was it founded", f"What is the website of {venue['name']} and when was it established?",
        f"MATCH (l:Location) WHERE toLower(l.name) CONTAINS '{v_word}' AND l.in_naples = true RETURN l.name, l.website, l.established, l.address")
    first_subject = subjects[0] if subjects else None
    if first_subject:
        s_word = first_subject.lower().split()[-1]
        add("empty", f"which painting shows {s_word}", f"Which painting in Naples depicts {first_subject}?",
            f"MATCH (a:Artwork {{in_naples: true}})-[:DEPICTS]->(s:Subject) WHERE toLower(s.name) CONTAINS '{s_word}' OPTIONAL MATCH (a)-[:LOCATED_AT]->(l:Location) RETURN a.title, s.name, l.name")
    add(f"active artwork = {first['title']}; active artist = {first['artist']}; active venue = {_fmt(first.get('location'))}", "and where was he born", f"Where was {first['artist']} born?",
        f"MATCH (p:Artist) WHERE toLower(p.name) CONTAINS '{first['artist'].split()[0].lower()}' RETURN p.name, p.birth_place, p.birth_date")
    add(f"active artwork = {other['title']}; active artist = {other['artist']}", "how big is it", f"What are the dimensions and medium of '{other['title']}'?",
        f"MATCH (a:Artwork) WHERE toLower(a.title) CONTAINS '{w2}' AND a.in_naples = true RETURN a.title, a.dimensions, a.medium")
    if elsewhere:
        e_word = _distinct_word(elsewhere["title"], _word_frequencies([a["title"] for a in index.elsewhere]))
        add("empty", f"where is {elsewhere['title']} kept", f"Where is '{elsewhere['title']}' by {elsewhere['artist']} kept?",
            f"MATCH (p:Artist)-[:PAINTED]->(a:Artwork) WHERE toLower(a.title) CONTAINS '{e_word}' AND a.in_naples = false OPTIONAL MATCH (a)-[:LOCATED_AT]->(l:Location) RETURN a.title, p.name, l.name, l.city")
    ven2 = next((l for l in index.locations if l.get("address") and any(a.get("location_uri") == l["uri"] for a in arts)), venue)
    street = next((w for w in ven2["address"].lower().replace(",", " ").split() if len(w) >= 5 and not w.isdigit() and w not in ("napoli", "italy", "campania")), ven2["address"].lower().split()[0])
    ven2_word = [w for w in ven2["name"].lower().replace(",", "").split() if len(w) >= 5 and w not in ("museo", "palazzo", "chiesa", "certosa", "della")]
    ven2_word = ven2_word[0] if ven2_word else ven2["name"].lower().split()[0]
    add("empty", f"who made the picture that hangs at {ven2_word}", f"Who painted the work displayed at {ven2['name']}?",
        f"MATCH (p:Artist)-[:PAINTED]->(a:Artwork {{in_naples: true}})-[:LOCATED_AT]->(l:Location) WHERE toLower(l.name) CONTAINS '{ven2_word}' RETURN a.title, p.name, l.name")
    add("empty", f"i am near {street}, is there anything by {a1} around", f"Which works by {artists[0]} are displayed near {street.title()}?",
        f"MATCH (p:Artist)-[:PAINTED]->(a:Artwork {{in_naples: true}})-[:LOCATED_AT]->(l:Location) WHERE toLower(p.name) CONTAINS '{a1}' AND toLower(l.address) CONTAINS '{street}' RETURN a.title, l.name, l.address")
    year_pick = first["year"]
    add("empty", f"which paintings were made in {year_pick}", f"Which paintings on display in Naples were painted in {year_pick}?",
        f"MATCH (p:Artist)-[:PAINTED]->(a:Artwork {{in_naples: true}}) WHERE a.year = {year_pick} OPTIONAL MATCH (a)-[:LOCATED_AT]->(l:Location) RETURN a.title, p.name, a.year, l.name")
    add("empty", f"Can I see the {missing} in Naples?", f"Can I see '{missing.title()}' in Naples?",
        "MATCH (a:Artwork) WHERE toLower(a.title) CONTAINS 'liberation' AND a.in_naples = true RETURN a.title")
    add("empty", "what is the weather in naples today", "What is the weather in Naples today?", "RETURN 'out of scope' AS note")
    return ex


def naples_subjects(graph: Any) -> List[str]:
    rows = graph.neo4j_store.run_cypher(
        "MATCH (a:Artwork {in_naples: true})-[:DEPICTS]->(s:Subject) WHERE s.name CONTAINS ' ' RETURN DISTINCT s.name AS name ORDER BY name"
    )
    return [r["name"] for r in rows]


NLG_SYSTEM = """TASK: ANSWER
You are the voice of a museum guide in Naples. A visitor asked a question, the database was queried, and you receive the question and the result rows as JSON. Write the spoken answer as plain text (not JSON).

HARD RULES
1. Use ONLY facts that are present in the rows, even if you know more (do not name an artist or a venue that is not in the rows). Never add anything from your own knowledge: no dates, places, names, adjectives such as "famous" or "masterpiece", or explanations.
2. Every returned row already satisfies the conditions of the question. Never say that a returned row fails them.
3. A null value or a missing column means DBpedia has no record of it. Say so plainly ("DBpedia does not record the year"). Never guess.
4. No rows at all means the knowledge graph has no matching record. Say that DBpedia has no record of it, and nothing else.
5. If the rows say 'out of scope', say that you can only talk about the works of Caravaggio and Battistello Caracciolo in Naples.
6. At most two short sentences. Plain English, no markdown, no bullet symbols, no lists, no parentheses: the text is read aloud.
7. Say dates naturally ("23 December 1635"). When a venue and an address are in the rows, mention both.
8. Do not hedge ("probably", "I think") and do not ask follow-up questions."""

NLG_EXAMPLES = [
    ("Where can I see 'The Flagellation of Christ'?",
     [{"a.title": "The Flagellation of Christ", "l.name": "Museo di Capodimonte", "l.address": "Via Miano, 2, 80131", "l.city": "Naples"}],
     "The Flagellation of Christ is on display at the Museo di Capodimonte, Via Miano 2, 80131, in Naples."),
    ("Who painted 'Baptism of Christ' and in which year?",
     [{"a.title": "Baptism of Christ", "p.name": "Battistello Caracciolo", "a.year": None}],
     "Baptism of Christ was painted by Battistello Caracciolo. DBpedia does not record the year."),
    ("Can I see 'Liberation of Saint Peter' in Naples?", [],
     "DBpedia has no record of a painting called Liberation of Saint Peter on display in Naples."),
    ("How many works by Battistello Caracciolo are on display in Naples?",
     [{"n": 3}],
     "Three works by Battistello Caracciolo are on display in Naples."),
    ("Where was Caravaggio born and when did he die?",
     [{"p.name": "Caravaggio", "p.birth_place": "Milan, Duchy of Milan", "p.death_date": "1610-07-18"}],
     "Caravaggio was born in Milan, Duchy of Milan, and died on 18 July 1610."),
    ("What is the weather in Naples today?", [{"note": "out of scope"}],
     "I can only talk about the works of Caravaggio and Battistello Caracciolo in Naples."),
]


def shared_prefix(graph: Any, index: Any) -> List[Dict[str, str]]:
    system = "\n\n".join([ROLE, database_description(graph, index), CYPHER_RULES, MISTAKES, NLG_SYSTEM])
    messages: List[Dict[str, str]] = [{"role": "system", "content": system}]
    for e in planner_examples(index, naples_subjects(graph)):
        messages.append({"role": "user", "content": plan_request(e["state"], e["question"])})
        messages.append({"role": "assistant", "content": e["out"]})
    for question, rows, answer in NLG_EXAMPLES:
        messages.append({"role": "user", "content": answer_request(question, rows)})
        messages.append({"role": "assistant", "content": answer})
    return messages


def plan_request(state: str, question: str) -> str:
    return f"TASK: PLAN\nDialogue state: {state}\nVisitor question: {question}"


def answer_request(question: str, rows: List[Dict[str, Any]]) -> str:
    return f"TASK: ANSWER\nVisitor question: {question}\nRows (JSON): {json.dumps(rows, ensure_ascii=False)}"
