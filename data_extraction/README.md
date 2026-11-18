# MusicBrainz 1970s Credit Network: Pipeline Guide

This folder converts a MusicBrainz PostgreSQL dump into a reproducible 1970s
artist-credit dataset, then builds and explores a weighted artist collaboration
network.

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

The central representation is an **artist-hypergraph incidence table**
(`recording_id -> artist_id`). Each recording is a hyperedge, with credited
artists as its members. Script 05 projects those memberships into an ordinary
collaboration graph whose edge weight is the number of shared recordings.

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

Tables converted:

- Entities: `artist`, `recording`, `work`, `release`, `release_group`
- Release structure: `track`, `medium`, and the release-group meta/type tables
- Credit relationships: `l_artist_recording`, `l_artist_work`, `l_recording_work`,
  `l_artist_release`, `l_artist_release_group`
- Lineage and membership: `l_recording_recording`, `l_work_work`, `l_artist_artist`
- Supporting: `link`, `link_type`, `artist_credit`, `artist_credit_name`

```powershell
python data_extraction/01_convert_to_parquet.py
```

## Script 2: `02_extract_pilot.py`

Selects release groups first released from 1970 through 1979, while keeping
Album, Single, and EP primary types and excluding Live, Remix, Compilation,
Demo, and DJ-mix secondary types. It maps recordings through:

```text
track -> medium -> release -> release_group
```

A recording can appear on several releases. It is assigned the earliest
qualifying release-group year, giving one row per recording.

Outputs:

- `data/processed/pilot_recordings.parquet`: recordings and their pilot year
- `data/processed/pilot_artist_recording.parquet`: recording-level artist
  credits, roles, and optional credit date windows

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

This checks credit completeness before interpreting the network. It only
audits recording-level relationships (`l_artist_recording`), so read it
together with the primary-artist credits and the expanded sources added by
script 04. Combine it with spot checks of known 1970s releases, because
aggregate coverage can hide missing personnel or uneven role coverage.

## Script 4: `04_build_incidence.py`

Combines primary, detail, composer, release, and release-group credits into
two incidence tables, applying the same pilot-year and release-group filters
to every source and removing placeholder artists (Various Artists, [unknown],
[anonymous], ...):

- `data/processed/incidence_recording.parquet`: `recording_id, artist_id, source, role`
- `data/processed/incidence_album.parquet`: `rg_id, artist_id, source, role`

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

The script also prints hyperedge sizes (distinct artists per recording or
album) under several source sets.

```powershell
python data_extraction/04_build_incidence.py
```

## Script 5: `05_build_network.py`

Deduplicates selected artist-hyperedge memberships and projects them into an
undirected, weighted simple graph:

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
# Require two shared recordings for every collaboration edge.
python data_extraction/05_build_network.py --min-weight 2

# Also remove artists with fewer than three graph neighbors.
python data_extraction/05_build_network.py --min-weight 2 --min-degree 3
```

Outputs in `data/processed/`:

| Output | Contents |
|---|---|
| `network_nodes.parquet` / `.csv` | Artists, MusicBrainz identifiers, names, and degree fields |
| `network_edges.parquet` / `.csv` | Artist pairs and shared-recording edge weights |
| `network_recording_incidence.parquet` / `.csv` | The selected artist-recording memberships |
| `network_credit_summary.parquet` / `.csv` | Credit counts by source and role |
| `artist_collaboration_network.gpickle` | Pickled weighted NetworkX graph |

The default run on the 2026-10-28 dump produced 59,223 nodes, 779,943 edges,
and 2,110,381 selected credit memberships. Exact numbers depend on the dump,
the incidence table, and the selected filters. Compare different source
definitions through separate runs rather than merging them.

## From raw tables to the network

```text
artist_credit_name                             -> primary artist
l_artist_recording + link + link_type          -> detailed recording credits and roles
l_recording_work + l_artist_work + link(_type)  -> composer/writer credits
track -> medium -> release                     -> recording-to-release mapping
l_artist_release                               -> release credits
release -> release_group                       -> recording-to-release-group mapping
l_artist_release_group                         -> release-group credits
```

Script 04 combines these paths into artist-hyperedge membership; script 05
deduplicates artist-recording pairs and counts pair co-membership.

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
loads script 05's node, edge, incidence, and summary exports and the pickled
graph, then inspects:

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
9. Compare source definitions, edge thresholds, and degree filters.

## Interpretation cautions

- An edge represents co-credit in the selected data, not proven personal
  collaboration.
- Release and release-group credits are inherited by every associated
  recording; this propagation may be too broad for some research questions.
- A primary artist on a release with many tracks can create strong edges
  across tracks that the database represents differently from session-level
  credits.
- A missing composer credit does not mean the work has no writer; the
  recording-work or artist-work relationship may simply be missing in
  MusicBrainz.
- MusicBrainz completeness varies by period and genre. Older recordings should
  not be assumed to have complete personnel metadata.
- Keep each source separate when comparing hypotheses.
- Node IDs are specific to one export. Use the MusicBrainz numeric ID or MBID
  for stable artist identities.
