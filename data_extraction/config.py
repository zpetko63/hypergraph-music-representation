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
PROCESSED_DIR = DATA_DIR / "processed"   # pilot, incidence and network outputs

# Pilot definition (used by 02_extract_pilot.py and 04_build_incidence.py)
YEAR_MIN, YEAR_MAX = 1970, 1979
VARIOUS_ARTISTS = "89ad4ac3-39f7-470e-963a-56509c546377"

# DuckDB resources. Override with environment variables on smaller machines.
DUCKDB_MEMORY_LIMIT = os.environ.get("MUSIC_HG_DUCKDB_MEMORY", "22GB")
DUCKDB_THREADS = int(os.environ.get("MUSIC_HG_DUCKDB_THREADS", "12"))


def sql_path(path):
    """Return a path string DuckDB accepts on every OS (forward slashes)."""
    return Path(path).as_posix()


def connect():
    """Open an in-memory DuckDB connection with the project settings."""
    import duckdb

    con = duckdb.connect()
    con.execute(f"SET memory_limit='{DUCKDB_MEMORY_LIMIT}'; SET threads={DUCKDB_THREADS};")
    return con
