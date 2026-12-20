import json
import logging
import re
from typing import Any, Dict, List, Optional

from config.settings import config

logger = logging.getLogger(__name__)

try:
    from neo4j import GraphDatabase, Driver
    NEO4J_AVAILABLE = True
except ImportError:
    NEO4J_AVAILABLE = False
    Driver = Any


class Neo4jGraphStore:
    def __init__(
        self,
        uri: Optional[str] = None,
        user: Optional[str] = None,
        password: Optional[str] = None,
        database: Optional[str] = None,
    ):
        self.uri = uri or config.neo4j.uri
        self.user = user or config.neo4j.user
        self.password = password or config.neo4j.password
        self.database = database or config.neo4j.database
        self._driver: Optional[Driver] = None

    def connect(self) -> bool:
        if not NEO4J_AVAILABLE:
            logger.warning("neo4j library is not installed.")
            return False
        try:
            self._driver = GraphDatabase.driver(
                self.uri, auth=(self.user, self.password)
            )
            self._driver.verify_connectivity()
            logger.info("Connected to Neo4j instance at %s", self.uri)
            return True
        except Exception as exc:
            logger.info("Neo4j connection failed at %s (%s)", self.uri, exc)
            self._driver = None
            return False

    def close(self):
        if self._driver:
            self._driver.close()

    def initialize_schema(self):
        if not self._driver:
            return
        constraints = [
            "DROP CONSTRAINT artwork_uri_unique IF EXISTS",
            "DROP CONSTRAINT location_name_unique IF EXISTS",
            "CREATE CONSTRAINT artwork_uri_unique IF NOT EXISTS FOR (a:Artwork) REQUIRE a.uri IS UNIQUE",
            "CREATE CONSTRAINT artist_uri_unique IF NOT EXISTS FOR (p:Artist) REQUIRE p.uri IS UNIQUE",
            "CREATE CONSTRAINT location_uri_unique IF NOT EXISTS FOR (l:Location) REQUIRE l.uri IS UNIQUE",
            "CREATE CONSTRAINT city_uri_unique IF NOT EXISTS FOR (c:City) REQUIRE c.uri IS UNIQUE",
            "CREATE CONSTRAINT subject_name_unique IF NOT EXISTS FOR (s:Subject) REQUIRE s.name IS UNIQUE",
            "CREATE CONSTRAINT reference_artist_uri_unique IF NOT EXISTS FOR (r:ReferenceArtist) REQUIRE r.uri IS UNIQUE",
            "CREATE CONSTRAINT reference_work_uri_unique IF NOT EXISTS FOR (w:ReferenceWork) REQUIRE w.uri IS UNIQUE",
        ]
        with self._driver.session(database=self.database) as session:
            for constraint_query in constraints:
                try:
                    session.run(constraint_query)
                except Exception as exc:
                    logger.debug("Constraint notice: %s", exc)

    def populate(self, corpus: Dict[str, Any]):
        if not self._driver:
            raise ConnectionError("Neo4j driver is not connected.")

        self.initialize_schema()
        city = corpus.get("city", {})

        with self._driver.session(database=self.database) as session:
            session.run("MATCH (n) DETACH DELETE n")

            session.run(
                """
                MERGE (c:City {uri: $uri})
                SET c.name = $name, c.description = $description,
                    c.latitude = $latitude, c.longitude = $longitude, c.source = 'DBpedia'
                """,
                uri=city.get("uri", ""),
                name=city.get("name", "Naples"),
                description=city.get("description", ""),
                latitude=city.get("latitude"),
                longitude=city.get("longitude"),
            )

            for a in corpus.get("artists", {}).values():
                session.run(
                    """
                    MERGE (p:Artist {uri: $uri})
                    SET p.name = $name, p.italian_name = $italian_name, p.birth_name = $birth_name,
                        p.dbpedia_page = $dbpedia_page, p.wikipedia_url = $wikipedia_url,
                        p.description = $description, p.italian_description = $italian_description,
                        p.abstract = $abstract, p.birth_date = $birth_date, p.death_date = $death_date,
                        p.birth_place = $birth_place, p.death_place = $death_place,
                        p.movement = $movement, p.training = $training, p.nationality = $nationality,
                        p.image = $image, p.dbpedia_json = $dbpedia_json, p.source = 'DBpedia'
                    """,
                    uri=a["uri"], name=a["name"], italian_name=a.get("italian_name", ""),
                    birth_name=a.get("birth_name", ""), dbpedia_page=a.get("dbpedia_page", ""),
                    wikipedia_url=a.get("wikipedia_url", ""), description=a.get("description", ""),
                    italian_description=a.get("italian_description", ""), abstract=a.get("abstract", ""),
                    birth_date=a.get("birth_date", ""), death_date=a.get("death_date", ""),
                    birth_place=a.get("birth_place", ""), death_place=a.get("death_place", ""),
                    movement=a.get("movement", ""), training=a.get("training", ""),
                    nationality=a.get("nationality", ""), image=a.get("image", ""),
                    dbpedia_json=json.dumps(a.get("dbpedia", {}), ensure_ascii=False),
                )

            for loc in corpus.get("locations", []):
                session.run(
                    """
                    MERGE (l:Location {uri: $uri})
                    SET l.name = $name, l.italian_name = $italian_name, l.dbpedia_page = $dbpedia_page,
                        l.wikipedia_url = $wikipedia_url, l.description = $description,
                        l.italian_description = $italian_description, l.address = $address,
                        l.city = $city, l.latitude = $latitude, l.longitude = $longitude,
                        l.established = $established, l.website = $website, l.visitors = $visitors,
                        l.image = $image, l.in_naples = $in_naples,
                        l.dbpedia_json = $dbpedia_json, l.source = 'DBpedia'
                    """,
                    uri=loc["uri"], name=loc["name"], italian_name=loc.get("italian_name", ""),
                    dbpedia_page=loc.get("dbpedia_page", ""), wikipedia_url=loc.get("wikipedia_url", ""),
                    description=loc.get("description", ""), italian_description=loc.get("italian_description", ""),
                    address=loc.get("address", ""), city=loc.get("city", ""),
                    latitude=loc.get("latitude"), longitude=loc.get("longitude"),
                    established=loc.get("established", ""), website=loc.get("website", ""),
                    visitors=loc.get("visitors", ""), image=loc.get("image", ""),
                    in_naples=bool(loc.get("in_naples")),
                    dbpedia_json=json.dumps(loc.get("dbpedia", {}), ensure_ascii=False),
                )
                if loc.get("in_naples"):
                    session.run(
                        "MATCH (l:Location {uri: $uri}), (c:City {uri: $city_uri}) MERGE (l)-[:IN_CITY]->(c)",
                        uri=loc["uri"], city_uri=city.get("uri", ""),
                    )

            for art in corpus.get("artworks", []):
                session.run(
                    """
                    MERGE (a:Artwork {uri: $uri})
                    SET a.title = $title, a.dbpedia_label = $dbpedia_label, a.italian_title = $italian_title,
                        a.other_titles = $other_titles, a.dbpedia_page = $dbpedia_page,
                        a.wikipedia_url = $wikipedia_url, a.year = $year, a.medium = $medium,
                        a.height = $height, a.width = $width, a.dimensions = $dimensions,
                        a.description = $description, a.italian_description = $italian_description,
                        a.abstract = $abstract, a.image = $image, a.image_file = $image_file,
                        a.in_naples = $in_naples, a.location_via = $location_via,
                        a.dbpedia_json = $dbpedia_json, a.source = 'DBpedia'
                    WITH a
                    MATCH (p:Artist {uri: $artist_uri})
                    MERGE (p)-[:PAINTED]->(a)
                    """,
                    uri=art["uri"], title=art["title"], dbpedia_label=art.get("dbpedia_label", ""),
                    italian_title=art.get("italian_title", ""), other_titles=art.get("other_titles", []),
                    dbpedia_page=art.get("dbpedia_page", ""), wikipedia_url=art.get("wikipedia_url", ""),
                    year=art.get("year"), medium=art.get("medium", ""), height=art.get("height"),
                    width=art.get("width"), dimensions=art.get("dimensions", ""),
                    description=art.get("description", ""), italian_description=art.get("italian_description", ""),
                    abstract=art.get("abstract", ""), image=art.get("image", ""),
                    image_file=art.get("image_file", ""), in_naples=art.get("in_naples"),
                    location_via=art.get("location_via", ""),
                    dbpedia_json=json.dumps(art.get("dbpedia", {}), ensure_ascii=False),
                    artist_uri=art["artist_uri"],
                )
                if art.get("location_uri"):
                    session.run(
                        "MATCH (a:Artwork {uri: $a_uri}), (l:Location {uri: $l_uri}) MERGE (a)-[:LOCATED_AT]->(l)",
                        a_uri=art["uri"], l_uri=art["location_uri"],
                    )
                for cat in art.get("dbpedia", {}).get("categories", []):
                    m = re.match(r"Category:Paintings_of_(.+)$", cat)
                    if m:
                        session.run(
                            """
                            MERGE (s:Subject {name: $name})
                            WITH s
                            MATCH (a:Artwork {uri: $uri})
                            MERGE (a)-[:DEPICTS]->(s)
                            """,
                            name=m.group(1).replace("_", " "), uri=art["uri"],
                        )

            for ref in corpus.get("reference_artists", []):
                session.run(
                    "MERGE (r:ReferenceArtist {uri: $uri}) SET r.name = $name, r.italian_name = $it, r.dbpedia_paintings = $n, r.source = 'DBpedia'",
                    uri=ref["uri"], name=ref["name"], it=ref.get("italian_name", ""), n=ref.get("dbpedia_paintings", 0),
                )

            session.run(
                """
                UNWIND $works AS w
                MERGE (rw:ReferenceWork {uri: w.uri})
                SET rw.title = w.title, rw.artist = w.artist, rw.museum = w.museum, rw.source = 'DBpedia'
                WITH rw, w
                MATCH (r:ReferenceArtist {name: w.artist})
                MERGE (r)-[:PAINTED]->(rw)
                """,
                works=corpus.get("reference_works", []),
            )

        logger.info("Successfully populated Neo4j graph database.")

    def run_cypher(self, query: str, parameters: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        if not self._driver:
            raise ConnectionError("Neo4j driver not connected.")
        with self._driver.session(database=self.database) as session:
            result = session.run(query, parameters or {})
            return [record.data() for record in result]

    def run_read_only(self, query: str, timeout_seconds: float) -> List[Dict[str, Any]]:
        if not self._driver:
            raise ConnectionError("Neo4j driver not connected.")
        with self._driver.session(database=self.database, default_access_mode="READ") as session:
            with session.begin_transaction(timeout=timeout_seconds) as tx:
                return [record.data() for record in tx.run(query)]


class NeapolitanArtGraph:
    def __init__(self):
        self.neo4j_store = Neo4jGraphStore()
        self.active_backend = "neo4j"

        if not self.neo4j_store.connect():
            raise ConnectionError(
                f"Could not connect to Neo4j at {self.neo4j_store.uri}. "
                "This project requires a running Neo4j instance (e.g. `docker start neo4j-nlp`); "
                "there is no SQLite fallback."
            )
        logger.info("Using Neo4j as active graph engine.")
        self._cache: Dict[str, Any] = {}

    def populate(self, corpus: Dict[str, Any]):
        self.neo4j_store.populate(corpus)
        self._cache = {}

    _ARTWORK_RETURN = """
        RETURN a.title AS title, a.italian_title AS italian_title, a.other_titles AS other_titles,
               a.year AS year, a.medium AS medium, a.dimensions AS dimensions,
               a.description AS description, a.abstract AS abstract, a.uri AS uri,
               a.dbpedia_page AS dbpedia_page, a.wikipedia_url AS wikipedia_url,
               a.image AS image, a.in_naples AS in_naples,
               p.name AS artist, l.name AS location, l.address AS address, l.city AS city,
               l.uri AS location_uri
        ORDER BY p.name, a.title
    """

    def _artworks(self, in_naples: Optional[bool]) -> List[Dict[str, Any]]:
        key = f"artworks:{in_naples}"
        if key in self._cache:
            return self._cache[key]
        if in_naples is True:
            where = "WHERE a.in_naples = true"
        elif in_naples is False:
            where = "WHERE a.in_naples = false"
        else:
            where = ""
        query = f"MATCH (p:Artist)-[:PAINTED]->(a:Artwork) {where} OPTIONAL MATCH (a)-[:LOCATED_AT]->(l:Location) " + self._ARTWORK_RETURN
        rows = self.neo4j_store.run_cypher(query)
        for r in rows:
            r["location"] = r.get("location") or ""
        self._cache[key] = rows
        return rows

    def get_all_artworks(self) -> List[Dict[str, Any]]:
        return self._artworks(True)

    def get_artworks_elsewhere(self) -> List[Dict[str, Any]]:
        return self._artworks(False)

    def get_artworks_by_artist(self, artist_name: str) -> List[Dict[str, Any]]:
        pattern = artist_name.lower()
        return [a for a in self.get_all_artworks() if pattern in a.get("artist", "").lower()]

    def get_all_locations(self) -> List[Dict[str, Any]]:
        if "locations" in self._cache:
            return self._cache["locations"]
        query = """
        MATCH (l:Location) WHERE l.in_naples = true
        RETURN l.name AS name, l.italian_name AS italian_name, l.uri AS uri,
               l.dbpedia_page AS dbpedia_page, l.wikipedia_url AS wikipedia_url,
               l.address AS address, l.description AS description, l.city AS city,
               l.latitude AS latitude, l.longitude AS longitude,
               l.established AS established, l.website AS website, l.image AS image
        ORDER BY l.name
        """
        records = self.neo4j_store.run_cypher(query)
        all_arts = self.get_all_artworks()
        for loc in records:
            arts = [a for a in all_arts if a.get("location_uri") == loc["uri"]]
            loc["artworks"] = [a["title"] for a in arts]
            loc["artwork_count"] = len(arts)
        self._cache["locations"] = records
        return records

    def get_all_artists(self) -> List[Dict[str, Any]]:
        if "artists" in self._cache:
            return self._cache["artists"]
        query = """
        MATCH (p:Artist)
        RETURN p.name AS name, p.italian_name AS italian_name, p.uri AS uri,
               p.dbpedia_page AS dbpedia_page, p.birth_name AS birth_name,
               p.description AS description, p.birth_date AS birth_date,
               p.death_date AS death_date, p.birth_place AS birth_place,
               p.death_place AS death_place, p.movement AS movement,
               p.training AS training, p.nationality AS nationality, p.image AS image
        ORDER BY p.name
        """
        records = self.neo4j_store.run_cypher(query)
        naples = self.get_all_artworks()
        elsewhere = self.get_artworks_elsewhere()
        for artist in records:
            artist["artworks"] = [a["title"] for a in naples if a["artist"] == artist["name"]]
            artist["artwork_count"] = len(artist["artworks"])
            artist["other_works_count"] = len([a for a in elsewhere if a["artist"] == artist["name"]])
        self._cache["artists"] = records
        return records

    def get_reference_artists(self) -> List[Dict[str, Any]]:
        if "reference" not in self._cache:
            self._cache["reference"] = self.neo4j_store.run_cypher(
                "MATCH (r:ReferenceArtist) RETURN r.name AS name, r.italian_name AS italian_name ORDER BY r.dbpedia_paintings DESC"
            )
        return self._cache["reference"]

    def get_reference_works(self) -> List[Dict[str, Any]]:
        if "reference_works" not in self._cache:
            self._cache["reference_works"] = self.neo4j_store.run_cypher(
                "MATCH (r:ReferenceArtist)-[:PAINTED]->(w:ReferenceWork) RETURN w.title AS title, r.name AS artist, w.museum AS location, '' AS city"
            )
        return self._cache["reference_works"]
