from pathlib import Path
from pydantic import BaseModel, Field


class PathSettings(BaseModel):
    data_dir: Path = Field(default_factory=lambda: Path(__file__).resolve().parent.parent / "data")


class SPARQLSettings(BaseModel):
    endpoint_url: str = "https://dbpedia.org/sparql"
    timeout_seconds: int = 25
    user_agent: str = "NLPProjectNeapolitanHeritageBot/1.0 (University of Naples Federico II)"
    max_retries: int = 4
    artist_seeds: list = ["Caravaggio", "Battistello_Caracciolo"]
    city_resource: str = "Naples"
    naples_bbox: tuple = (40.78, 40.92, 14.15, 14.35)
    reference_artist_limit: int = 150


class Neo4jSettings(BaseModel):
    uri: str = "bolt://localhost:7687"
    user: str = "neo4j"
    password: str = "password"
    database: str = "neo4j"


class SpeechSettings(BaseModel):
    asr_model_name: str = "medium"
    asr_device: str = "cpu"
    tts_voice: str = "en-GB-RyanNeural"
    tts_engine: str = "edge"


class LLMSettings(BaseModel):
    base_url: str = "http://localhost:11434"
    model: str = "qwen2.5:7b"
    temperature: float = 0.0
    top_p: float = 0.8
    top_k: int = 20
    repeat_penalty: float = 1.0
    seed: int = 7
    num_ctx: int = 12288
    plan_max_tokens: int = 200
    answer_max_tokens: int = 130
    keep_alive: str = "30m"
    request_timeout_seconds: int = 60
    max_rows: int = 25
    query_timeout_seconds: int = 8
    max_cypher_retries: int = 2
    retry_temperature: float = 0.2


class AppConfig(BaseModel):
    paths: PathSettings = PathSettings()
    sparql: SPARQLSettings = SPARQLSettings()
    neo4j: Neo4jSettings = Neo4jSettings()
    speech: SpeechSettings = SpeechSettings()
    llm: LLMSettings = LLMSettings()


config = AppConfig()
config.paths.data_dir.mkdir(parents=True, exist_ok=True)
