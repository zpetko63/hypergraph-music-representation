"""Write the base hypergraph tables with fixed integer IDs.

Run after 05_genre_labels.py:

    python data_extraction/06_build_hypergraph.py

Nothing is filtered here: every credit from 04_build_incidence.py is kept with
its source and role. Filtered networks are built from these tables by
07_build_view.py and by the loaders in src/hgmusic/load.py.

Outputs (data/processed/hypergraph/):
  artists.parquet              node_id, artist_id, mbid, name, artist_type, area_id,
                               n_recordings, n_albums, top_role
  albums.parquet               album_idx, rg_id, mbid, title, year, n_recordings,
                               genre_tags, label_source, is_rock, subgenres,
                               subgenre, split
  recordings.parquet           recording_idx, recording_id, mbid, title, year, n_albums
  incidence_recording.parquet  recording_idx, node_id, source, role
  incidence_album.parquet      album_idx, node_id, source, role
  recording_album.parquet      recording_idx, album_idx
  manifest.json                dump version and row counts

IDs are contiguous (0..N-1) and ordered by MusicBrainz numeric ID, so they are
stable for a given dump and shared by every view.

Recordings and albums are kept in separate incidence tables because a
recording can appear on several albums (for example an album and a single).
"""
import json
import os

from config import HYPERGRAPH_DIR, PARQUET_DIR, PROCESSED_DIR, connect, dump_info, sql_path

P, PROC, OUT = sql_path(PARQUET_DIR), sql_path(PROCESSED_DIR), sql_path(HYPERGRAPH_DIR)
os.makedirs(OUT, exist_ok=True)
con = connect()

for t in ["artist", "artist_type", "recording", "release_group", "release_group_meta"]:
    con.execute(f"CREATE VIEW {t} AS SELECT * FROM '{P}/{t}.parquet'")
for t in ["incidence_recording", "incidence_album", "recording_album", "pilot_recordings",
          "album_labels"]:
    con.execute(f"CREATE VIEW src_{t} AS SELECT * FROM '{PROC}/{t}.parquet'")

# ---------------------------------------------------------------- ID maps
con.execute("""
CREATE TABLE artist_ids AS
SELECT ROW_NUMBER() OVER (ORDER BY CAST(artist_id AS BIGINT)) - 1 AS node_id, artist_id
FROM (SELECT artist_id FROM src_incidence_recording
      UNION SELECT artist_id FROM src_incidence_album)
""")
con.execute("""
CREATE TABLE album_ids AS
SELECT ROW_NUMBER() OVER (ORDER BY CAST(rg_id AS BIGINT)) - 1 AS album_idx, rg_id
FROM src_album_labels
""")
con.execute("""
CREATE TABLE recording_ids AS
SELECT ROW_NUMBER() OVER (ORDER BY CAST(recording_id AS BIGINT)) - 1 AS recording_idx,
       recording_id, year
FROM src_pilot_recordings
""")

# ---------------------------------------------------------------- incidence
con.execute("""
CREATE TABLE incidence_recording AS
SELECT r.recording_idx, a.node_id, i.source, i.role
FROM src_incidence_recording i
JOIN recording_ids r USING (recording_id)
JOIN artist_ids a USING (artist_id)
ORDER BY r.recording_idx, a.node_id
""")
con.execute("""
CREATE TABLE incidence_album AS
SELECT b.album_idx, a.node_id, i.source, i.role
FROM src_incidence_album i
JOIN album_ids b USING (rg_id)
JOIN artist_ids a USING (artist_id)
ORDER BY b.album_idx, a.node_id
""")
con.execute("""
CREATE TABLE recording_album AS
SELECT r.recording_idx, b.album_idx
FROM src_recording_album m
JOIN recording_ids r USING (recording_id)
JOIN album_ids b USING (rg_id)
ORDER BY r.recording_idx, b.album_idx
""")

# ---------------------------------------------------------------- entity tables
con.execute("""
CREATE TABLE artists AS
WITH rec AS (SELECT node_id, COUNT(DISTINCT recording_idx) AS n_recordings,
                    mode(role) AS top_role
             FROM incidence_recording GROUP BY node_id),
     alb AS (SELECT node_id, COUNT(DISTINCT album_idx) AS n_albums
             FROM incidence_album GROUP BY node_id)
SELECT i.node_id, i.artist_id, a.gid AS mbid, a.name, t.name AS artist_type,
       a.area AS area_id,
       COALESCE(rec.n_recordings, 0) AS n_recordings,
       COALESCE(alb.n_albums, 0) AS n_albums,
       rec.top_role
FROM artist_ids i
JOIN artist a ON a.id = i.artist_id
LEFT JOIN artist_type t ON t.id = a.type
LEFT JOIN rec USING (node_id)
LEFT JOIN alb USING (node_id)
ORDER BY i.node_id
""")
con.execute("""
CREATE TABLE albums AS
WITH n AS (SELECT album_idx, COUNT(*) AS n_recordings FROM recording_album GROUP BY 1)
SELECT b.album_idx, b.rg_id, rg.gid AS mbid, rg.name AS title,
       CAST(m.first_release_year AS INT) AS year,
       COALESCE(n.n_recordings, 0) AS n_recordings,
       l.genre_tags, l.label_source, l.is_rock, l.subgenres, l.subgenre, l.split
FROM album_ids b
JOIN release_group rg ON rg.id = b.rg_id
LEFT JOIN release_group_meta m ON m.id = b.rg_id
LEFT JOIN n USING (album_idx)
JOIN src_album_labels l USING (rg_id)
ORDER BY b.album_idx
""")
con.execute("""
CREATE TABLE recordings AS
WITH n AS (SELECT recording_idx, COUNT(*) AS n_albums FROM recording_album GROUP BY 1)
SELECT r.recording_idx, r.recording_id, rec.gid AS mbid, rec.name AS title,
       CAST(r.year AS INT) AS year, COALESCE(n.n_albums, 0) AS n_albums
FROM recording_ids r
JOIN recording rec ON rec.id = r.recording_id
LEFT JOIN n USING (recording_idx)
ORDER BY r.recording_idx
""")

# ---------------------------------------------------------------- save
counts = {}
for table in ["artists", "albums", "recordings", "incidence_recording",
              "incidence_album", "recording_album"]:
    con.execute(f"COPY {table} TO '{OUT}/{table}.parquet' (FORMAT PARQUET)")
    counts[table] = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    print(f"{table:<22}{counts[table]:>12,}")

# Every incidence row must survive the ID mapping
for name, src in [("incidence_recording", "src_incidence_recording"),
                  ("incidence_album", "src_incidence_album"),
                  ("recording_album", "src_recording_album")]:
    n_src = con.execute(f"SELECT COUNT(*) FROM {src}").fetchone()[0]
    if n_src != counts[name]:
        raise SystemExit(f"{name}: {n_src - counts[name]:,} rows lost while mapping IDs")

with open(os.path.join(HYPERGRAPH_DIR, "manifest.json"), "w") as f:
    json.dump({"dump": dump_info(), "rows": counts}, f, indent=2)
print(f"\nWrote {HYPERGRAPH_DIR}")
