import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from SPARQLWrapper import JSON, SPARQLWrapper

from config.settings import config

logger = logging.getLogger(__name__)

DBR = "http://dbpedia.org/resource/"

PREFIXES = """
PREFIX dbo: <http://dbpedia.org/ontology/>
PREFIX dbr: <http://dbpedia.org/resource/>
PREFIX dbp: <http://dbpedia.org/property/>
PREFIX dct: <http://purl.org/dc/terms/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX foaf: <http://xmlns.com/foaf/0.1/>
PREFIX geo: <http://www.w3.org/2003/01/geo/wgs84_pos#>
"""

NOISE_PREDICATES = {
    "wikiPageWikiLink", "wikiPageUsesTemplate", "wikiPageID", "wikiPageRevisionID",
    "wikiPageLength", "wikiPageOutDegree", "wikiPageExternalLink", "sameAs",
    "wasDerivedFrom", "wikiPageRedirects", "wikiPageDisambiguates", "hypernym",
    "isPrimaryTopicOf", "seeAlso",
}

GENERIC_TYPES = {"Thing", "Work", "Artwork", "Place", "Agent", "Person", "Organisation", "Location", "Image", "Q386724", "Q838948", "Q15222213", "Q43229", "Q41176", "Q811979", "Q2221906", "Q3551775", "Q4989906", "Q838948"}


def local_name(uri: str) -> str:
    return re.split(r"[/#]", uri.rstrip("/"))[-1]


def resource_name(uri: str) -> str:
    return local_name(uri).replace("_", " ")


def clean_title(label: str) -> str:
    return re.sub(r"\s*\([^)]*\)\s*$", "", label).strip()


def to_graph_uri(uri: str) -> str:
    return uri.replace("https://dbpedia.org", "http://dbpedia.org", 1)


class DBpediaSPARQLClient:
    def __init__(self, endpoint_url: Optional[str] = None, timeout_seconds: Optional[int] = None, cache_file: Optional[Path] = None):
        self.endpoint_url = endpoint_url or config.sparql.endpoint_url
        self.timeout = timeout_seconds or config.sparql.timeout_seconds
        self.cache_file = cache_file or (config.paths.data_dir / "dbpedia_cache.json")
        self._entity_cache: Dict[str, Dict[str, Any]] = {}
        self._entity_log = self.cache_file.with_name(self.cache_file.stem + ".entities.jsonl")
        self._load_entity_log()

    def _load_entity_log(self):
        if not self._entity_log.exists():
            return
        try:
            with open(self._entity_log, "r", encoding="utf-8") as f:
                for line in f:
                    rec = json.loads(line)
                    self._entity_cache[rec["key"]] = rec["entity"]
        except Exception as exc:
            logger.warning("Could not read entity log %s: %s", self._entity_log, exc)

    def _append_entity_log(self, key: str, entity: Dict[str, Any]):
        try:
            self._entity_log.parent.mkdir(parents=True, exist_ok=True)
            with open(self._entity_log, "a", encoding="utf-8") as f:
                f.write(json.dumps({"key": key, "entity": entity}, ensure_ascii=False) + "\n")
        except Exception as exc:
            logger.warning("Could not write entity log: %s", exc)

    def _new_sparql(self) -> SPARQLWrapper:
        sparql = SPARQLWrapper(self.endpoint_url)
        sparql.setReturnFormat(JSON)
        sparql.setTimeout(self.timeout)
        sparql.addCustomHttpHeader("User-Agent", config.sparql.user_agent)
        return sparql

    def execute_query(self, query: str) -> List[Dict[str, Any]]:
        last_error: Optional[Exception] = None
        for attempt in range(config.sparql.max_retries):
            try:
                sparql = self._new_sparql()
                sparql.setQuery(PREFIXES + query)
                response = sparql.query().convert()
                return response["results"].get("bindings", []) if isinstance(response, dict) else []
            except Exception as exc:
                last_error = exc
                time.sleep(2 * (attempt + 1))
        logger.warning("SPARQL query failed after retries: %s", last_error)
        return []

    @staticmethod
    def _val(row: Dict[str, Any], key: str) -> str:
        return row.get(key, {}).get("value", "")

    def fetch_entity(self, uri: str, follow_redirect: bool = True) -> Dict[str, Any]:
        uri = to_graph_uri(uri)
        if uri in self._entity_cache:
            return self._entity_cache[uri]
        rows = self.execute_query(f"SELECT ?p ?o WHERE {{ <{uri}> ?p ?o }} LIMIT 3000")
        props: Dict[str, List[Dict[str, Any]]] = {}
        types: List[str] = []
        categories: List[str] = []
        redirect = ""
        for row in rows:
            pred = local_name(self._val(row, "p"))
            obj = row["o"]
            value = obj.get("value", "")
            lang = obj.get("xml:lang", "")
            is_uri = obj.get("type") == "uri"
            if pred == "type" and is_uri:
                types.append(local_name(value))
                continue
            if pred == "subject" and is_uri:
                categories.append(local_name(value))
                continue
            if pred == "wikiPageRedirects" and is_uri:
                redirect = value
                continue
            if pred in NOISE_PREDICATES and pred != "isPrimaryTopicOf":
                continue
            entry = {"value": value, "lang": lang, "is_uri": is_uri}
            bucket = props.setdefault(pred, [])
            if entry not in bucket:
                bucket.append(entry)
        entity: Dict[str, Any] = {"uri": uri, "props": props, "types": sorted(set(types)), "categories": sorted(set(categories)), "redirect": redirect}
        if not props and redirect and follow_redirect:
            target = self.fetch_entity(redirect, follow_redirect=False)
            target = dict(target)
            target["requested_uri"] = uri
            self._entity_cache[uri] = target
            self._append_entity_log(uri, target)
            return target
        if rows or not redirect:
            self._entity_cache[uri] = entity
            self._append_entity_log(uri, entity)
        return entity

    @staticmethod
    def first(entity: Dict[str, Any], *preds: str, lang: Optional[str] = None, uri: Optional[bool] = None) -> str:
        for pred in preds:
            for item in entity["props"].get(pred, []):
                if lang is not None:
                    if item["lang"] != lang:
                        continue
                elif item["lang"] not in ("", "en"):
                    continue
                if uri is not None and item["is_uri"] != uri:
                    continue
                return item["value"]
        return ""

    @staticmethod
    def all_values(entity: Dict[str, Any], *preds: str, uri: Optional[bool] = None) -> List[str]:
        out: List[str] = []
        for pred in preds:
            for item in entity["props"].get(pred, []):
                if item["lang"] not in ("", "en"):
                    continue
                if uri is not None and item["is_uri"] != uri:
                    continue
                if item["value"] not in out:
                    out.append(item["value"])
        return out

    def label_of(self, uri: str) -> str:
        entity = self.fetch_entity(uri)
        return self.first(entity, "label") or resource_name(uri)

    def _parse_point(self, entity: Dict[str, Any]) -> Dict[str, Optional[float]]:
        lat = self.first(entity, "lat")
        lon = self.first(entity, "long")
        if lat and lon:
            try:
                return {"latitude": float(lat), "longitude": float(lon)}
            except ValueError:
                pass
        point = self.first(entity, "point")
        match = re.match(r"\s*(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)", point)
        if match:
            return {"latitude": float(match.group(1)), "longitude": float(match.group(2))}
        return {"latitude": None, "longitude": None}

    @staticmethod
    def in_naples_bbox(lat: Optional[float], lon: Optional[float]) -> bool:
        if lat is None or lon is None:
            return False
        lat_min, lat_max, lon_min, lon_max = config.sparql.naples_bbox
        return lat_min <= lat <= lat_max and lon_min <= lon <= lon_max

    def _entity_summary(self, entity: Dict[str, Any]) -> Dict[str, Any]:
        flat = {}
        for pred, items in entity["props"].items():
            vals = [i["value"] for i in items if i["lang"] in ("", "en")]
            if vals:
                flat[pred] = vals
        return {"properties": flat, "types": [t for t in entity["types"] if t not in GENERIC_TYPES and not re.match(r"^Q\d+$", t)], "categories": entity["categories"]}

    def fetch_artist(self, resource: str) -> Dict[str, Any]:
        uri = DBR + resource
        entity = self.fetch_entity(uri)
        summary = self._entity_summary(entity)
        return {
            "name": self.first(entity, "label") or resource_name(uri),
            "uri": uri,
            "dbpedia_page": uri.replace("http://dbpedia.org/resource/", "https://dbpedia.org/page/"),
            "wikipedia_url": self.first(entity, "isPrimaryTopicOf"),
            "italian_name": clean_title(self.first(entity, "label", lang="it")),
            "birth_name": self.first(entity, "birthName"),
            "description": self.first(entity, "description"),
            "italian_description": self.first(entity, "description", lang="it"),
            "abstract": self.first(entity, "abstract"),
            "birth_date": self.first(entity, "birthDate"),
            "death_date": self.first(entity, "deathDate"),
            "birth_place": ", ".join(dict.fromkeys(self.label_of(v) for v in self.all_values(entity, "birthPlace", uri=True))),
            "death_place": ", ".join(dict.fromkeys(self.label_of(v) for v in self.all_values(entity, "deathPlace", uri=True))),
            "movement": ", ".join(self._names(entity, "movement")),
            "training": ", ".join(self._names(entity, "training")),
            "nationality": ", ".join(self._names(entity, "nationality")),
            "image": self.first(entity, "depiction") or self.first(entity, "thumbnail"),
            "dbpedia": summary,
        }

    def _names(self, entity: Dict[str, Any], pred: str) -> List[str]:
        out = []
        for item in entity["props"].get(pred, []):
            if item["lang"] not in ("", "en"):
                continue
            name = resource_name(item["value"]) if item["is_uri"] else item["value"]
            for part in re.split(r",\s*", name):
                if part and part not in out:
                    out.append(part)
        return out

    def discover_works(self, artist_resource: str) -> List[str]:
        category = f"{DBR}Category:Paintings_by_{artist_resource}"
        query = f"""
        SELECT DISTINCT ?w WHERE {{
            {{ ?w dbo:author dbr:{artist_resource} }}
            UNION {{ ?w dbo:artist dbr:{artist_resource} }}
            UNION {{ ?w dbp:artist dbr:{artist_resource} }}
            UNION {{ ?w dct:subject <{category}> }}
        }}
        """
        return sorted({self._val(r, "w") for r in self.execute_query(query) if self._val(r, "w")})

    def _location_candidates(self, work: Dict[str, Any]) -> List[Dict[str, str]]:
        cands: List[Dict[str, str]] = []
        for pred in ("museum", "location", "city"):
            for v in self.all_values(work, pred, uri=True):
                cands.append({"uri": v, "via": f"dbo/dbp:{pred}"})
        for cat in work["categories"]:
            m = re.match(r"Category:Paintings_in_(?:the_)?(.+)$", cat)
            if m:
                cands.append({"uri": DBR + m.group(1), "via": "dct:subject category"})
        seen = set()
        unique = []
        for c in cands:
            if c["uri"] not in seen:
                seen.add(c["uri"])
                unique.append(c)
        return unique

    def _is_place_entity(self, entity: Dict[str, Any]) -> bool:
        return bool(entity["props"]) and (self.first(entity, "lat") or self.first(entity, "point") or "Building" in entity["types"] or "Museum" in entity["types"] or "Church" in entity["types"] or "ArchitecturalStructure" in entity["types"])

    def fetch_location(self, uri: str, naples_uri: str) -> Dict[str, Any]:
        entity = self.fetch_entity(uri)
        real_uri = entity.get("uri", uri)
        coords = self._parse_point(entity)
        loc_values = self.all_values(entity, "location", "city", "address")
        street = [v for v in loc_values if not v.startswith("http") and not re.fullmatch(r"\d{4,6}", v)]
        postal = [v for v in loc_values if re.fullmatch(r"\d{4,6}", v)]
        address = ", ".join(street + postal)
        place_links = [v for v in self.all_values(entity, "location", "city", uri=True)]
        city_label = ""
        for link in place_links:
            ent = self.fetch_entity(link)
            if {"Settlement", "City", "Town", "Village"} & set(ent["types"]):
                city_label = self.first(ent, "label") or resource_name(link)
                break
        links_to_naples = any(to_graph_uri(v) == naples_uri for v in place_links)
        in_naples = self.in_naples_bbox(coords["latitude"], coords["longitude"]) or links_to_naples or any("Naples" in c for c in entity["categories"])
        established = self.first(entity, "established", "built", "opened", "completionDate", "foundingYear")
        return {
            "name": self.first(entity, "label") or resource_name(real_uri),
            "uri": real_uri,
            "requested_uri": to_graph_uri(uri),
            "dbpedia_page": real_uri.replace("http://dbpedia.org/resource/", "https://dbpedia.org/page/"),
            "wikipedia_url": self.first(entity, "isPrimaryTopicOf"),
            "italian_name": clean_title(self.first(entity, "label", lang="it")),
            "description": self.first(entity, "description"),
            "italian_description": self.first(entity, "description", lang="it"),
            "address": address,
            "city": city_label or ("Naples" if in_naples else ""),
            "latitude": coords["latitude"],
            "longitude": coords["longitude"],
            "established": established,
            "website": self.first(entity, "homepage", "website"),
            "visitors": self.first(entity, "visitors", "numberOfVisitors"),
            "image": self.first(entity, "depiction") or self.first(entity, "thumbnail"),
            "in_naples": bool(in_naples),
            "dbpedia": self._entity_summary(entity),
        }

    @staticmethod
    def _to_float(text: str) -> Optional[float]:
        try:
            return float(text.replace(",", ""))
        except (ValueError, AttributeError):
            return None

    def _year_of(self, work: Dict[str, Any]) -> Optional[int]:
        for raw in self.all_values(work, "year", "date", "completionDate"):
            m = re.search(r"\b(1[0-9]{3})\b", raw)
            if m:
                return int(m.group(1))
        for cat in work["categories"]:
            m = re.match(r"Category:(\d{4})_paintings", cat)
            if m:
                return int(m.group(1))
        return None

    def fetch_artwork(self, uri: str, artist: Dict[str, Any], naples_uri: str, locations: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
        entity = self.fetch_entity(uri)
        label = self.first(entity, "label") or resource_name(uri)
        title = self.first(entity, "title") or self.first(entity, "name") or clean_title(label)
        medium_raw = self.first(entity, "medium")
        medium = resource_name(medium_raw) if medium_raw.startswith("http") else medium_raw
        height = self._to_float(self.first(entity, "heightMetric", "height"))
        width = self._to_float(self.first(entity, "widthMetric", "width"))
        unit = self.first(entity, "metricUnit") or "cm"
        dims = f"{height:g} {unit} x {width:g} {unit}" if height and width else ""
        other_titles = [t for t in self.all_values(entity, "otherTitle", uri=False)]
        location_info: Dict[str, Any] = {}
        for cand in self._location_candidates(entity):
            loc_entity = self.fetch_entity(cand["uri"])
            if not loc_entity["props"] or not self._is_place_entity(loc_entity):
                continue
            real_uri = loc_entity.get("uri", cand["uri"])
            if real_uri not in locations:
                locations[real_uri] = self.fetch_location(cand["uri"], naples_uri)
            location_info = {"uri": real_uri, "via": cand["via"]}
            break
        loc = locations.get(location_info.get("uri", ""), {})
        return {
            "uri": entity.get("uri", uri),
            "dbpedia_page": uri.replace("http://dbpedia.org/resource/", "https://dbpedia.org/page/"),
            "wikipedia_url": self.first(entity, "isPrimaryTopicOf"),
            "title": title,
            "dbpedia_label": label,
            "italian_title": clean_title(self.first(entity, "label", lang="it")),
            "other_titles": other_titles,
            "artist": artist["name"],
            "artist_uri": artist["uri"],
            "year": self._year_of(entity),
            "medium": medium,
            "height": height,
            "width": width,
            "dimensions": dims,
            "description": self.first(entity, "description"),
            "italian_description": self.first(entity, "description", lang="it"),
            "abstract": self.first(entity, "abstract"),
            "image": self.first(entity, "depiction") or self.first(entity, "thumbnail"),
            "image_file": self.first(entity, "imageFile"),
            "location": loc.get("name", ""),
            "location_uri": loc.get("uri", ""),
            "location_via": location_info.get("via", ""),
            "city": loc.get("city", ""),
            "in_naples": loc.get("in_naples") if loc else None,
            "dbpedia": self._entity_summary(entity),
        }

    def fetch_reference_artists(self, exclude_uris: List[str]) -> List[Dict[str, Any]]:
        query = f"""
        SELECT ?a ?label (SAMPLE(?it) AS ?italian) (COUNT(DISTINCT ?w) AS ?n) WHERE {{
            ?w a dbo:Artwork ; dbo:author ?a .
            ?a rdfs:label ?label . FILTER(lang(?label) = 'en')
            OPTIONAL {{ ?a rdfs:label ?it . FILTER(lang(?it) = 'it') }}
        }} GROUP BY ?a ?label ORDER BY DESC(?n) LIMIT {config.sparql.reference_artist_limit + len(exclude_uris)}
        """
        out = []
        for row in self.execute_query(query):
            uri = self._val(row, "a")
            if uri in exclude_uris:
                continue
            out.append({
                "name": self._val(row, "label"),
                "italian_name": self._val(row, "italian"),
                "uri": uri,
                "dbpedia_paintings": int(self._val(row, "n") or 0),
            })
        return out[: config.sparql.reference_artist_limit]

    def fetch_reference_works(self, artists: List[Dict[str, Any]], chunk: int = 25) -> List[Dict[str, Any]]:
        works: Dict[str, Dict[str, Any]] = {}
        for i in range(0, len(artists), chunk):
            group = artists[i:i + chunk]
            values = " ".join(f"<{a['uri']}>" for a in group)
            names = {a["uri"]: a["name"] for a in group}
            query = f"""
            SELECT ?w ?wl ?a ?m ?ml WHERE {{
                VALUES ?a {{ {values} }}
                ?w a dbo:Painting ; dbo:author ?a ; dbo:museum ?m ; rdfs:label ?wl .
                ?m rdfs:label ?ml .
                FILTER(lang(?wl) = 'en' && lang(?ml) = 'en')
                FILTER NOT EXISTS {{ ?m dbo:location dbr:Naples }}
                FILTER(!CONTAINS(LCASE(STR(?ml)), 'napl') && !CONTAINS(LCASE(STR(?ml)), 'capodimonte'))
            }} LIMIT 1500
            """
            for row in self.execute_query(query):
                uri = self._val(row, "w")
                if uri in works:
                    continue
                works[uri] = {
                    "uri": uri,
                    "title": clean_title(self._val(row, "wl")),
                    "artist": names.get(self._val(row, "a"), ""),
                    "museum": self._val(row, "ml"),
                }
        return list(works.values())

    def fetch_neapolitan_corpus(self, force_refresh: bool = False) -> Dict[str, Any]:
        if not force_refresh and self.cache_file.exists():
            try:
                with open(self.cache_file, "r", encoding="utf-8") as f:
                    cached = json.load(f)
                if cached.get("artworks") and cached.get("artists") and cached.get("locations"):
                    logger.info("Loaded DBpedia corpus from cache: %s", self.cache_file)
                    return cached
            except Exception as exc:
                logger.warning("Could not read cache file %s: %s", self.cache_file, exc)

        logger.info("Querying DBpedia SPARQL endpoint...")
        naples_uri = DBR + config.sparql.city_resource
        naples_entity = self.fetch_entity(naples_uri)
        city = {
            "name": self.first(naples_entity, "label") or "Naples",
            "uri": naples_uri,
            "description": self.first(naples_entity, "description"),
            "latitude": self._parse_point(naples_entity)["latitude"],
            "longitude": self._parse_point(naples_entity)["longitude"],
        }

        artists: Dict[str, Dict[str, Any]] = {}
        for resource in config.sparql.artist_seeds:
            profile = self.fetch_artist(resource)
            artists[profile["name"]] = profile

        locations: Dict[str, Dict[str, Any]] = {}
        artworks: List[Dict[str, Any]] = []
        for artist in artists.values():
            work_uris = self.discover_works(artist["uri"].rsplit("/", 1)[-1])
            logger.info("%s: %d candidate works discovered", artist["name"], len(work_uris))
            with ThreadPoolExecutor(max_workers=3) as pool:
                list(pool.map(self.fetch_entity, work_uris))
            kept = 0
            for idx, work_uri in enumerate(work_uris, 1):
                logger.info("  [%d/%d] %s", idx, len(work_uris), work_uri.rsplit("/", 1)[-1])
                if not {"Painting", "Artwork"} & set(self.fetch_entity(work_uri)["types"]):
                    logger.info("    skipped: not typed as dbo:Painting or dbo:Artwork")
                    continue
                kept += 1
                artworks.append(self.fetch_artwork(work_uri, artist, naples_uri, locations))
            artist["artwork_count"] = kept

        in_scope_uris = [a["uri"] for a in artists.values()]
        reference = self.fetch_reference_artists(in_scope_uris)
        reference_works = self.fetch_reference_works(reference)
        logger.info("Reference artists: %d, reference works: %d", len(reference), len(reference_works))

        payload = {
            "source": "DBpedia SPARQL Endpoint (" + self.endpoint_url + ")",
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "city": city,
            "artists": artists,
            "artworks": artworks,
            "locations": list(locations.values()),
            "reference_artists": reference,
            "reference_works": reference_works,
        }
        try:
            self.cache_file.parent.mkdir(parents=True, exist_ok=True)
            with open(self.cache_file, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2, ensure_ascii=False)
        except Exception as exc:
            logger.warning("Failed to save corpus cache: %s", exc)
        return payload
