"""Measure credit coverage for pilot recordings. Run after 02_extract_pilot.py."""
from config import PARQUET_DIR, PROCESSED_DIR, connect, sql_path

P, PROC = sql_path(PARQUET_DIR), sql_path(PROCESSED_DIR)

con = connect()
print(con.execute(f"""
SELECT
  COUNT(*) AS recordings,
  COUNT(*) FILTER (WHERE n_credits > 0) AS with_credits,
  ROUND(100.0 * COUNT(*) FILTER (WHERE n_credits > 0) / COUNT(*), 1) AS pct_with_credits,
  MEDIAN(n_credits) AS median_credits
FROM (
  SELECT pr.recording_id, COUNT(ar.id) AS n_credits
  FROM '{PROC}/pilot_recordings.parquet' pr
  LEFT JOIN '{P}/l_artist_recording.parquet' ar
         ON ar.recording_id = pr.recording_id
  GROUP BY pr.recording_id
)
""").fetchdf())
