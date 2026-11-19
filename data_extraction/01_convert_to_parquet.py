"""Convert MusicBrainz dump tables to Parquet with named columns.

Verify column order against CreateTables.sql for your dump version.
Only leading columns are named; the rest keep default names and are ignored.
"""
import os

from config import MBDUMP_DIR, PARQUET_DIR, connect, sql_path

RAW, OUT = sql_path(MBDUMP_DIR), sql_path(PARQUET_DIR)
if not MBDUMP_DIR.exists():
    raise SystemExit(f"Missing {MBDUMP_DIR}. Run 00_download_dump.py first.")
os.makedirs(OUT, exist_ok=True)

con = connect()

TABLES = {
    "artist": ["id", "gid", "name", "sort_name", "begin_year", "begin_month", "begin_day",
               "end_year", "end_month", "end_day", "type", "area", "gender"],
    "recording": ["id", "gid", "name", "artist_credit", "length"],
    "work": ["id", "gid", "name", "type"],
    "release": ["id", "gid", "name", "artist_credit", "release_group", "status"],
    "release_group": ["id", "gid", "name", "artist_credit", "type"],
    "release_group_meta": ["id", "release_count", "first_release_year", "first_release_month", "first_release_day"],
    "release_group_primary_type": ["id", "name"],
    "release_group_secondary_type": ["id", "name"],
    "release_group_secondary_type_join": ["release_group", "secondary_type"],
    "medium": ["id", "release", "position", "format"],
    "track": ["id", "gid", "recording", "medium", "position", "number", "name", "artist_credit"],
    "link": ["id", "link_type", "begin_year", "begin_month", "begin_day",
             "end_year", "end_month", "end_day"],
    "link_type": ["id", "parent", "child_order", "gid", "entity_type0", "entity_type1", "name"],
    "artist_credit": ["id", "name", "artist_count"],
    "artist_credit_name": ["artist_credit", "position", "artist", "name"],
    # Relationship tables: id, link, entity0, entity1, ...
    "l_artist_recording": ["id", "link", "artist_id", "recording_id"],
    "l_artist_work": ["id", "link", "artist_id", "work_id"],
    "l_artist_artist": ["id", "link", "artist0_id", "artist1_id"],
    "l_recording_work": ["id", "link", "recording_id", "work_id"],
    "l_recording_recording": ["id", "link", "recording0_id", "recording1_id"],
    "l_work_work": ["id", "link", "work0_id", "work1_id"],
    "l_artist_release": ["id", "link", "artist_id", "release_id"],
    "l_artist_release_group": ["id", "link", "artist_id", "release_group_id"],
    "artist_type": ["id", "name"],
    # Tags and genres (from the derived dump): used by 05_genre_labels.py
    "tag": ["id", "name", "ref_count"],
    "genre": ["id", "gid", "name"],
    "release_group_tag": ["release_group", "tag", "count"],
    "artist_tag": ["artist", "tag", "count"],
}

for table, cols in TABLES.items():
    if os.path.exists(f"{OUT}/{table}.parquet"):
        print(f"{table}: already converted, skipping")
        continue
    if not os.path.exists(f"{RAW}/{table}"):
        raise SystemExit(f"{table}: missing from {RAW}. Tag and genre tables come from "
                         "the derived dump; rerun 00_download_dump.py without --no-derived.")
    names = ", ".join(f"'{c}'" for c in cols)
    con.execute(f"""
        COPY (SELECT * FROM read_csv('{RAW}/{table}', delim='\t', header=false,
                                     quote='', escape='', nullstr='\\N',
                                     names=[{names}], all_varchar=true))
        TO '{OUT}/{table}.parquet' (FORMAT PARQUET)
    """)
    n = con.execute(f"SELECT count(*) FROM '{OUT}/{table}.parquet'").fetchone()[0]
    print(f"{table}: {n:,} rows")