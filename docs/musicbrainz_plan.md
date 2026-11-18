# MusicBrainz 1970s Credit Network: Project Guide

This project converts the MusicBrainz PostgreSQL dump into a reproducible
1970s artist-credit dataset, then builds and explores a weighted artist
collaboration network.

## Current pipeline at a glance

```text
MusicBrainz dump
    -> 01_convert_to_parquet.py
    -> raw normalized Parquet tables
    -> 02_extract_pilot.py
    -> 1970s pilot recordings and recording credits
    -> 03_coverage_audit.py
    -> coverage checks
    -> 04_build_incidence.py
    -> recording- and album-level artist incidence tables
    -> 05_build_network.py
    -> NetworkX graph, node table, edge table, and incidence table
    -> notebooks/01_data_exploration.ipynb
    -> notebooks/02_network_exploration.ipynb
```

The central representation is an **artist-hypergraph incidence table**:

```text
recording_id -> artist_id
```

Each recording is a hyperedge. Every artist credited on that recording is a
member of that hyperedge. Script 05 projects this incidence data into an
ordinary artist collaboration graph:

```text
artist A -- artist B
```

An edge weight is the number of recordings on which A and B appear in the
same selected credit set.

Scripts read all paths from `data_extraction/config.py`, so they can be run
from any directory. The commands below assume the repo root.

## Directory layout

```text
data_extraction/
    config.py
    00_download_dump.py
    01_convert_to_parquet.py
    02_extract_pilot.py
    03_coverage_audit.py
    04_build_incidence.py
    05_build_network.py

data/                (gitignored, created by the scripts)
    downloads/
    raw/mbdump/
    parquet/
    processed/

notebooks/
    01_data_exploration.ipynb
    02_network_exploration.ipynb
```

- `data/raw/mbdump/` contains extracted PostgreSQL COPY tables from the dump.
- `data/parquet/` contains normalized, queryable copies of selected tables.
- `data/processed/` contains pilot and graph-ready outputs.
- The notebooks inspect the processed data without modifying it.

## Environment setup

The project currently uses:

- Python 3.10 or newer
- DuckDB for dump conversion, SQL joins, and Parquet exports
- pandas and PyArrow for tabular data access
- NetworkX for graph construction and exploratory analysis
- Matplotlib for notebook plots

Install Python packages as needed:

```powershell
python -m pip install -r requirements.txt
```

The project may later use PyTorch Geometric or another graph-learning library
for model experiments. These libraries are not needed to run the first five
scripts or the two notebooks.

## 1. `01_convert_to_parquet.py`

Purpose:

- Read selected MusicBrainz PostgreSQL dump tables.
- Apply the known MusicBrainz column names.
- Convert the tab-separated dump files to Parquet.
- Store the resulting files in `data/parquet/`.

Important implementation details:

- MusicBrainz dump rows are tab-separated, have no header, and use `\N` for
  null values.
- Column order matters. It must match the version of MusicBrainz that produced
  the dump.
- Existing Parquet files are skipped, so delete a table's output when changing
  its conversion schema or using a different dump version.

The current conversion includes core entities, release structure, relationship
tables, artist credits, and relationship role types:

- Entity tables: `artist`, `recording`, `work`, `release`, and `release_group`
- Release structure: `track`, `medium`, and release-group metadata/type tables
- Credit relationships: artist-recording, artist-work, recording-work,
  artist-release, and artist-release-group
- Relationship lineage and membership tables: recording-recording, work-work,
  and artist-artist
- Supporting tables: `link`, `link_type`, `artist_credit`, and
  `artist_credit_name`

Run:

```powershell
python data_extraction/01_convert_to_parquet.py
```

## 2. `02_extract_pilot.py`

Purpose:

- Select pilot release groups first released between 1970 and 1979.
- Keep studio-oriented Album, Single, and EP release groups.
- Exclude selected secondary types such as Live, Remix, Compilation, Demo, and
  DJ-mix.
- Map recordings to qualifying release groups.
- Extract recording-level artist relationship credits.

The recording path is:

```text
recording
    <- track
    <- medium
    <- release
    <- release_group
```

A recording may occur on multiple releases. Script 02 assigns its earliest
qualifying release-group year and stores one row per recording-year pair.

Outputs in `data/processed/`:

- `pilot_recordings.parquet`: recordings and their pilot year
- `pilot_artist_recording.parquet`: recording-level artist credits, roles, and
  optional credit date windows

Run:

```powershell
python data_extraction/02_extract_pilot.py
```

Change `YEAR_MIN` and `YEAR_MAX` in this script to construct a different time
window. Keep the same boundaries synchronized with `04_build_incidence.py`.

## 3. `03_coverage_audit.py`

Purpose:

- Measure how many pilot recordings have relationship credits.
- Measure how many recordings have no relationship credits.
- Report credit-count statistics.

Run:

```powershell
python data_extraction/03_coverage_audit.py
```

This script asks whether the pilot has enough explicit detail to support
network claims. Coverage should also be spot-checked against known albums,
because aggregate percentages alone do not reveal missing personnel or uneven
role coverage.

Script 03 currently audits recording-level relationships. Its result should be
interpreted together with primary artist credits and the expanded credit
sources created by script 04.

## 4. `04_build_incidence.py`

Purpose:

- Combine several types of MusicBrainz credit into two incidence tables.
- Preserve the origin of each credit with a `source` label.
- Remove placeholder artists such as "Various Artists".
- Apply the same pilot-year and release-group filters to each credit source.

Outputs:

- `data/processed/incidence_recording.parquet`
- `data/processed/incidence_album.parquet`

The recording table has one row for each artist credited on a hyperedge:

```text
recording_id, artist_id, source, role
```

The album table has:

```text
rg_id, artist_id, source, role
```

Credit sources are:

| Source | Meaning |
|---|---|
| `primary` | Main artist credit on a recording or release group |
| `detail` | Recording-level relationship credits from `l_artist_recording` |
| `composer` | Artist-work links for works associated with a recording |
| `release` | Artist-release credits propagated to each recording on that release |
| `release_group` | Artist-release-group credits propagated to recordings in that release group |

Keeping sources separate is important:

- Performer and songwriter networks answer different research questions.
- Release-level credits apply to every track on a release and may differ from
  individual recording credits.
- Composers may not be performers, so they are not included in the default
  collaboration network.

The script also reports hyperedge sizes, meaning the number of distinct
artists associated with each recording or album under several source sets.
Run:

```powershell
python data_extraction/04_build_incidence.py
```

## 5. `05_build_network.py`

Purpose:

- Load the recording incidence table.
- Choose one or more credit sources.
- Deduplicate artist-recording memberships.
- Project shared-recording memberships into weighted artist-artist edges.
- Export NetworkX and notebook-ready node, edge, and incidence tables.

The default command uses:

```text
primary + detail + release + release_group
```

Composers are excluded by default:

```powershell
python data_extraction/05_build_network.py
```

Include composers explicitly:

```powershell
python data_extraction/05_build_network.py --sources primary detail release release_group composer
```

Optional filters:

```powershell
# Require two shared recordings for every collaboration edge.
python data_extraction/05_build_network.py --min-weight 2

# Also remove artists with fewer than three graph neighbors.
python data_extraction/05_build_network.py --min-weight 2 --min-degree 3
```

Outputs in `data/processed/`:

| Output | Contents |
|---|---|
| `network_nodes.parquet`, `network_nodes.csv` | Artists, MusicBrainz identifiers, names, and graph-degree fields |
| `network_edges.parquet`, `network_edges.csv` | Artist pairs and shared-recording edge weights |
| `network_recording_incidence.parquet`, `.csv` | The selected artist-recording memberships |
| `network_credit_summary.parquet`, `.csv` | Credit counts by source and role |
| `artist_collaboration_network.gpickle` | Serialized weighted NetworkX graph |

The current default run produces approximately:

- 59,223 nodes
- 779,943 edges
- 2,110,381 selected artist-credit memberships

Exact values depend on the dump, incidence script output, and selected filters.

## From raw data to the network

The following joins connect the raw data into the graph:

```text
artist_credit_name
    -> primary artist

l_artist_recording + link + link_type
    -> detailed recording credits and roles

l_recording_work + l_artist_work + link + link_type
    -> composer/writer credits

track -> medium -> release
    -> recording-to-release mapping

l_artist_release
    -> release credits

release -> release_group
    -> recording-to-release-group mapping

l_artist_release_group
    -> release-group credits
```

Script 04 combines these paths into artist-hyperedge membership. Script 05
deduplicates artist-recording pairs and counts pair co-membership:

```text
artist A + artist B in the same recording
    -> edge weight +1
```

This produces an undirected, weighted simple graph. Multiple source
definitions should be compared through separate runs rather than silently
merging them.

## Notebook 01: Pilot data exploration

[`01_data_exploration.ipynb`](../notebooks/01_data_exploration.ipynb) is the
first exploratory pass over the 1970s data.

Its main purposes are to:

- Load the pilot recordings and artist-recording credits.
- Check the number of selected recordings and artists.
- Display recordings by year.
- Inspect roles and credit distributions.
- Check which pilot recordings have more detailed relationship credits.
- Sanity-check that release, primary-artist, and relationship joins make sense.

It answers a preliminary data-quality question: **what data is in the pilot,
and how complete is it?**

## Notebook 02: Preliminary network exploration

[`02_network_exploration.ipynb`](../notebooks/02_network_exploration.ipynb)
loads the exports from script 05 and provides a simple network overview:

- Loads the node, edge, incidence, and credit-summary tables.
- Restores the NetworkX graph from its pickle file.
- Summarizes credit-source counts.
- Reports nodes, edges, density, components, and the largest component.
- Displays collaboration-weight distributions.
- Lists highly connected artists and weighted PageRank results.
- Draws a small visualization containing stronger repeated collaborations.

It answers the next data-quality and interpretation question: **what does the
artist collaboration network look like?**

The notebook should be run after script 05 has successfully exported all of
its processed files.

## Recommended first analysis sequence

1. Download and extract the matching MusicBrainz core dump.
2. Run script 01 and verify table row counts.
3. Run script 02 and inspect the pilot output.
4. Run script 03 and note recording-credit coverage.
5. Run script 04 and inspect counts by `source`.
6. Run script 05 with the default source filter.
7. Run notebook 01 for pilot-data exploration.
8. Run notebook 02 for network exploration.
9. Compare source definitions, edge thresholds, and degree filters.

## Interpretation cautions

- A graph edge is evidence of co-credit, not necessarily direct personal
  collaboration.
- Release-level and release-group credits are inherited by constituent
  recordings; verify whether this propagation is appropriate for the research
  question.
- A primary artist on a release with many tracks may create strong edges across
  tracks that the database represents differently from session-level credits.
- Composer credit absence does not mean the work has no writer; it may mean the
  recording-work or artist-work relationship is missing in MusicBrainz.
- MusicBrainz completeness varies by period and genre. Older recordings should
  not be assumed to have complete personnel metadata.
- Numeric node identifiers used by the scripts are specific to an export;
  stable identities such as MBID or MusicBrainz numeric ID should be retained.

## Possible next extensions

- Compare 1970s US and UK coverage.
- Test artist communities by recording, album, release, or decade.
- Distinguish performer, producer, songwriter, and instrumental roles.
- Add band membership without expanding group credits into all members by
  default.
- Add lineage edges from `l_recording_recording` and `l_work_work`.
- Add secondary MusicBrainz data such as genres or country.
- Build role-specific and multi-layer networks.
- Export the retained graph to a graph-learning framework.
- Add Discogs credits if MusicBrainz coverage is not sufficient.
