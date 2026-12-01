"""Extract the studio-release pilot, YEAR_MIN-YEAR_MAX in config.py (artist -> recording credits)."""
import os

# YEAR_MIN/YEAR_MAX live in config.py: widen or remove them for the full dataset
from config import PARQUET_DIR, PROCESSED_DIR, VARIOUS_ARTISTS, YEAR_MAX, YEAR_MIN, connect, sql_path

P = sql_path(PARQUET_DIR)
OUT = sql_path(PROCESSED_DIR)

os.makedirs(OUT, exist_ok=True)
con = connect()

# Studio release groups in range; secondary types matched by name, not ID
con.execute(f"""
CREATE VIEW studio_rgs AS
SELECT rg.id AS rg_id, CAST(m.first_release_year AS INT) AS year
FROM '{P}/release_group.parquet' rg
JOIN '{P}/release_group_meta.parquet' m USING (id)
JOIN '{P}/release_group_primary_type.parquet' pt ON pt.id = rg.type
WHERE CAST(m.first_release_year AS INT) BETWEEN {YEAR_MIN} AND {YEAR_MAX}
  AND pt.name IN ('Album', 'Single', 'EP')
  AND NOT EXISTS (
      SELECT 1
      FROM '{P}/release_group_secondary_type_join.parquet' j
      JOIN '{P}/release_group_secondary_type.parquet' st ON st.id = j.secondary_type
      WHERE j.release_group = rg.id
        AND st.name IN ('Live', 'Remix', 'Compilation', 'Demo', 'DJ-mix')
  );
""")

# Recording -> release group via track -> medium -> release; earliest year wins
con.execute(f"""
CREATE VIEW pilot_recordings AS
SELECT t.recording AS recording_id, MIN(s.year) AS year
FROM '{P}/track.parquet' t
JOIN '{P}/medium.parquet' md ON md.id = t.medium
JOIN '{P}/release.parquet' r ON r.id = md.release
JOIN studio_rgs s ON s.rg_id = r.release_group
GROUP BY t.recording;
""")
con.execute(f"COPY pilot_recordings TO '{OUT}/pilot_recordings.parquet' (FORMAT PARQUET);")

# Artist -> recording credits with role names and credit date windows
con.execute(f"""
COPY (
    SELECT ar.artist_id, ar.recording_id, pr.year, lt.name AS role,
           CAST(l.begin_year AS INT) AS credit_begin,
           CAST(l.end_year AS INT) AS credit_end
    FROM '{P}/l_artist_recording.parquet' ar
    JOIN pilot_recordings pr ON pr.recording_id = ar.recording_id
    JOIN '{P}/link.parquet' l ON l.id = ar.link
    JOIN '{P}/link_type.parquet' lt ON lt.id = l.link_type
    JOIN '{P}/artist.parquet' a ON a.id = ar.artist_id
    WHERE a.gid <> '{VARIOUS_ARTISTS}'
) TO '{OUT}/pilot_artist_recording.parquet' (FORMAT PARQUET);
""")

# TODO (same pattern, restricted to pilot recordings):
#   l_artist_work, l_recording_work, l_work_work, l_recording_recording,
#   l_artist_artist, l_artist_release, l_artist_release_group
print("Done.")
