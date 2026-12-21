# Neapolitan Artistic Heritage Speech Dialogue System
### Caravaggio & Battistello Caracciolo in Naples, Italy

A speech chatbot that answers questions about works by **Caravaggio** and **Battistello Caracciolo** that you can actually go see in Naples. You can talk to it or type, and it talks back.

The knowledge it answers from comes from **SPARQL queries on DBpedia**, loaded into a **Neo4j graph database**. It also tries to catch when a question gets something wrong — wrong artist, wrong museum, wrong city — and corrects it instead of just answering along, and it remembers what you were just talking about across a few turns.

---

## How it fits together

Voice or text comes in, gets matched against the graph, checked for mistakes by a rule-based detector, answered by a local LLM that queries the graph (with the rule-based templates as a safety net), and spoken back. A more detailed, step-by-step diagram is in `docs/pipeline_architecture.png`.

```mermaid
flowchart TD
    subgraph UI ["Interface"]
        UserVoice["Microphone"]
        UserText["Typed question"]
        Dashboard["Streamlit app / terminal CLI"]
    end

    subgraph ASR ["Speech-to-text"]
        AudioProc["Normalize & resample audio (16 kHz)"]
        Whisper["Whisper medium (local)<br/>prompt built from the DBpedia data"]
        Transcript["Text"]
    end

    subgraph Pipeline ["Getting the facts (one-time)"]
        DBpedia["DBpedia SPARQL endpoint"]
        SPARQLClient["SPARQL client<br/>seeds: the two artists only"]
        Cache["Local cache<br/>dbpedia_cache.json"]
    end

    subgraph Graph ["Graph database"]
        Neo4jStore["Neo4j (Cypher, in Docker)"]
        Schema["(:Artist)-[:PAINTED]->(:Artwork)-[:LOCATED_AT]->(:Location)-[:IN_CITY]->(:City)<br/>(:Artwork)-[:DEPICTS]->(:Subject)<br/>(:ReferenceArtist)-[:PAINTED]->(:ReferenceWork)"]
    end

    subgraph Dialogue ["Dialogue logic"]
        Index["Entity index built from the graph<br/>(exact + fuzzy matching)"]
        StateTracker["Dialogue state and pronouns"]
        Inconsistency["Rule-based inconsistency detector (runs first)<br/>wrong artist / venue / city, out-of-scope artist"]
        Generator["Rule-based templates (safety net)"]
        LLM["Main engine: qwen2.5:7b in Ollama<br/>question -> read-only Cypher -> answer from the rows<br/>+ verdict (may flag a new inconsistency)<br/>validator, repair, retries, verifier"]
    end

    subgraph TTS ["Text-to-speech"]
        Synthesizer["Edge-TTS (or pyttsx3 offline)"]
        AudioResponse["Spoken reply"]
    end

    UserVoice --> AudioProc --> Whisper --> Transcript
    UserText --> Transcript

    DBpedia --> SPARQLClient --> Cache --> Neo4jStore
    Neo4jStore --- Schema

    Transcript --> Index --> StateTracker --> Inconsistency
    Neo4jStore -. names and titles .- Index
    Neo4jStore -. checks against .- Inconsistency
    Inconsistency -- "no contradiction" --> LLM
    LLM -. "any failure: fallback" .-> Generator
    Neo4jStore -. facts .- Generator
    Neo4jStore -. read-only query .- LLM

    Generator --> Synthesizer
    LLM --> Synthesizer
    Inconsistency -- "contradiction: corrective reply" --> Synthesizer
    Synthesizer --> AudioResponse
    AudioResponse --> Dashboard
```

---

## What it actually does

### 1. Pulls all of its knowledge from DBpedia
- Every fact in the graph comes from SPARQL queries on the public DBpedia endpoint. There is **no hand-written dataset**: the artworks, venues and even the lists used to catch wrong claims are discovered by queries.
- The two artists are the only seeds (`Caravaggio`, `Battistello_Caracciolo`). From them the client discovers their paintings (`dbo:author`, `dbo:artist`, `dbp:artist` and the `Category:Paintings_by_…` convention), reads each painting's properties (year, medium, `heightMetric`/`widthMetric`, Italian title, image), and finds where it is displayed (`dbo:museum`, or the `Category:Paintings_in_…` convention). A venue counts as "in Naples" if its coordinates fall inside the city's bounding box or it links to `dbr:Naples`.
- Works found outside Naples (69 more by Caravaggio, plus about 3,000 paintings by the 150 best-documented artists in DBpedia) are loaded too, so the system can say "that painting is in Paris, not Naples" and "that artist is out of scope".
- All of it goes into Neo4j, which is the only place the chatbot reads from (no local fallback database). Every node carries `source: 'DBpedia'`.

### 2. Catches wrong claims instead of just going along with them
It checks what you say against the graph and pushes back if something's off:
- **Wrong artist:** e.g. saying Battistello painted *The Seven Works of Mercy* (that's Caravaggio's).
- **Wrong museum:** e.g. saying *The Seven Works of Mercy* is at Capodimonte instead of Pio Monte della Misericordia.
- **Wrong city:** asking about Caravaggio's Roman or Florentine works as if they were in Naples.
- **Out-of-scope artists:** politely says it only covers Caravaggio and Battistello, not Leonardo, Raphael, Picasso, etc. The names come from DBpedia (the 150 artists with the most documented artworks, English and Italian labels).

### 3. Remembers what you were just talking about
If you say "who painted it?" or "where is it?" right after asking about a specific painting, it knows what "it" means — no need to repeat the title every time.

### 4. Speaks and listens
- **Speech-to-text:** OpenAI Whisper (`medium` model), running locally, no API key needed. The technical report covers how I tuned it on my own accented voice, and a comparison against Groq's free hosted Whisper API.
- **Text-to-speech:** Edge-TTS, with an offline `pyttsx3` fallback if that's unavailable.

### 5. LLM answer engine (local, default)
Every turn goes through three stages, in this order:

1. **Rule-based inconsistency detector** (about 1 ms, no false positives on the 150-case suite). If the question contains a false claim, the system corrects it and stops here.
2. **Local LLM, qwen2.5:7b in [Ollama](https://ollama.com)**: it turns the question into a **read-only Cypher query**, Neo4j runs it, and the LLM writes the spoken answer **only from the returned rows**. It also returns a *verdict*; if it sees a false claim the rules did not catch, the turn is reported as an inconsistency and the dialogue state is not updated. No cloud service and no API key are involved.
3. **Rule-based templates** answer only if the LLM is unavailable or fails (unsafe query, empty or invalid result, answer rejected by the verifier). The app shows a warning when Ollama is not running.

- Safety around the LLM: Neo4j runs the query in a read-only transaction with a timeout; a validator rejects any write clause; a linter adds a missing `OPTIONAL MATCH`; a failed query is retried with an error-specific hint; a query that returns no rows is retried once; a verifier checks that every number and name in the answer appears in the rows or the question (and asks once for a rewrite if not).
- Prompt: one system prompt (task, the full database schema, a live snapshot of the data, Cypher rules, claim-checking rules, common mistakes, answer rules) plus few-shot user/assistant pairs, all generated from the graph; the visitor's question is always the last user message. Decoding is deterministic (`temperature 0`, `num_ctx 12288`).

**Why a hybrid for detection.** Measured on the 150-case stress suite (`scripts/benchmark_llm_detection.py`):

| Detection design | Correct | Precision | Recall | Median time |
|---|:---:|:---:|:---:|:---:|
| LLM only (rules only as fallback) | 125 / 150 | 100% | 78.2% | 10.5 s |
| **Hybrid: rules first, then LLM verdict** | **150 / 150** | **100%** | **100%** | 0 s for caught cases |

The LLM alone missed 24 false claims (artist 11, city 7, venue 6), so the rules run first. Caveat: the suite was written alongside the rules, and some of its phrasings overlap with the LLM's few-shot examples, so these numbers show the design works on the anticipated cases, not that it generalises. The LLM verdict is what can catch phrasings the rules do not anticipate.

On 26 free-form test questions (`scripts/benchmark_llm_mode.py`):

| Engine | Correct | Wrong answers shown to the user | Median time |
|---|:---:|:---:|:---:|
| Rule-based | 21 / 26 | 5 | ~5 ms |
| **LLM mode, qwen2.5:7b** | **26 / 26** | **0** | 4.8 s |
| LLM mode, llama3.1 (8B)\* | 22 / 26 | 3 | 6.2 s |
| LLM mode, phi3 (3.8B)\* | 21 / 26 | 3 | 5.5 s |

\*Measured with earlier versions of the prompt; the qwen2.5:7b row uses the final one. Results are in `data/llm_mode_results.json` and `data/llm_mode_model_comparison.json`.

The LLM is better at questions that need filtering or aggregation ("which Caravaggio paintings in Naples were painted before 1608?": 7/7 against 4/7), at the cost of about five seconds per answer on an Apple M4. (This table compares the LLM with the rule-based templates on question answering; the templates are now the fallback.)

---

## The catalog (everything below was retrieved from DBpedia)

DBpedia only documents part of this domain. The graph contains exactly what DBpedia has:

### Caravaggio in Naples
| Artwork | Year | Where | Medium | Size |
|---|:---:|---|---|---|
| **The Seven Works of Mercy** | 1607 | Pio Monte della Misericordia | Oil on canvas | 390 × 260 cm |
| **The Flagellation of Christ** | 1607 | Museo di Capodimonte | Oil on canvas | 286 × 213 cm |
| **The Martyrdom of Saint Ursula** | 1610 | Palazzo Zevallos Stigliano | Oil painting | 140.5 × 170.5 cm |

### Battistello Caracciolo in Naples
| Artwork | Year | Where | Medium | Size |
|---|:---:|---|---|---|
| **Baptism of Christ** | — | Girolamini | — | — |
| **Christ Washes the Disciples' Feet** | 1622 | Certosa di San Martino | — | — |
| **Madonna of the Souls in Purgatory** | — | Museo di Capodimonte | — | — |

A dash means DBpedia has no value, and the chatbot says so instead of inventing one. Battistello's other well-known Neapolitan works (for example *The Liberation of Saint Peter*) have no entity in the English DBpedia, so they are not in the graph. The graph also holds 5 Naples venues, the artists' biographies (birth/death date and place, movement, training), 69 Caravaggio works elsewhere, and 150 reference artists with their works.

---

## Running it

### You'll need
- Python 3.10+
- Docker, with a Neo4j container called `neo4j-nlp` (create it once with
  `docker run -d --name neo4j-nlp -p 7474:7474 -p 7687:7687 -e NEO4J_AUTH=neo4j/password neo4j:latest`).
  There's no fallback — the app won't start without Neo4j reachable at `bolt://localhost:7687`.
- Optional, only for the LLM mode: [Ollama](https://ollama.com) with the model pulled once (`ollama pull qwen2.5:7b`). Without it the app still runs, but answers come from the rule-based templates only and a warning is shown.
- A virtual environment:
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### Fastest way: one command
```bash
./run.sh
```
This starts the `neo4j-nlp` container if it's not already running, waits for it to be ready, tells you whether Ollama is available for the LLM engine, then launches the app at `http://localhost:8502`.

### Doing it step by step instead

Build the graph (queries DBpedia with SPARQL and loads Neo4j; takes a few minutes the first time):
```bash
docker start neo4j-nlp   # if it's not already running
.venv/bin/python scripts/build_graph.py
```

Launch the web app:
```bash
.venv/bin/streamlit run app.py --server.port 8502
```
Then open `http://localhost:8502`.

Or use the terminal instead of the browser (the LLM is on by default; add `--no-llm` to use only the templates):
```bash
.venv/bin/python scripts/interactive_cli.py
.venv/bin/python scripts/interactive_cli.py --no-llm
```

LLM engine setup (needed for the main answer engine):
```bash
# install Ollama from https://ollama.com, start it, then:
ollama pull qwen2.5:7b
.venv/bin/python scripts/benchmark_llm_mode.py qwen2.5:7b   # re-run the comparison
```

Run the tests (Neo4j must be running; Ollama is not needed, the LLM-mode tests use a fake model):
```bash
.venv/bin/pytest tests/                     # 61 tests: 60 pass, 1 skipped (the Whisper test needs an audio file)
.venv/bin/python tests/stress_test_150.py   # 150-case stress benchmark, 150/150
```
The audio recordings and the reference sentences used for the ASR experiments are not part of the project; their measured results are kept in `data/asr_*.json`. Everything else runs without them: the end-to-end Whisper test is skipped, and the ASR benchmark scripts print a message instead of running.

---

## Where everything is

```
NLP-Project/
├── app.py                         # The Streamlit app
├── run.sh                         # One-command launch (starts Neo4j if needed, checks Ollama)
├── TECHNICAL_REPORT.pdf           # The project report
├── presentation.pptx              # Slide deck
├── requirements.txt
├── config/
│   └── settings.py                # SPARQL, Neo4j, ASR, TTS and LLM settings
├── docs/
│   └── pipeline_architecture.png  # Diagram used in the report
├── src/
│   ├── data_pipeline/
│   │   ├── sparql_client.py       # Discovers and downloads everything from DBpedia
│   │   └── graph_db.py            # Loads it into Neo4j and reads it back
│   ├── dialogue/
│   │   ├── entity_index.py        # Finds artworks, artists and venues in a question (built from the graph)
│   │   ├── graph_rag.py           # LLM engine: Ollama client, Cypher validation/repair, verifier
│   │   ├── llm_prompts.py         # System prompt, database description and few-shot examples for the LLM
│   │   ├── inconsistency.py       # Catches wrong claims
│   │   ├── state_tracker.py       # Remembers what we're talking about
│   │   └── chatbot.py             # Puts it all together into a reply
│   ├── speech/
│   │   ├── asr.py                 # Whisper speech-to-text
│   │   ├── tts.py                 # Edge-TTS / pyttsx3 text-to-speech
│   │   └── speech_chatbot.py      # Glues ASR + chatbot + TTS together
│   └── utils/
│       └── audio_utils.py         # Audio loading, resampling, normalizing
├── scripts/
│   ├── build_graph.py             # Loads DBpedia data into Neo4j
│   ├── interactive_cli.py         # Chat from the terminal
│   ├── tune_asr_hyperparams.py    # Whisper hyperparameter sweep on real recordings
│   ├── benchmark_asr_models.py    # Whisper model-size comparison
│   ├── benchmark_groq_vs_local.py # Local Whisper vs. Groq's free cloud Whisper API
│   ├── benchmark_domain_prompt.py # Whisper with the DBpedia-derived prompt vs. the old one vs. none
│   ├── benchmark_llm_mode.py      # LLM mode vs. rule-based engine on 26 free-form questions
│   ├── benchmark_llm_detection.py # Hybrid detection on the 150-case stress suite
│   └── accent_calibration_panel.py # A small Streamlit tool for recording test sentences
├── tests/
│   ├── conftest.py
│   ├── test_dialogue.py           # Multi-turn conversation, pronouns, DBpedia-only graph (8)
│   ├── test_inconsistency.py      # Every inconsistency type and regression cases (21)
│   ├── test_llm_mode.py           # LLM mode with a fake model: safety, verifier, fallback, hybrid order, prompt (29)
│   ├── test_asr.py                # Word Error Rate tests (3)
│   └── stress_test_150.py         # 150-case stress benchmark
└── data/
    ├── dbpedia_cache.json           # Cached corpus built from the SPARQL results
    ├── dbpedia_cache.entities.jsonl # Raw per-entity SPARQL responses (lets a rebuild resume offline)
    ├── asr_*.json                   # Results of the four ASR experiments
    ├── llm_mode_results.json        # LLM mode benchmark (qwen2.5:7b final, phi3)
    ├── llm_detection_results.json   # Hybrid detection on the 150-case stress suite
    ├── llm_mode_model_comparison.json # Earlier comparison including llama3.1
    └── stress_test_report_150.json
```

Neo4j isn't a file here — it's a Docker container (`neo4j-nlp`), see **Running it** above.
