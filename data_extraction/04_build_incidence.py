"""Build incidence tables (who is credited on what) for the pilot (YEAR_MIN-YEAR_MAX).

Run after 01_convert_to_parquet.py and 02_extract_pilot.py have finished:

    python data_extraction/04_build_incidence.py

Outputs (data/processed/):
  incidence_recording.parquet : recording_id, artist_id, source, role
  incidence_album.parquet     : rg_id, artist_id, source, role
  recording_album.parquet     : recording_id, rg_id (which studio albums each
                                pilot recording appears on)

`source` records where each credit came from, so you can filter to a stricter
definition later (for example only 'primary' and 'detail'):
  primary        main artist(s) from the artist credit
  detail         recording-level credits (l_artist_recording, from script 02)
  composer       writers/composers of the work(s) a recording performs
  release        credits attached to a release that contains the recording
  release_group  credits attached to the album (release group)

Notes
- IDs are kept as text, like every other table in the pipeline. Cast to int
  when you build contiguous node indices for PyG.
- Album-level tables pool credits per release group. A recording that appears
  on both an album and a single contributes its credits to both.
- Release-level credits belong to the whole release, so at recording level they
  apply to every track on it. That is why they carry their own `source` label.
- Placeholder artists (Various Artists, [unknown], [anonymous], ...) are removed.
"""
import os
import time

from config import (PARQUET_DIR, PLACEHOLDER_NAMES, PROCESSED_DIR, VARIOUS_ARTISTS, YEAR_MAX,
                    YEAR_MIN, connect, sql_path)

P = sql_path(PARQUET_DIR)
PROC = sql_path(PROCESSED_DIR)

os.makedirs(PROC, exist_ok=True)
con = connect()
con.execute("SET preserve_insertion_order=false;")

t0 = time.time()


def step(msg):
    print(f"[{time.time() - t0:6.1f}s] {msg}", flush=True)


# ---------------------------------------------------------------- inputs
for t in ["artist", "recording", "release", "release_group", "release_group_meta",
          "release_group_primary_type", "release_group_secondary_type",
          "release_group_secondary_type_join", "medium", "track", "link", "link_type",
          "artist_credit_name", "l_artist_work", "l_recording_work",
          "l_artist_release", "l_artist_release_group"]:
    con.execute(f"CREATE VIEW {t} AS SELECT * FROM '{P}/{t}.parquet'")

con.execute(f"CREATE VIEW pilot AS SELECT recording_id FROM '{PROC}/pilot_recordings.parquet'")
con.execute(f"CREATE VIEW detail AS SELECT * FROM '{PROC}/pilot_artist_recording.parquet'")

# Same studio filter as 02_extract_pilot.py
con.execute(f"""
CREATE VIEW studio_rgs AS
SELECT rg.id AS rg_id
FROM release_group rg
JOIN release_group_meta m USING (id)
JOIN release_group_primary_type pt ON pt.id = rg.type
WHERE CAST(m.first_release_year AS INT) BETWEEN {YEAR_MIN} AND {YEAR_MAX}
  AND pt.name IN ('Album', 'Single', 'EP')
  AND NOT EXISTS (
      SELECT 1
      FROM release_group_secondary_type_join j
      JOIN release_group_secondary_type st ON st.id = j.secondary_type
      WHERE j.release_group = rg.id
        AND st.name IN ('Live', 'Remix', 'Compilation', 'Demo', 'DJ-mix')
  );
""")

con.execute("""
CREATE VIEW link_roles AS
SELECT l.id AS link_id, lt.name AS role
FROM link l JOIN link_type lt ON lt.id = l.link_type
""")

# ---------------------------------------------------------------- placeholders
names_sql = ", ".join(f"'{n}'" for n in PLACEHOLDER_NAMES)
con.execute(f"""
CREATE TABLE bad_artists AS
SELECT id FROM artist
WHERE gid = '{VARIOUS_ARTISTS}' OR lower(name) IN ({names_sql})
""")
n_bad = con.execute("SELECT COUNT(*) FROM bad_artists").fetchone()[0]
step(f"{n_bad:,} placeholder artist records will be dropped")

# ---------------------------------------------------------------- recording -> release map
step("Mapping pilot recordings to studio releases (track -> medium -> release)")
con.execute("""
CREATE TABLE rec_release AS
SELECT DISTINCT t.recording AS recording_id, r.id AS release_id, r.release_group AS rg_id
FROM track t
JOIN pilot p ON p.recording_id = t.recording
JOIN medium md ON md.id = t.medium
JOIN release r ON r.id = md.release
JOIN studio_rgs s ON s.rg_id = r.release_group
""")
n_pilot = con.execute("SELECT COUNT(*) FROM pilot").fetchone()[0]
n_mapped = con.execute("SELECT COUNT(DISTINCT recording_id) FROM rec_release").fetchone()[0]
step(f"{n_mapped:,} of {n_pilot:,} pilot recordings mapped to a studio release")
if n_mapped < 0.99 * n_pilot:
    print("  WARNING: many pilot recordings did not map. Check that 02_extract_pilot.py "
          "was run on the same data.")
con.execute(f"""COPY (SELECT DISTINCT recording_id, rg_id FROM rec_release)
                TO '{PROC}/recording_album.parquet' (FORMAT PARQUET)""")

# ---------------------------------------------------------------- recording-level credits
step("Collecting primary, detail and composer credits")
con.execute("""
CREATE TABLE rec_credits AS
SELECT DISTINCT p.recording_id, acn.artist AS artist_id,
       'primary' AS source, 'primary artist' AS role
FROM pilot p
JOIN recording r ON r.id = p.recording_id
JOIN artist_credit_name acn ON acn.artist_credit = r.artist_credit
UNION
SELECT DISTINCT recording_id, artist_id, 'detail', role
FROM detail
UNION
SELECT DISTINCT lrw.recording_id, law.artist_id, 'composer', lr.role
FROM pilot p
JOIN l_recording_work lrw ON lrw.recording_id = p.recording_id
JOIN l_artist_work law ON law.work_id = lrw.work_id
JOIN link_roles lr ON lr.link_id = law.link
""")

step("Building recording-level incidence (adds release and release-group credits)")
con.execute("""
CREATE TABLE incidence_recording AS
SELECT recording_id, artist_id, source, role FROM rec_credits
UNION
SELECT rr.recording_id, ar.artist_id, 'release', lr.role
FROM rec_release rr
JOIN l_artist_release ar ON ar.release_id = rr.release_id
JOIN link_roles lr ON lr.link_id = ar.link
UNION
SELECT rr.recording_id, ag.artist_id, 'release_group', lr.role
FROM rec_release rr
JOIN l_artist_release_group ag ON ag.release_group_id = rr.rg_id
JOIN link_roles lr ON lr.link_id = ag.link
""")

# ---------------------------------------------------------------- album-level credits
step("Building album-level incidence")
con.execute("""
CREATE TABLE incidence_album AS
SELECT rr.rg_id AS rg_id, c.artist_id, c.source, c.role
FROM rec_credits c
JOIN (SELECT DISTINCT recording_id, rg_id FROM rec_release) rr
  ON rr.recording_id = c.recording_id
UNION
SELECT s.rg_id, ar.artist_id, 'release', lr.role
FROM l_artist_release ar
JOIN release r ON r.id = ar.release_id
JOIN studio_rgs s ON s.rg_id = r.release_group
JOIN link_roles lr ON lr.link_id = ar.link
UNION
SELECT s.rg_id, ag.artist_id, 'release_group', lr.role
FROM l_artist_release_group ag
JOIN studio_rgs s ON s.rg_id = ag.release_group_id
JOIN link_roles lr ON lr.link_id = ag.link
UNION
SELECT s.rg_id, acn.artist, 'primary', 'primary artist'
FROM studio_rgs s
JOIN release_group rg ON rg.id = s.rg_id
JOIN artist_credit_name acn ON acn.artist_credit = rg.artist_credit
""")

# ---------------------------------------------------------------- clean and save
for tbl in ["incidence_recording", "incidence_album"]:
    before = con.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
    con.execute(f"DELETE FROM {tbl} WHERE artist_id IN (SELECT id FROM bad_artists)")
    con.execute(f"DELETE FROM {tbl} WHERE artist_id IS NULL")
    after = con.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
    step(f"{tbl}: {after:,} rows ({before - after:,} placeholder or null credits removed)")
    con.execute(f"COPY {tbl} TO '{PROC}/{tbl}.parquet' (FORMAT PARQUET)")

# ---------------------------------------------------------------- report
print("\nRows and distinct artists by source")
print(f"{'level':<10}{'source':<15}{'rows':>12}{'artists':>10}")
for tbl, level in [("incidence_recording", "recording"), ("incidence_album", "album")]:
    for src, rows, artists in con.execute(f"""
        SELECT source, COUNT(*), COUNT(DISTINCT artist_id)
        FROM {tbl} GROUP BY source ORDER BY 2 DESC"""
    ).fetchall():
        print(f"{level:<10}{src:<15}{rows:>12,}{artists:>10,}")


def size_report(label, base_sql, key, table, sources=None):
    cond = ""
    if sources:
        cond = " AND i.source IN (" + ", ".join(f"'{s}'" for s in sources) + ")"
    row = con.execute(f"""
        WITH sizes AS (
            SELECT b.{key} AS k, COUNT(DISTINCT i.artist_id) AS n
            FROM ({base_sql}) b
            LEFT JOIN {table} i ON i.{key} = b.{key}{cond}
            GROUP BY b.{key})
        SELECT COUNT(*),
               COUNT(*) FILTER (WHERE n >= 2),
               ROUND(100.0 * COUNT(*) FILTER (WHERE n >= 2) / COUNT(*), 1),
               MEDIAN(n), MAX(n)
        FROM sizes""").fetchone()
    print(f"{label:<46}{row[0]:>10,}{row[1]:>10,}{row[2]:>8}%{row[3]:>8}{row[4]:>8}")


print("\nHyperedge sizes (distinct artists per hyperedge)")
print(f"{'definition':<46}{'edges':>10}{'size>=2':>10}{'%':>9}{'median':>8}{'max':>8}")
rec_base, alb_base = "SELECT recording_id FROM pilot", "SELECT rg_id FROM studio_rgs"
for label, srcs in [("primary + detail", ["primary", "detail"]),
                    ("primary + detail + composer", ["primary", "detail", "composer"]),
                    ("all sources", None)]:
    size_report(f"recording: {label}", rec_base, "recording_id", "incidence_recording", srcs)
for label, srcs in [("primary + detail", ["primary", "detail"]),
                    ("primary + detail + composer", ["primary", "detail", "composer"]),
                    ("all sources", None)]:
    size_report(f"album: {label}", alb_base, "rg_id", "incidence_album", srcs)

step("Done.")