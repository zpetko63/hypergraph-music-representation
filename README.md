# 1970s Rock Music Credits Hypergraph (`hypergraph-music-representation`)

## Overview
This repository contains a graph and hypergraph learning framework built on `PyTorch Geometric` to model 1970s US/UK rock recording sessions.

Instead of reducing multi-person recording sessions into pairwise cliques, this project models track-level credit lists from MusicBrainz and Discogs as hyperedges over credited musicians, producers, and songwriters. The platform provides a modular data pipeline and experimental scaffold for graph-based machine learning across four primary applications:

- **Session-Structure Analysis**: Characterizing session size, role mix, and ensemble reuse by genre, label, and year.
- **Collaborator Prediction**: Ranking missing musicians and roles from partial recording credit lists.
- **Scene Discovery**: Grouping artists into scenes using hypergraph clustering and community detection.
- **Bridge-Figure Identification**: Detecting key cross-scene bridging musicians and comparing against historical accounts.

## Repository layout

```text
├── data_extraction/    # MusicBrainz pipeline: download -> Parquet -> pilot -> incidence -> labels -> hypergraph -> views
│   ├── config.py       # Shared paths and settings (data location, years, sources, seed, DuckDB limits)
│   ├── subgenres.csv   # Rock genre tags -> subgenre classes (edit to change the classes)
│   └── README.md       # Step-by-step guide to scripts 00-07
├── src/hgmusic/        # Loaders for the hypergraph, labels and graph views (models will go here)
├── notebooks/          # 01 pilot data, 02 network view, 03 rock network and labels, 04 network in detail
├── tests/              # Consistency checks on the pipeline outputs (skipped if data is missing)
├── docs/               # Project proposal
├── data/               # NOT in git: dumps, Parquet tables and processed outputs (created by the pipeline)
└── requirements.txt
```

Planned, not yet implemented: models in `src/` (Clique GCN/Node2Vec, Bipartite GraphSAGE, HGNN, HNHN/AllSet with PyTorch Geometric), Discogs ingestion, and `checkpoints/`.

## Reproducing the data

The data is not stored in this repository; everything under `data/` is rebuilt from a public MusicBrainz dump. You need roughly 75 GB of free disk space and a machine with plenty of RAM (DuckDB is set to 22 GB by default).

```powershell
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt

python data_extraction/00_download_dump.py     # ~7.5 GB download, ~27 GB extracted
python data_extraction/01_convert_to_parquet.py
python data_extraction/02_extract_pilot.py
python data_extraction/03_coverage_audit.py
python data_extraction/04_build_incidence.py
python data_extraction/05_genre_labels.py
python data_extraction/06_build_hypergraph.py
python data_extraction/07_build_view.py --rock-only    # main view; see the guide for others

python -m pytest tests
```

Then open the notebooks in `notebooks/`. Scripts can be run from any directory.

**Data model.** The base hypergraph (`data/processed/hypergraph/`) keeps every credit with fixed integer IDs. Filtered, unweighted artist graphs are built from it as named views (`data/processed/views/<name>/`), each with a manifest of the options that produced it. The default view keeps rock albums only and links artists who share 2+ albums through main-artist or recording-level credits.

Settings, via environment variables:

| Variable | Default | Purpose |
|---|---|---|
| `MUSIC_HG_DATA_DIR` | `<repo>/data` | Where data is downloaded and written (useful to keep it outside a synced folder) |
| `MUSIC_HG_DUCKDB_MEMORY` | `22GB` | DuckDB memory limit |
| `MUSIC_HG_DUCKDB_THREADS` | `12` | DuckDB threads |

**Dump version.** MusicBrainz only keeps the latest few full exports online, so a fresh run downloads the newest dump and counts will differ slightly from earlier results. The downloaded dump ID is written to `data/raw/DUMP_ID`. Results in the notebooks so far come from the dump dated 2026-10-28 (replication sequence 190070, schema 31).

See [`data_extraction/README.md`](data_extraction/README.md) for what each script does and its outputs.

## Roadmap

Possible next extensions to the MusicBrainz pilot:

- Compare 1970s US and UK coverage.
- Test artist communities by recording, album, release, or decade.
- Distinguish performer, producer, songwriter, and instrumental roles.
- Add band membership (`l_artist_artist`) without expanding group credits into all members by default.
- Add lineage edges from `l_recording_recording` and `l_work_work`.
- Add secondary MusicBrainz data such as genres or country.
- Build role-specific and multi-layer networks.
- Export the retained graph to a graph-learning framework (PyTorch Geometric).
- Add Discogs credits if MusicBrainz coverage is not sufficient.
