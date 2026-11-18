"""Build NetworkX-ready artist collaboration tables from recording incidence data.

Run after 04_build_incidence.py:

    python data_extraction/05_build_network.py

The default network uses the primary artists, recording-detail credits, release
credits, and release-group credits. Composer credits are kept separate because
a songwriter is not necessarily a performer in a session.

Outputs in data/processed:
  network_nodes.parquet / .csv
  network_edges.parquet / .csv
  network_recording_incidence.parquet / .csv
  network_credit_summary.parquet / .csv
"""

import argparse
import os
import sys
import time

from config import PARQUET_DIR, PROCESSED_DIR, connect


PARQUET = str(PARQUET_DIR)
PROCESSED = str(PROCESSED_DIR)
INCIDENCE = os.path.join(PROCESSED, "incidence_recording.parquet")

DEFAULT_SOURCES = ["primary", "detail", "release", "release_group"]
VALID_SOURCES = ["primary", "detail", "release", "release_group", "composer"]


def parse_args():
    parser = argparse.ArgumentParser(
        description="Project recording artist incidence into a weighted NetworkX graph."
    )
    parser.add_argument(
        "--sources",
        nargs="+",
        choices=VALID_SOURCES,
        default=DEFAULT_SOURCES,
        help="Incidence sources included in the projected collaboration network.",
    )
    parser.add_argument(
        "--min-weight",
        type=int,
        default=1,
        help="Minimum number of shared hyperedges required for a retained edge.",
    )
    parser.add_argument(
        "--min-degree",
        type=int,
        default=0,
        help="Remove artists with fewer neighbors from the exported graph.",
    )
    return parser.parse_args()


def sql_list(values):
    return ", ".join("'" + value.replace("'", "''") + "'" for value in values)


def main():
    args = parse_args()

    try:
        import networkx as nx
    except ImportError as exc:
        raise SystemExit(
            "NetworkX is required for 05_build_network.py. Install it with "
            "'python -m pip install networkx'."
        ) from exc

    if not os.path.exists(INCIDENCE):
        raise SystemExit(
            f"Missing {INCIDENCE}. Run 04_build_incidence.py before this script."
        )

    os.makedirs(PROCESSED, exist_ok=True)
    con = connect()
    con.execute("SET preserve_insertion_order=false;")
    con.execute(
        f"""
        CREATE VIEW incidence AS
        SELECT * FROM '{INCIDENCE.replace(os.sep, "/")}';
        CREATE VIEW artist AS
        SELECT * FROM '{os.path.join(PARQUET, "artist.parquet").replace(os.sep, "/")}';
        """
    )

    source_filter = sql_list(args.sources)
    con.execute(f"""
        CREATE TABLE selected_incidence AS
        SELECT DISTINCT
            CAST(recording_id AS VARCHAR) AS recording_id,
            CAST(artist_id AS VARCHAR) AS artist_id,
            CAST(source AS VARCHAR) AS source,
            CAST(role AS VARCHAR) AS role
        FROM incidence
        WHERE source IN ({source_filter})
          AND recording_id IS NOT NULL
          AND artist_id IS NOT NULL;
    """)

    n_incidence = con.execute("SELECT COUNT(*) FROM selected_incidence").fetchone()[0]
    if n_incidence == 0:
        raise SystemExit(
            "No incidence rows matched the selected sources. Available sources are "
            + ", ".join(
                row[0]
                for row in con.execute(
                    "SELECT DISTINCT source FROM incidence ORDER BY source"
                ).fetchall()
            )
        )

    print(f"Selected {n_incidence:,} artist-hyperedge credits from {args.sources}")

    # Build the recording incidence matrix after duplicate filtering. This is
    # useful for hypergraph models and for reconstructing the NetworkX graph.
    con.execute("""
        CREATE TABLE hyperedge_incidence AS
        SELECT recording_id, artist_id, source, role
        FROM selected_incidence
        ORDER BY recording_id, artist_id;
    """)

    # Project each recording containing artists A and B to the collaboration
    # edge A-B. COUNT(DISTINCT recording_id) is the collaboration weight.
    con.execute(f"""
        CREATE TABLE raw_edges AS
        SELECT
            LEAST(a.artist_id, b.artist_id) AS source_artist_id,
            GREATEST(a.artist_id, b.artist_id) AS target_artist_id,
            COUNT(DISTINCT a.recording_id) AS weight
        FROM selected_incidence a
        JOIN selected_incidence b
          ON a.recording_id = b.recording_id
         AND a.artist_id < b.artist_id
        GROUP BY
            LEAST(a.artist_id, b.artist_id),
            GREATEST(a.artist_id, b.artist_id)
        HAVING COUNT(DISTINCT a.recording_id) >= {args.min_weight};
    """)

    if args.min_degree > 0:
        # Degree filtering is iterative because removing low-degree nodes can
        # cause their neighbors to fall below the requested threshold too.
        while True:
            con.execute("""
                CREATE OR REPLACE TABLE remove_nodes AS
                SELECT artist_id
                FROM (
                    SELECT source_artist_id AS artist_id FROM raw_edges
                    UNION ALL
                    SELECT target_artist_id AS artist_id FROM raw_edges
                )
                GROUP BY artist_id
                HAVING COUNT(*) < 0;
            """)
            con.execute(f"""
                CREATE OR REPLACE TABLE remove_nodes AS
                WITH degrees AS (
                    SELECT artist_id, COUNT(*) AS degree
                    FROM (
                        SELECT source_artist_id AS artist_id FROM raw_edges
                        UNION ALL
                        SELECT target_artist_id AS artist_id FROM raw_edges
                    )
                    GROUP BY artist_id
                )
                SELECT artist_id
                FROM degrees
                WHERE degree < {args.min_degree};
            """)
            n_remove = con.execute(
                "SELECT COUNT(*) FROM remove_nodes"
            ).fetchone()[0]
            if n_remove == 0:
                break
            con.execute("""
                DELETE FROM raw_edges
                WHERE source_artist_id IN (SELECT artist_id FROM remove_nodes)
                   OR target_artist_id IN (SELECT artist_id FROM remove_nodes);
            """)
        con.execute("DROP TABLE remove_nodes")

    con.execute("""
        CREATE TABLE node_degrees AS
        SELECT artist_id, COUNT(*) AS degree, SUM(weight) AS weighted_degree
        FROM (
            SELECT source_artist_id AS artist_id, weight FROM raw_edges
            UNION ALL
            SELECT target_artist_id AS artist_id, weight FROM raw_edges
        )
        GROUP BY artist_id;
    """)

    con.execute("""
        CREATE TABLE network_nodes AS
        SELECT
            ROW_NUMBER() OVER (ORDER BY c.artist_id) - 1 AS node_id,
            CAST(c.artist_id AS VARCHAR) AS artist_id,
            CAST(a.gid AS VARCHAR) AS mbid,
            CAST(a.name AS VARCHAR) AS name,
            CAST(a.sort_name AS VARCHAR) AS sort_name,
            CAST(a.type AS VARCHAR) AS artist_type,
            CAST(a.area AS VARCHAR) AS area_id,
            COALESCE(d.degree, 0) AS degree,
            COALESCE(d.weighted_degree, 0) AS weighted_degree
        FROM (
            SELECT source_artist_id AS artist_id FROM raw_edges
            UNION
            SELECT target_artist_id AS artist_id FROM raw_edges
        ) c
        LEFT JOIN artist a ON CAST(a.id AS VARCHAR) = c.artist_id
        LEFT JOIN node_degrees d ON d.artist_id = c.artist_id
        ORDER BY c.artist_id;
    """)

    con.execute("""
        CREATE TABLE network_edges AS
        SELECT
            s.node_id AS source,
            t.node_id AS target,
            CAST(e.source_artist_id AS VARCHAR) AS source_artist_id,
            CAST(e.target_artist_id AS VARCHAR) AS target_artist_id,
            CAST(e.weight AS BIGINT) AS weight,
            sa.name AS source_name,
            ta.name AS target_name
        FROM raw_edges e
        JOIN network_nodes s ON s.artist_id = e.source_artist_id
        JOIN network_nodes t ON t.artist_id = e.target_artist_id
        JOIN artist sa ON CAST(sa.id AS VARCHAR) = e.source_artist_id
        JOIN artist ta ON CAST(ta.id AS VARCHAR) = e.target_artist_id
        ORDER BY weight DESC, source, target;
    """)

    con.execute("""
        CREATE TABLE credit_summary AS
        SELECT
            source,
            CAST(role AS VARCHAR) AS role,
            COUNT(*) AS credit_rows,
            COUNT(DISTINCT artist_id) AS distinct_artists,
            COUNT(DISTINCT recording_id) AS distinct_recordings
        FROM selected_incidence
        GROUP BY source, role
        ORDER BY credit_rows DESC, source, role;
    """)

    outputs = {
        "network_nodes": "network_nodes.parquet",
        "network_edges": "network_edges.parquet",
        "hyperedge_incidence": "network_recording_incidence.parquet",
        "credit_summary": "network_credit_summary.parquet",
    }
    for table, filename in outputs.items():
        path = os.path.join(PROCESSED, filename).replace(os.sep, "/")
        con.execute(f"COPY {table} TO '{path}' (FORMAT PARQUET)")
        con.execute(
            f"COPY {table} TO '{path[:-8]}.csv' "
            "(HEADER, DELIMITER ',')"
        )

    graph = nx.Graph()
    graph.graph["sources"] = args.sources
    graph.graph["min_weight"] = args.min_weight

    node_rows = con.execute("SELECT * FROM network_nodes").fetchall()
    node_columns = [column[0] for column in con.execute(
        "SELECT * FROM network_nodes LIMIT 0"
    ).description]

    for values in node_rows:
        attributes = dict(zip(node_columns, values))
        node_id = attributes.pop("node_id")
        graph.add_node(node_id, **attributes)

    for values in con.execute("SELECT source, target, weight FROM network_edges").fetchall():
        graph.add_edge(values[0], values[1], weight=int(values[2]))

    graph_path = os.path.join(PROCESSED, "artist_collaboration_network.gpickle")
    try:
        import pickle

        with open(graph_path, "wb") as output:
            pickle.dump(graph, output, protocol=pickle.HIGHEST_PROTOCOL)
    except OSError as exc:
        print(f"Warning: could not write NetworkX graph: {exc}", file=sys.stderr)

    print(f"NetworkX graph: {graph.number_of_nodes():,} nodes, "
          f"{graph.number_of_edges():,} edges")
    print(f"Parquet and CSV outputs: {PROCESSED}")
    print(f"NetworkX pickle: {graph_path}")


if __name__ == "__main__":
    start = time.time()
    main()
    print(f"Finished in {time.time() - start:.1f}s")
