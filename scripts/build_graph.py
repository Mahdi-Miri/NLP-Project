import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.data_pipeline.sparql_client import DBpediaSPARQLClient
from src.data_pipeline.graph_db import NeapolitanArtGraph


def main():
    print("=" * 60)
    print("Building Neapolitan Art Knowledge Graph from DBpedia SPARQL")
    print("=" * 60)

    client = DBpediaSPARQLClient()
    print("Executing SPARQL queries against DBpedia...")
    corpus = client.fetch_neapolitan_corpus(force_refresh=True)
    print(f"Retrieved {len(corpus['artworks'])} artworks, {len(corpus['artists'])} artists, {len(corpus['locations'])} locations, {len(corpus.get('reference_artists', []))} reference artists.")

    print("\nInitializing Graph Database...")
    graph = NeapolitanArtGraph()
    print(f"Active backend: {graph.active_backend.upper()}")
    graph.populate(corpus)

    artworks = graph.get_all_artworks()
    venues = graph.get_all_locations()
    artists = graph.get_all_artists()

    print("\nKnowledge Graph Verification:")
    print(f"- Total Artists in Graph: {len(artists)}")
    for a in artists:
        print(f"  * {a['name']}: {a.get('artwork_count', 0)} works in Naples, {a.get('other_works_count', 0)} elsewhere")

    print(f"\n- Total Venues in Naples: {len(venues)}")
    for v in venues:
        print(f"  * {v['name']}: {v.get('artwork_count', 0)} works ({v.get('address', '')})")

    print(f"\n- Total Artworks in Naples: {len(artworks)}")
    for art in artworks:
        print(f"  * '{art['title']}' ({art.get('year') or 'n/a'}) by {art['artist']} @ {art['location'] or 'location not in DBpedia'}")

    print("\nGraph build completed successfully.")


if __name__ == "__main__":
    main()
