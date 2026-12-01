"""Shared paths and settings for the MusicBrainz extraction pipeline.

All scripts import from here, so they can be run from any working directory:

    python data_extraction/02_extract_pilot.py

Data lives in <repo>/data by default. That folder is gitignored. To keep the
data somewhere else (for example outside a synced OneDrive folder), set the
MUSIC_HG_DATA_DIR environment variable to the folder you want to use.
"""
import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("MUSIC_HG_DATA_DIR", REPO_ROOT / "data")).resolve()

DOWNLOADS_DIR = DATA_DIR / "downloads"   # dump archives (.tar.bz2)
RAW_DIR = DATA_DIR / "raw"               # extracted dump: TIMESTAMP, mbdump/, ...
MBDUMP_DIR = RAW_DIR / "mbdump"          # PostgreSQL COPY files, one per table
PARQUET_DIR = DATA_DIR / "parquet"       # selected tables converted to Parquet
PROCESSED_DIR = DATA_DIR / "processed"   # pilot, incidence and label outputs
HYPERGRAPH_DIR = PROCESSED_DIR / "hypergraph"  # base tables with fixed integer IDs
VIEWS_DIR = PROCESSED_DIR / "views"            # one folder per projected artist graph
TEMPORAL_DIR = PROCESSED_DIR / "temporal"      # dated pair/artist tables for snapshots (08)

# Pilot definition (used by 02_extract_pilot.py and 04_build_incidence.py)
YEAR_MIN, YEAR_MAX = 1965, 1989
VARIOUS_ARTISTS = "89ad4ac3-39f7-470e-963a-56509c546377"
# Placeholder artists removed by 04_build_incidence.py (matched on lower-case name)
PLACEHOLDER_NAMES = [
    "various artists", "[unknown]", "[anonymous]", "[traditional]", "[no artist]",
    "[data]", "[dialogue]", "[theatre]", "[disney]", "[special purpose artist]",
]

# Genre labels (05_genre_labels.py). Tags listed in subgenres.csv count as rock;
# a blank subgenre means "rock, but no specific class".
SUBGENRES_FILE = Path(__file__).resolve().parent / "subgenres.csv"
SEED = 42
SPLIT_FRACTIONS = {"train": 0.70, "val": 0.15, "test": 0.15}

# Credit sources (see 04_build_incidence.py). Default for views and loaders:
# main artists and recording-level credits, without album-wide credits.
ALL_SOURCES = ["primary", "detail", "composer", "release", "release_group"]
DEFAULT_SOURCES = ["primary", "detail"]

# DuckDB resources. Override with environment variables on smaller machines.
DUCKDB_MEMORY_LIMIT = os.environ.get("MUSIC_HG_DUCKDB_MEMORY", "22GB")
DUCKDB_THREADS = int(os.environ.get("MUSIC_HG_DUCKDB_THREADS", "12"))


def sql_path(path):
    """Return a path string DuckDB accepts on every OS (forward slashes)."""
    return Path(path).as_posix()


def dump_info():
    """Describe the extracted dump: DUMP_ID if 00_download_dump.py wrote one,
    plus the TIMESTAMP and REPLICATION_SEQUENCE files shipped in the dump."""
    info = {}
    for key, name in [("dump_id", "DUMP_ID"), ("timestamp", "TIMESTAMP"),
                      ("replication_sequence", "REPLICATION_SEQUENCE"),
                      ("schema_sequence", "SCHEMA_SEQUENCE")]:
        path = RAW_DIR / name
        info[key] = path.read_text().strip() if path.exists() else None
    return info


def connect():
    """Open an in-memory DuckDB connection with the project settings."""
    import duckdb

    con = duckdb.connect()
    con.execute(f"SET memory_limit='{DUCKDB_MEMORY_LIMIT}'; SET threads={DUCKDB_THREADS};")
    return con
