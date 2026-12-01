"""Build the dated tables behind yearly snapshot networks.

Run after 06_build_hypergraph.py (07 is not needed):

    python data_extraction/08_build_snapshots.py --rock-only

Pairs use the same rule as 07_build_view.py: two artists collaborate on an album
when both are credited on the same recording on that album. Instead of
collapsing everything into one graph, every (pair, album) is kept with the
album's year, so the network at the end of any year t can be rebuilt:

    edge at year t  <=>  the pair shares >= 2 distinct albums released up to t

which is what src/hgmusic/temporal.py does. With the same options as a view,
the pairs with 2+ albums in total are exactly that view's edges.

Outputs (data/processed/temporal/<name>/):
  pair_albums.parquet    u, v (node_id, u < v), album_idx, year
  artist_albums.parquet  node_id, album_idx, year (every in-scope album an
                         artist is credited on, for activity features)
  albums.parquet         album_idx, year, n_artists (artists credited with the
                         chosen sources)
  manifest.json          options, dump version, code version and counts
"""
import argparse
import importlib
import json
import os
import shutil
import time
from datetime import datetime, timezone

from config import (ALL_SOURCES, DEFAULT_SOURCES, HYPERGRAPH_DIR, TEMPORAL_DIR,
                    connect, dump_info, sql_path)

git_version = importlib.import_module("07_build_view").git_version


def parse_args():
    parser = argparse.ArgumentParser(description="Build dated pair tables for snapshots.")
    parser.add_argument("--name", help="Output folder name (default: built from the options).")
    parser.add_argument("--sources", nargs="+", choices=ALL_SOURCES, default=DEFAULT_SOURCES,
                        help=f"Credit sources (default: {' '.join(DEFAULT_SOURCES)}).")
    parser.add_argument("--rock-only", action="store_true",
                        help="Keep only recordings on albums with is_rock = TRUE.")
    args = parser.parse_args()
    if args.name is None:
        args.name = f"{'rock' if args.rock_only else 'all'}_{'-'.join(args.sources)}"
    return args


def main():
    args = parse_args()
    H = sql_path(HYPERGRAPH_DIR)
    if not (HYPERGRAPH_DIR / "incidence_recording.parquet").exists():
        raise SystemExit(f"Missing {HYPERGRAPH_DIR}. Run 06_build_hypergraph.py first.")

    con = connect()
    for t in ["albums", "incidence_recording", "recording_album"]:
        con.execute(f"CREATE VIEW {t} AS SELECT * FROM '{H}/{t}.parquet'")

    rock = "WHERE is_rock" if args.rock_only else ""
    con.execute(f"CREATE TABLE scope_albums AS SELECT album_idx, year FROM albums {rock}")
    con.execute("""
        CREATE TABLE scope_ra AS
        SELECT ra.recording_idx, ra.album_idx, a.year
        FROM recording_album ra JOIN scope_albums a USING (album_idx)
    """)
    source_list = ", ".join(f"'{s}'" for s in args.sources)
    con.execute(f"""
        CREATE TABLE members AS
        SELECT DISTINCT recording_idx, node_id
        FROM incidence_recording
        WHERE source IN ({source_list})
          AND recording_idx IN (SELECT recording_idx FROM scope_ra)
    """)
    # Artist on album: credited on at least one of its in-scope recordings.
    con.execute("""
        CREATE TABLE artist_albums AS
        SELECT DISTINCT m.node_id, ra.album_idx, ra.year
        FROM members m JOIN scope_ra ra USING (recording_idx)
    """)
    # Pair on album: credited on the same recording of that album.
    con.execute("""
        CREATE TABLE pair_albums AS
        SELECT DISTINCT a.node_id AS u, b.node_id AS v, ra.album_idx, ra.year
        FROM members a
        JOIN members b ON a.recording_idx = b.recording_idx AND a.node_id < b.node_id
        JOIN scope_ra ra ON ra.recording_idx = a.recording_idx
    """)
    con.execute("""
        CREATE TABLE album_sizes AS
        SELECT album_idx, ANY_VALUE(year) AS year, COUNT(*) AS n_artists
        FROM artist_albums GROUP BY album_idx
    """)

    out = TEMPORAL_DIR / args.name
    if out.exists():
        shutil.rmtree(out)
    os.makedirs(out)
    o = sql_path(out)
    con.execute(f"COPY (SELECT * FROM pair_albums ORDER BY year, u, v, album_idx) "
                f"TO '{o}/pair_albums.parquet' (FORMAT PARQUET)")
    con.execute(f"COPY (SELECT * FROM artist_albums ORDER BY year, node_id, album_idx) "
                f"TO '{o}/artist_albums.parquet' (FORMAT PARQUET)")
    con.execute(f"COPY (SELECT * FROM album_sizes ORDER BY album_idx) "
                f"TO '{o}/albums.parquet' (FORMAT PARQUET)")

    one = lambda sql: con.execute(sql).fetchone()[0]  # noqa: E731
    counts = {
        "albums": one("SELECT COUNT(*) FROM album_sizes"),
        "artists": one("SELECT COUNT(DISTINCT node_id) FROM artist_albums"),
        "pair_album_rows": one("SELECT COUNT(*) FROM pair_albums"),
        "pairs": one("SELECT COUNT(*) FROM (SELECT DISTINCT u, v FROM pair_albums)"),
        "pairs_with_2plus_albums": one("""SELECT COUNT(*) FROM (SELECT u, v FROM pair_albums
                                          GROUP BY u, v HAVING COUNT(*) >= 2)"""),
    }
    years = con.execute("SELECT MIN(year), MAX(year) FROM album_sizes").fetchone()
    manifest = {
        "name": args.name,
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "options": {"sources": args.sources, "rock_only": args.rock_only},
        "years": list(years),
        "counts": counts,
        "dump": dump_info(),
        "code": git_version(),
    }
    with open(out / "manifest.json", "w") as f:
        json.dump(manifest, f, indent=2)

    print(f"Temporal tables '{args.name}' ({years[0]}-{years[1]})")
    for key, value in counts.items():
        print(f"  {key:<24}{value:>12,}")
    print(f"Wrote {out}")


if __name__ == "__main__":
    start = time.time()
    main()
    print(f"Finished in {time.time() - start:.1f}s")
