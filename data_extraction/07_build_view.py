"""Build a named, unweighted artist collaboration graph (a "view") from the hypergraph.

Run after 06_build_hypergraph.py:

    python data_extraction/07_build_view.py --rock-only
    python data_extraction/07_build_view.py --name full_binary --min-albums 1 \
        --sources primary detail release release_group

Two artists are linked when they are credited on the same recording. An edge is
kept when the pair shares at least --min-albums distinct in-scope albums (the
default, 2, means "worked together on more than one project"). Edges carry no
`weight`; their strength is stored as attributes that a method must opt into.

Outputs (data/processed/views/<name>/):
  edges.parquet   u, v (node_id, u < v), n_albums, n_recordings,
                  first_year, last_year, sources (credit types on either side)
  nodes.parquet   node_id, degree for every artist in scope; degree 0 means the
                  artist has credits in scope but no edge in this view
  manifest.json   options, dump version, code version and counts
"""
import argparse
import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone

from config import (ALL_SOURCES, DEFAULT_SOURCES, HYPERGRAPH_DIR, REPO_ROOT, VIEWS_DIR,
                    connect, dump_info, sql_path)


def parse_args():
    parser = argparse.ArgumentParser(description="Build an unweighted artist graph view.")
    parser.add_argument("--name", help="View folder name (default: built from the options).")
    parser.add_argument("--sources", nargs="+", choices=ALL_SOURCES, default=DEFAULT_SOURCES,
                        help="Credit sources that create co-membership "
                             f"(default: {' '.join(DEFAULT_SOURCES)}).")
    parser.add_argument("--rock-only", action="store_true",
                        help="Keep only recordings on albums with is_rock = TRUE.")
    parser.add_argument("--min-albums", type=int, default=2,
                        help="Minimum distinct shared in-scope albums per edge (default 2).")
    parser.add_argument("--min-degree", type=int, default=0,
                        help="Iteratively drop edges of artists with fewer neighbours.")
    args = parser.parse_args()
    if args.name is None:
        scope = "rock" if args.rock_only else "all"
        args.name = f"{scope}_{'-'.join(args.sources)}_min{args.min_albums}albums"
        if args.min_degree:
            args.name += f"_deg{args.min_degree}"
    return args


def git_version():
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, text=True,
                                capture_output=True, check=True).stdout.strip()
        dirty = bool(subprocess.run(["git", "status", "--porcelain", "--", "data_extraction"],
                                    cwd=REPO_ROOT, text=True, capture_output=True).stdout.strip())
        return {"commit": commit, "uncommitted_changes": dirty}
    except (OSError, subprocess.CalledProcessError):
        return None


def main():
    args = parse_args()
    H = sql_path(HYPERGRAPH_DIR)
    if not (HYPERGRAPH_DIR / "incidence_recording.parquet").exists():
        raise SystemExit(f"Missing {HYPERGRAPH_DIR}. Run 06_build_hypergraph.py first.")

    con = connect()
    for t in ["albums", "incidence_recording", "recording_album", "recordings"]:
        con.execute(f"CREATE VIEW {t} AS SELECT * FROM '{H}/{t}.parquet'")

    rock = "WHERE is_rock" if args.rock_only else ""
    con.execute(f"CREATE TABLE scope_albums AS SELECT album_idx FROM albums {rock}")
    con.execute("""
        CREATE TABLE scope_ra AS
        SELECT recording_idx, album_idx FROM recording_album
        WHERE album_idx IN (SELECT album_idx FROM scope_albums)
    """)

    # One row per (recording, artist), with the credit sources as a bit mask.
    bits = " ".join(f"WHEN '{s}' THEN {1 << i}" for i, s in enumerate(ALL_SOURCES))
    source_list = ", ".join(f"'{s}'" for s in args.sources)
    con.execute(f"""
        CREATE TABLE members AS
        SELECT recording_idx, node_id, bit_or(CASE source {bits} END) AS mask
        FROM incidence_recording
        WHERE source IN ({source_list})
          AND recording_idx IN (SELECT DISTINCT recording_idx FROM scope_ra)
        GROUP BY recording_idx, node_id
    """)

    # Project each recording onto the artist pairs it contains.
    con.execute("""
        CREATE TABLE pairs AS
        SELECT a.node_id AS u, b.node_id AS v, a.recording_idx, a.mask | b.mask AS mask
        FROM members a JOIN members b
          ON a.recording_idx = b.recording_idx AND a.node_id < b.node_id
    """)
    names = "[" + ", ".join(f"'{s}'" for s in ALL_SOURCES) + "]"
    con.execute(f"""
        CREATE TABLE edges AS
        WITH rec AS (
            SELECT u, v, COUNT(*) AS n_recordings, bit_or(p.mask) AS mask,
                   MIN(r.year) AS first_year, MAX(r.year) AS last_year
            FROM pairs p JOIN recordings r USING (recording_idx)
            GROUP BY u, v
        ),
        alb AS (
            SELECT u, v, COUNT(DISTINCT album_idx) AS n_albums
            FROM pairs JOIN scope_ra USING (recording_idx)
            GROUP BY u, v
            HAVING COUNT(DISTINCT album_idx) >= {args.min_albums}
        )
        SELECT u, v, alb.n_albums, rec.n_recordings, rec.first_year, rec.last_year,
               list_filter({names}, lambda s, i: (rec.mask >> (i - 1)) & 1 = 1) AS sources
        FROM alb JOIN rec USING (u, v)
    """)

    if args.min_degree > 0:
        # Removing low-degree artists can push their neighbours below the threshold.
        while True:
            con.execute(f"""
                CREATE OR REPLACE TABLE low AS
                SELECT n FROM (SELECT u AS n FROM edges UNION ALL SELECT v FROM edges)
                GROUP BY n HAVING COUNT(*) < {args.min_degree}
            """)
            if con.execute("SELECT COUNT(*) FROM low").fetchone()[0] == 0:
                break
            con.execute("DELETE FROM edges WHERE u IN (SELECT n FROM low) "
                        "OR v IN (SELECT n FROM low)")

    con.execute("""
        CREATE TABLE nodes AS
        WITH deg AS (SELECT n AS node_id, COUNT(*) AS degree
                     FROM (SELECT u AS n FROM edges UNION ALL SELECT v FROM edges)
                     GROUP BY n)
        SELECT m.node_id, COALESCE(deg.degree, 0) AS degree
        FROM (SELECT DISTINCT node_id FROM members) m
        LEFT JOIN deg USING (node_id)
        ORDER BY m.node_id
    """)

    out = VIEWS_DIR / args.name
    if out.exists():
        shutil.rmtree(out)
    os.makedirs(out)
    con.execute(f"COPY (SELECT * FROM edges ORDER BY u, v) TO '{sql_path(out)}/edges.parquet' "
                "(FORMAT PARQUET)")
    con.execute(f"COPY nodes TO '{sql_path(out)}/nodes.parquet' (FORMAT PARQUET)")

    one = lambda sql: con.execute(sql).fetchone()[0]  # noqa: E731
    counts = {
        "albums_in_scope": one("SELECT COUNT(*) FROM scope_albums"),
        "recordings_in_scope": one("SELECT COUNT(DISTINCT recording_idx) FROM scope_ra"),
        "artists_in_scope": one("SELECT COUNT(*) FROM nodes"),
        "artists_with_edges": one("SELECT COUNT(*) FROM nodes WHERE degree > 0"),
        "edges": one("SELECT COUNT(*) FROM edges"),
    }
    manifest = {
        "name": args.name,
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "options": {"sources": args.sources, "rock_only": args.rock_only,
                    "min_albums": args.min_albums, "min_degree": args.min_degree},
        "counts": counts,
        "dump": dump_info(),
        "code": git_version(),
    }
    with open(out / "manifest.json", "w") as f:
        json.dump(manifest, f, indent=2)

    print(f"View '{args.name}'")
    for key, value in counts.items():
        print(f"  {key:<22}{value:>10,}")
    print(f"Wrote {out}")


if __name__ == "__main__":
    start = time.time()
    main()
    print(f"Finished in {time.time() - start:.1f}s")
