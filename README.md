# Rock Music Credits Hypergraph, 1965-1989 (`hypergraph-music-representation`)

## Overview
This repository contains a graph and hypergraph learning framework built on `PyTorch Geometric` to model rock recording sessions from MusicBrainz. The data covers albums first released 1965-1989: the 1970s are the focus, and the five years on each side give the yearly snapshot networks history before 1970 and outcomes after 1979.

**Current work:**

- **Link prediction (midterm update):** predict *successful* collaborations, i.e. pairs of artists who work together on a second album, from yearly snapshot networks (`src/hgmusic/temporal.py`, notebook 05).
- **Temporal clustering:** how collaboration scenes change from 1965 to 1989 and which artists bridge them (`src/hgmusic/clustering.py`, notebook 06). See [Temporal clustering](#temporal-clustering) below.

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
│   └── README.md       # Step-by-step guide to scripts 00-08
├── src/hgmusic/        # load.py: loaders; temporal.py: yearly snapshots, activity networks,
│                       # link-prediction task; clustering.py: temporal clustering
├── notebooks/          # 01 pilot data, 02 network view, 03 rock network and labels, 04 network in detail,
│                       # 05 link-prediction baselines, 06 temporal clustering
│   └── figures/        # Interactive figures saved by the notebooks (e.g. 06_scene_flows.html)
├── tests/              # Pipeline output checks (skipped if data is missing) and synthetic tests
│                       # of the clustering code (always run)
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
python data_extraction/08_build_snapshots.py --rock-only    # dated pairs for yearly snapshots

python -m pytest tests
```

Then open the notebooks in `notebooks/` (notebook 06 takes about 5 minutes to run). Scripts can be run from any directory.

**Data model.** The base hypergraph (`data/processed/hypergraph/`) keeps every credit with fixed integer IDs. Filtered, unweighted artist graphs are built from it as named views (`data/processed/views/<name>/`), each with a manifest of the options that produced it. The default view keeps rock albums only and links artists who share 2+ albums through main-artist or recording-level credits.

Settings, via environment variables:

| Variable | Default | Purpose |
|---|---|---|
| `MUSIC_HG_DATA_DIR` | `<repo>/data` | Where data is downloaded and written (useful to keep it outside a synced folder) |
| `MUSIC_HG_DUCKDB_MEMORY` | `22GB` | DuckDB memory limit |
| `MUSIC_HG_DUCKDB_THREADS` | `12` | DuckDB threads |

**Dump version.** MusicBrainz only keeps the latest few full exports online, so a fresh run downloads the newest dump and counts will differ slightly from earlier results. The downloaded dump ID is written to `data/raw/DUMP_ID`. Results in the notebooks so far come from the dump dated 2026-10-28 (replication sequence 190070, schema 31).

**Time window.** `YEAR_MIN`/`YEAR_MAX` in `data_extraction/config.py` set the years (1965-1989 since 2026-11-30: the 1970s plus five buffer years on each side, so yearly snapshots have history before 1970 and labels after 1979). All notebooks were re-run on 1965-1989 on 2026-11-30. The earlier 1970-1979 outputs are kept in `data/processed_1970-1979/` (swap that folder back in as `data/processed/` to use them); git history has the notebooks as they were on that data.

See [`data_extraction/README.md`](data_extraction/README.md) for what each script does and its outputs.

## Temporal clustering

Notebook 06 asks how the collaboration scenes of rock changed from 1965 to 1989 and who held them together. Everything installs with pip (`python-igraph`, `leidenalg`, `infomap`, `plotly`).

- **Networks over time:** one *activity network* per 3-year window (`temporal.activity_graph`): artists linked if credited on the same recording of an album released in that window. Not cumulative, so inactive artists drop out.
- **Scenes:** communities in each window (Louvain by default; Walktrap, Infomap and Leiden for comparison), checked against degree-preserving randomized networks.
- **Eras:** windows are compared by the similarity of their scenes (adjusted mutual information), and the timeline is split into contiguous eras by exact optimal segmentation. Only the number of eras is chosen (5); their boundaries come from the data. Temporal Leiden (multilayer modularity) serves as an independent check.
- **Per era:** scenes are tracked between eras (birth, death, merge, split), labelled by hypergeometric subgenre enrichment, and artists are classified as provincial, connector or kinless hubs (Guimera & Amaral 2005).

Headline results (dump of 2026-10-28):

- Scene structure is strong (modularity 0.78 vs 0.31 randomized) and drifts gradually: scene similarity is 0.66 one year apart and 0.35 five years apart.
- The data places five eras at 1965-70, 1971-74, 1975-79, 1980-84 and 1985-89; other random seeds and temporal Leiden give identical boundaries. Since the drift is gradual, the number of eras is a choice of resolution.
- Scenes follow music history (rock and roll around Elvis Presley, a Nashville scene, punk around producer John Leckie, separate German, Japanese and Israeli scenes), and the bridges between scenes are mostly producers, engineers and session musicians. Paul McCartney and David Bowie are hubs in all five eras.

## Roadmap

Possible next extensions to the MusicBrainz pilot:

- Compare US and UK coverage.
- Test artist communities by recording, album, release, or decade.
- Distinguish performer, producer, songwriter, and instrumental roles.
- Add band membership (`l_artist_artist`) without expanding group credits into all members by default.
- Add lineage edges from `l_recording_recording` and `l_work_work`.
- Add secondary MusicBrainz data such as genres or country.
- Build role-specific and multi-layer networks.
- Export the retained graph to a graph-learning framework (PyTorch Geometric).
- Add Discogs credits if MusicBrainz coverage is not sufficient.
- Exclude reissue credits (roles such as `mix`, `remixer`) from the temporal analyses: they attach later work, e.g. 2010s remixes, to original recordings.
- Use the temporal-clustering results (same scene in the current era, connector hubs) as features for link prediction.
