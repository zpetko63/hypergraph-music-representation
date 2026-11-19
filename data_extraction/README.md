# MusicBrainz 1970s Credit Network: Pipeline Guide

This folder converts a MusicBrainz PostgreSQL dump into a reproducible 1970s
artist-credit hypergraph with rock subgenre labels, then builds unweighted
artist collaboration graphs ("views") from it.

## Current pipeline

```text
MusicBrainz mirror
    -> 00_download_dump.py       raw dump (core + derived tag/genre tables)
    -> 01_convert_to_parquet.py  selected tables as Parquet
    -> 02_extract_pilot.py       1970s pilot recordings and recording credits
    -> 03_coverage_audit.py      recording-credit coverage statistics
    -> 04_build_incidence.py     recording/album incidence + recording->album map
    -> 05_genre_labels.py        album genre tags, rock flag, subgenre, splits
    -> 06_build_hypergraph.py    base tables with fixed integer IDs (nothing filtered)
    -> 07_build_view.py          named, unweighted artist graphs + manifest
    -> src/hgmusic/load.py       loaders used by notebooks and models
    -> notebooks/01, 02, 03
```

The central representation is a **hypergraph**: each recording (or album) is a
hyperedge whose members are the artists credited on it. The base tables in
`data/processed/hypergraph/` keep every credit with its source and role.
Filtering happens only when a view or loader is built, so nothing is lost.

Scripts can be run from any directory; the commands below assume the repo root.
All paths and settings come from [`config.py`](config.py). Data goes to
`<repo>/data/` (gitignored) unless `MUSIC_HG_DATA_DIR` points somewhere else.

```text
data/
    downloads/   dump archives (.tar.bz2)
    raw/         extracted dump (TIMESTAMP, DUMP_ID, mbdump/)
    parquet/     selected tables as Parquet
    processed/
        pilot_*.parquet, incidence_*.parquet, recording_album.parquet  (02, 04)
        album_labels.parquet                                           (05)
        hypergraph/   artists, albums, recordings, incidence_*, recording_album, manifest  (06)
        views/<name>/ edges, nodes, manifest                                              (07)
```

## Script 0: `00_download_dump.py`

Downloads the latest MusicBrainz full export (or a named one with `--dump`),
checks it against the mirror's SHA256SUMS, and extracts it into `data/raw/`.
The derived dump (tags and genres, needed by script 05) is included unless you
pass `--no-derived`. The dump ID is saved to `data/raw/DUMP_ID`. Add
`--delete-archives` to remove the archives afterwards.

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
- Supporting: `link`, `link_type`, `artist_credit`, `artist_credit_name`, `artist_type`
- Tags and genres (derived dump): `tag`, `genre`, `release_group_tag`, `artist_tag`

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
[anonymous], ...; the list is in `config.py`):

- `data/processed/incidence_recording.parquet`: `recording_id, artist_id, source, role`
- `data/processed/incidence_album.parquet`: `rg_id, artist_id, source, role`
- `data/processed/recording_album.parquet`: `recording_id, rg_id`, which
  studio albums each pilot recording appears on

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

## Script 5: `05_genre_labels.py`

Labels every pilot album from its MusicBrainz genre tags (only tags that are
official MusicBrainz genres, with a positive vote count):

- **Rock flag:** an album is rock when any of its tags is listed in
  [`subgenres.csv`](subgenres.csv). `is_rock` is NULL when an album has no
  genre tags at all.
- **Subgenre classes:** `subgenres.csv` maps tags to 11 rock subgenre classes
  (for example `heavy metal -> hard rock & metal`). Tags with a blank class,
  such as plain `rock` or `classic rock`, count as rock but give no class.
  Edit this file to change the classes; it is the documented definition.
- **Main class:** the class with the most tag votes. All classes are kept in
  `subgenres` for multi-label work (about 29% of labelled albums have several).
- **Fallback:** albums with no genre tags use their main artists' tags
  (`label_source = 'artist'`). These count for the rock scope only.
- **Splits:** train/val/test (70/15/15), stratified by main class and fixed by
  `config.SEED`, assigned only to albums labelled from their own tags. Artist
  fallback labels come from the album's main artists, who are also model
  inputs, so using them as targets would leak the answer.

Output: `data/processed/album_labels.parquet` (`rg_id, genre_tags, label_source,
is_rock, subgenres, subgenre, split`).

```powershell
python data_extraction/05_genre_labels.py
```

On the 2026-10-28 dump: 80,503 albums, 24,243 rock, 18,860 with a subgenre,
16,591 in train/val/test.

## Script 6: `06_build_hypergraph.py`

Writes the base tables with fixed, contiguous integer IDs (ordered by
MusicBrainz numeric ID), shared by every view and loader. Nothing is filtered.

| File | Columns |
|---|---|
| `artists.parquet` | `node_id`, `artist_id`, `mbid`, `name`, `artist_type`, `area_id`, `n_recordings`, `n_albums`, `top_role` |
| `albums.parquet` | `album_idx`, `rg_id`, `mbid`, `title`, `year`, `n_recordings`, plus the label columns from script 05 |
| `recordings.parquet` | `recording_idx`, `recording_id`, `mbid`, `title`, `year`, `n_albums` |
| `incidence_recording.parquet` | `recording_idx`, `node_id`, `source`, `role` |
| `incidence_album.parquet` | `album_idx`, `node_id`, `source`, `role` |
| `recording_album.parquet` | `recording_idx`, `album_idx` |
| `manifest.json` | dump version and row counts |

Recordings and albums have separate incidence tables because a recording can
appear on several albums (for example an album and a single).

```powershell
python data_extraction/06_build_hypergraph.py
```

## Script 7: `07_build_view.py`

Projects the hypergraph into a named, **unweighted** artist graph. Two artists
are linked when they are credited on the same recording, and the edge is kept
when they share at least `--min-albums` distinct in-scope albums (default 2:
"worked together on more than one project"). Track counts are not used as
weights because they mostly reflect album length.

| Option | Default | Meaning |
|---|---|---|
| `--sources` | `primary detail` | Credit types that create co-membership |
| `--rock-only` | off | Keep only recordings on albums with `is_rock = TRUE` |
| `--min-albums` | 2 | Minimum distinct shared albums per edge |
| `--min-degree` | 0 | Iteratively drop edges of artists with fewer neighbours |
| `--name` | built from the options | Output folder under `data/processed/views/` |

Outputs in `data/processed/views/<name>/`:

| File | Contents |
|---|---|
| `edges.parquet` | `u`, `v` (`node_id`, `u < v`), `n_albums`, `n_recordings`, `first_year`, `last_year`, `sources` |
| `nodes.parquet` | `node_id`, `degree` for every artist in scope (degree 0 = credited but no edge) |
| `manifest.json` | options, counts, dump version, git commit |

There is deliberately no `weight` column, so NetworkX algorithms run unweighted
unless you pass `weight="n_albums"` explicitly.

```powershell
# Main view: rock albums, main artists + recording-level credits, 2+ shared albums
python data_extraction/07_build_view.py --rock-only

# Same without the genre filter
python data_extraction/07_build_view.py

# The original network (all credit sources, any shared recording), unweighted
python data_extraction/07_build_view.py --name full_binary --min-albums 1 --sources primary detail release release_group
```

| View | Artists with edges | Edges |
|---|---|---|
| `rock_primary-detail_min2albums` | 6,981 | 39,209 |
| `all_primary-detail_min2albums` | 15,846 | 88,655 |
| `full_binary` | 59,223 | 779,943 |

(2026-10-28 dump.)

## Loading the data: `src/hgmusic/load.py`

Notebooks and models load everything through these functions, so filters are
defined in one place:

```python
import sys; sys.path.insert(0, "src")
from hgmusic import load

load.albums(rock_only=True)                       # albums with labels and splits
load.labels(split="train")                        # album_idx, subgenre, subgenres, split
H = load.hypergraph("album", rock_only=True)      # node_id, album_idx memberships
load.to_hyperedge_index(H)                        # (2, nnz) array for PyG HypergraphConv
G = load.view("rock_primary-detail_min2albums")   # unweighted networkx.Graph
load.view_edge_index("rock_primary-detail_min2albums")  # (2, 2E) array for PyG
```

`hypergraph(level="recording")` gives recording-level hyperedges instead, which
are closer to individual sessions.

## From raw tables to the network

```text
artist_credit_name                             -> primary artist
l_artist_recording + link + link_type          -> detailed recording credits and roles
l_recording_work + l_artist_work + link(_type)  -> composer/writer credits
track -> medium -> release                     -> recording-to-release mapping
l_artist_release                               -> release credits
release -> release_group                       -> recording-to-album mapping
l_artist_release_group                         -> release-group credits
release_group_tag + tag + genre                -> album genre labels
```

## Notebooks

- [`01_data_exploration.ipynb`](../notebooks/01_data_exploration.ipynb): what
  is in the 1970s pilot and how complete its recording credits are.
- [`02_network_exploration.ipynb`](../notebooks/02_network_exploration.ipynb):
  size, components, shared-album distribution, degree and PageRank of one view
  (set `VIEW` at the top).
- [`03_rock_network.ipynb`](../notebooks/03_rock_network.ipynb): what the rock
  filter keeps, subgenre classes and splits, whether connected artists share a
  subgenre (72% of rock-view edges do, against 17% for random pairs), and spot
  checks of known albums.
- [`04_network_detail.ipynb`](../notebooks/04_network_detail.ipynb): a deeper
  look at one view: scope funnel and view comparison, who gets connected,
  edge attributes, clustering and distances, Louvain communities against
  subgenres, bridge figures (betweenness and collaborator subgenre diversity),
  timing, what the pairwise projection loses, and an ego network.

## Recommended workflow

1. Run script 00 to download the dump.
2. Run scripts 01–04 and check the coverage and incidence reports.
3. Run script 05 and review the class counts; edit `subgenres.csv` if needed.
4. Run scripts 06 and 07 (one or more views).
5. Run `python -m pytest tests` to check the outputs.
6. Explore with notebooks 01–03.
7. Compare views (sources, `--min-albums`, rock filter) before drawing conclusions.

## Interpretation cautions

- An edge represents co-credit in the selected data, not proven personal
  collaboration.
- Release and release-group credits are inherited by every associated
  recording; this propagation may be too broad for some research questions.
  They are excluded from the default views for that reason.
- A primary artist on a release with many tracks can create strong edges
  across tracks that the database represents differently from session-level
  credits.
- An album (release group) includes all its editions, so reissues with bonus
  tracks add recordings to the album hyperedge.
- Genre tags are user-contributed and favour well-known albums; about 19% of
  pilot albums have no genre tag at all.
- A missing composer credit does not mean the work has no writer; the
  recording-work or artist-work relationship may simply be missing in
  MusicBrainz.
- MusicBrainz completeness varies by period and genre. Older recordings should
  not be assumed to have complete personnel metadata.
- Keep each source separate when comparing hypotheses.
- `node_id`, `album_idx` and `recording_idx` are fixed for one dump. Use the
  MusicBrainz numeric ID or MBID for identities that last across dumps.
