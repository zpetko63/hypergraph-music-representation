# MusicBrainz 1970s Credit Network: Project Guide

This folder converts a MusicBrainz PostgreSQL dump into a reproducible 1970s
artist-credit dataset, then builds and explores a weighted artist collaboration
network. The expanded project version is also maintained in
[`docs/musicbrainz_plan.md`](../docs/musicbrainz_plan.md).

## Current pipeline

```text
MusicBrainz mirror
    -> 00_download_dump.py
    -> raw MusicBrainz dump
    -> 01_convert_to_parquet.py
    -> selected normalized Parquet tables
    -> 02_extract_pilot.py
    -> 1970s pilot recordings and recording credits
    -> 03_coverage_audit.py
    -> recording-credit coverage statistics
    -> 04_build_incidence.py
    -> recording and album artist-incidence tables
    -> 05_build_network.py
    -> NetworkX graph and node/edge/incidence exports
    -> notebooks/01_data_exploration.ipynb
    -> notebooks/02_network_exploration.ipynb
```

Each recording can be viewed as a hyperedge, with credited artists as its
members. Script 05 projects those memberships into an ordinary collaboration
graph whose edge weight is the number of shared recordings.

Scripts can be run from any directory; the commands below assume the repo root.
All paths come from [`config.py`](config.py). Data goes to `<repo>/data/`
(gitignored) unless `MUSIC_HG_DATA_DIR` points somewhere else.

```text
data/
    downloads/   dump archives (.tar.bz2)
    raw/         extracted dump (TIMESTAMP, DUMP_ID, mbdump/)
    parquet/     selected tables as Parquet
    processed/   pilot, incidence and network outputs
```

## Script 0: `00_download_dump.py`

Downloads the latest MusicBrainz full export (or a named one with `--dump`),
checks it against the mirror's SHA256SUMS, and extracts it into `data/raw/`.
The dump ID is saved to `data/raw/DUMP_ID`. Add `--derived` for the tag and
genre tables, and `--delete-archives` to remove the archives afterwards.

```powershell
python data_extraction/00_download_dump.py
```

## Script 1: `01_convert_to_parquet.py`

Reads selected PostgreSQL COPY tables from `data/raw/mbdump/`, applies known column
names, and converts them to Parquet under `data/parquet/`.

MusicBrainz dump rows are tab-separated, contain no header, and use `\N` for
nulls. The column names and order must match the dump version represented by
the files. Existing outputs are skipped, so remove an old table's Parquet file
before changing its schema or converting a different dump version.

```powershell
python data_extraction/01_convert_to_parquet.py
```

## Script 2: `02_extract_pilot.py`

Selects release groups first released from 1970 through 1979, while keeping
Album, Single, and EP primary types and excluding selected secondary types.
It maps recordings through:

```text
track -> medium -> release -> release_group
```

Outputs:

- `data/processed/pilot_recordings.parquet`
- `data/processed/pilot_artist_recording.parquet`

```powershell
python data_extraction/02_extract_pilot.py
```

Change `YEAR_MIN` and `YEAR_MAX` in `config.py` to reuse the pipeline for
another period; scripts 02 and 04 both read them from there.

## Script 3: `03_coverage_audit.py`

Measures pilot recordings with and without recording-level relationship
credits, credit totals, and median credit counts.

```powershell
python data_extraction/03_coverage_audit.py
```

This checks credit completeness before interpreting the network. It should be
combined with spot checks of known 1970s releases because aggregate coverage
can hide incomplete or uneven artist-level metadata.

## Script 4: `04_build_incidence.py`

Combines primary, detail, composer, release, and release-group credits into:

- `data/processed/incidence_recording.parquet`
- `data/processed/incidence_album.parquet`

The recording incidence table has rows shaped as:

```text
recording_id, artist_id, source, role
```

| Source | Meaning |
|---|---|
| `primary` | Main artist credit from the recording or release group |
| `detail` | Recording relationship credit from `l_artist_recording` |
| `composer` | Writer/composer linked through recording-work and artist-work relationships |
| `release` | Artist-release credit propagated to recordings on the release |
| `release_group` | Artist-release-group credit propagated to recordings in the group |

Composer and performer credits are separate because they answer different
questions. Release-level credits are propagated to each recording on the
release, so an inherited credit should be retained with `source='release'`.

```powershell
python data_extraction/04_build_incidence.py
```

## Script 5: `05_build_network.py`

Deduplicates selected artist-hyperedge memberships and projects them into
weighted artist collaboration edges:

```text
artist A + artist B on the same recording
    -> collaboration edge A-B
    -> weight increases by one for each shared recording
```

The default source selection is:

```text
primary + detail + release + release_group
```

```powershell
python data_extraction/05_build_network.py
```

Include composers when studying combined writer-performer participation:

```powershell
python data_extraction/05_build_network.py --sources primary detail release release_group composer
```

Filter weak edges and low-degree artists:

```powershell
python data_extraction/05_build_network.py --min-weight 2 --min-degree 3
```

Exports:

- `data/processed/network_nodes.parquet` and `.csv`
- `data/processed/network_edges.parquet` and `.csv`
- `data/processed/network_recording_incidence.parquet` and `.csv`
- `data/processed/network_credit_summary.parquet` and `.csv`
- `data/processed/artist_collaboration_network.gpickle`

The current default run produced approximately 59,223 nodes, 779,943 edges,
and 2,110,381 selected credit memberships. Exact numbers depend on the dump
and incidence table.

## Notebook 1: Pilot exploration

[`notebooks/01_data_exploration.ipynb`](../notebooks/01_data_exploration.ipynb)
loads the pilot recordings and detail credits to examine:

- Recording counts by year
- Number of recordings and distinct credited artists
- Recording-credit and role distributions
- Primary relationship paths and basic data quality

It answers the question: **what is present in the 1970s pilot and how complete
is its recording credit coverage?**

## Notebook 2: Network exploration

[`notebooks/02_network_exploration.ipynb`](../notebooks/02_network_exploration.ipynb)
loads script 05's node, edge, incidence, and summary exports, then inspects:

- Credit-source totals
- Nodes, edges, density, and connected components
- Edge-weight distributions
- Degree distributions
- Highly connected artists
- Weighted PageRank in the largest component
- A small visualization of repeated collaborations

It answers: **what does the artist collaboration network look like, and how
are shared credit relationships distributed?**

Run scripts 00 through 05 before opening notebook 02.

## Recommended workflow

1. Run script 00 to download the dump.
2. Run script 01 and verify expected Parquet tables.
3. Run script 02 and inspect pilot recordings.
4. Run script 03 and record coverage results.
5. Run script 04 and inspect incidence counts by source.
6. Run script 05 with the default source selection.
7. Run notebook 01 to explore the pilot.
8. Run notebook 02 to explore the network.

## Interpretation cautions

- An edge represents co-credit in the selected data, not proven personal
  collaboration.
- Release and release-group credits are inherited by every associated
  recording; this propagation may be too broad for some research questions.
- Composer coverage depends on complete recording-work and artist-work
  relationships.
- MusicBrainz metadata can be incomplete for older recordings.
- Keep each source separate when comparing hypotheses.
- Stable artist identities should use the MusicBrainz numeric ID or MBID rather
  than exported integer node IDs.
