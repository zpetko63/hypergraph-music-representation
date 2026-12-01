# MusicBrainz Credit Network (1965-1989): Pipeline Guide

This folder converts a MusicBrainz PostgreSQL dump into a reproducible
artist-credit hypergraph with rock subgenre labels, then builds unweighted
artist collaboration graphs ("views") from it.

## Current pipeline

```text
MusicBrainz mirror
    -> 00_download_dump.py       raw dump (core + derived tag/genre tables)
    -> 01_convert_to_parquet.py  selected tables as Parquet
    -> 02_extract_pilot.py       pilot recordings (YEAR_MIN-YEAR_MAX) and their credits
    -> 03_coverage_audit.py      recording-credit coverage statistics
    -> 04_build_incidence.py     recording/album incidence + recording->album map
    -> 05_genre_labels.py        album genre tags, rock flag, subgenre, splits
    -> 06_build_hypergraph.py    base tables with fixed integer IDs (nothing filtered)
    -> 07_build_view.py          named, unweighted artist graphs + manifest
    -> 08_build_snapshots.py     dated pair tables for yearly snapshot networks
    -> 09_build_dynamic_gdvs.py  dynamic GDVs per cutoff year (dynamic_graphlets/ counter)
    -> src/hgmusic/load.py       loaders used by notebooks and models
    -> src/hgmusic/temporal.py   snapshots, activity networks, repeated-collaboration task
    -> src/hgmusic/clustering.py temporal clustering: scenes, eras, tracking, roles
    -> notebooks/01-06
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
        temporal/<name>/ pair_albums, artist_albums, albums, manifest                    (08)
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

Selects release groups first released from `YEAR_MIN` through `YEAR_MAX`
(1965-1989 by default: the 1970s plus five buffer years on each side, so
snapshot networks have history before 1970 and labels after 1979), while keeping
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
script 04. Combine it with spot checks of well-known releases, because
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
  `subgenres` for multi-label work (about 24% of labelled albums have several).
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

On the 2026-10-28 dump (1965-1989): 241,366 albums, 76,065 rock, 58,916 with a
subgenre, 50,355 in train/val/test. (1970-1979 only: 80,503 albums, 24,243 rock.)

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
| `rock_primary-detail_min2albums` | 18,715 | 135,240 |
| `all_primary-detail_min2albums` | 41,824 | 293,486 |
| `full_binary` | 141,887 | 2,115,383 |

(2026-10-28 dump, 1965-1989. For 1970-1979 only, the rock view had 6,981 artists
with edges and 39,209 edges.)

## Script 8: `08_build_snapshots.py`

Keeps every (artist pair, album) co-credit with the album's year, using the same
rule as script 07 (both credited on the same recording of the album). From it,
`src/hgmusic/temporal.py` rebuilds the network at the end of any year: snapshot
G_t links a pair once they share 2+ albums released up to year t. With the same
options, the pairs with 2+ albums in total are exactly the matching view's edges.

| Option | Default | Meaning |
|---|---|---|
| `--sources` | `primary detail` | Credit types that create co-membership |
| `--rock-only` | off | Keep only recordings on albums with `is_rock = TRUE` |
| `--name` | built from the options | Output folder under `data/processed/temporal/` |

Outputs in `data/processed/temporal/<name>/`:

| File | Contents |
|---|---|
| `pair_albums.parquet` | `u`, `v` (`u < v`), `album_idx`, `year` |
| `artist_albums.parquet` | `node_id`, `album_idx`, `year` |
| `albums.parquet` | `album_idx`, `year`, `n_artists` |
| `manifest.json` | options, years, counts, dump version, git commit |

```powershell
python data_extraction/08_build_snapshots.py --rock-only    # -> temporal/rock_primary-detail
```

**Prediction task** (`temporal.repeat_task`): at year t the candidates are pairs
that have shared exactly one album (a first collaboration); the label is 1 if
they share another within the next `horizon` years. Features
(`temporal.pair_features`) use albums up to t only: common neighbours, Jaccard,
Adamic-Adar, resource allocation, preferential attachment and degrees in G_t and
in the co-credit graph, shortest path in G_t (capped at 4), pair history, and
each artist's activity. Extra node features such as temporal GDVs plug in through
`node_features`. On the 1965-1989 rock scope with horizon 1 there are
2.6k-299k candidates per year (they accumulate), 1-4% positive from 1968 on
(more in the first, history-poor years), covering 27-64% (usually 40-55%) of
each year's new edges; the rest meet and repeat within the same year.

**Activity networks** (`temporal.activity_edges` / `activity_graph`): unlike the
cumulative snapshots, these link the artists who worked together *in* a year or a
window of years (`window=3` covers t-2 .. t), optionally limited to the main rock
network's artists (`temporal.network_artists()`). Edge weight is the number of
shared albums (`weight="albums"`), a size-discounted version (`"size"`) or none.
`activity_graph` returns an igraph graph with each artist's `node_id` as vertex
attribute `id`. These are the input for temporal clustering.

## Script 9: `09_build_dynamic_gdvs.py`

Computes dynamic graphlet degree vectors (dynamic GDVs, also called temporal
GDVs) with the research counter in `dynamic_graphlets/`
(`src/count_tmp_graphlets.cpp`). The counter's code is not modified. The
translation and parsing live in `src/hgmusic/dgdv.py`.

- **Snapshots** (accumulating): an edge is a pair with 2+ shared albums. It
  appears in the snapshot where the pair reaches 2 albums and stays in every
  later snapshot. Each snapshot covers `--window` years.
- **One GDV table per cutoff year t**: the snapshots end at t (`[t-w+1, t]`,
  `[t-2w+1, t-w]`, … back to 1965; the oldest bin may be shorter), so the
  last snapshot is exactly G_t and the GDVs use albums up to t only.
- **Counter input**: one file per snapshot with a `u<TAB>v` line per edge;
  the file order gives the time. Every line is an *event*. Events chain into a
  graphlet when they touch and come 1..`delta_t` snapshots apart, so edges in
  the same snapshot never chain.
- **Build**: the counter is compiled on first use into
  `dynamic_graphlets/build/` (single-threaded; the OpenMP build has unguarded
  shared maps). The shipped binary is Linux-only. `compat/gnu_getopt.h` is
  force-included at compile time: it adds the missing `<unistd.h>` and makes
  macOS `getopt` skip the positional arguments like GNU `getopt`. Without it,
  `-g`/`-t` are silently ignored.

| Option | Default | Meaning |
|---|---|---|
| `--window` | 1 | Years per snapshot |
| `--k` / `--n` | 3 / 3 | Max events / nodes per graphlet (needs `vector_files/orbits_<k>_<n>.txt`) |
| `--delta-t` | 1 | Max gap between consecutive events, in snapshots |
| `--min-albums` | 2 | Shared albums that make an edge |
| `--causal` | off | Causal graphlets (counter `-t`): extend only with edges that are new, i.e. not present in the previous `delta_t` snapshots |
| `--years` | all | Cutoff years |
| `--jobs` | 1 | Cutoff years counted in parallel |
| `--force` / `--keep-raw` | off | Recompute stored years / keep snapshot files and raw output |

Outputs in `data/processed/temporal/<name>/dgdv/w<window>_k<k>_n<n>_dt<dt>_m<min_albums>[_causal]/`:
`gdv_<t>.parquet` (`node_id` × orbit counts; artists without an edge by t are
not listed) and `manifest.json` (options, orbit list, per-year snapshots, events,
runtime, compile command, counter checksum). Years that are already stored are
skipped.

```powershell
python data_extraction/09_build_dynamic_gdvs.py --window 3 --jobs 3
```

Load with `T.dynamic_gdvs(t, window=3)`, or plug into the prediction features:
`T.dataset(years, node_features=lambda t: T.dynamic_gdvs(t, window=3))`.
With k=3, n=3 and 1-year snapshots, the 1989 cutoff has about 1.25M events.
Counting time grows roughly in line with the event count (1975: 149k events,
about 30 s; 1980: 376k events, about 100 s, 0.7 GB).

## Temporal clustering: `src/hgmusic/clustering.py`

Used by notebook 06. A partition is a pandas Series `node_id -> community`.

```python
from hgmusic import temporal, clustering as cl

T = temporal.load()
A = temporal.network_artists()
years = T.activity_years(window=3)
G = cl.year_graphs(T, years, window=3, artists=A)          # {year: igraph.Graph}
P = cl.cluster_years(T, years, window=3, graphs=G)         # {year: partition}, Louvain
S = cl.year_similarity(P)                                  # year x year AMI
eras = cl.find_eras(S, n_eras=5)                           # year -> era (contiguous)
```

| Function | What it does |
|---|---|
| `cluster_graph`, `cluster_years` | Walktrap, Louvain, Infomap or Leiden on one graph / every year |
| `temporal_leiden` | multilayer modularity over all years at once (Mucha et al. 2010), each artist's copies in consecutive years coupled with `interslice_weight` |
| `rewired`, `year_graphs(null=True)` | degree-preserving randomized networks (null model) |
| `partition_similarity`, `year_similarity` | AMI (default), NMI or ARI on the artists present in both partitions |
| `find_eras`, `era_segments`, `era_quality` | exact optimal split of the years into contiguous eras of at least `min_length` years, and how well each number of eras fits |
| `track_communities` | Jaccard matching of communities between two partitions, with continue / split / merge / birth / death events |
| `artist_subgenres`, `label_communities` | each artist's main subgenre; hypergeometric enrichment of subgenres per community with Benjamini-Hochberg q values |
| `artist_roles` | within-community z-score, participation coefficient P and Guimera-Amaral role (provincial, connector or kinless hub; peripheral, connector, kinless non-hub) |

On the 3-year rock windows Louvain and Leiden take about 1 s for all years,
Walktrap and Infomap 20-30 s, and `temporal_leiden` about 40 s.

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
  is in the pilot and how complete its recording credits are.
- [`02_network_exploration.ipynb`](../notebooks/02_network_exploration.ipynb):
  size, components, shared-album distribution, degree and PageRank of one view
  (set `VIEW` at the top).
- [`03_rock_network.ipynb`](../notebooks/03_rock_network.ipynb): what the rock
  filter keeps, subgenre classes and splits, whether connected artists share a
  subgenre (72% of rock-view edges do, against 22% for random pairs), and spot
  checks of known albums.
- [`04_network_detail.ipynb`](../notebooks/04_network_detail.ipynb): a deeper
  look at one view: scope funnel and view comparison, who gets connected,
  edge attributes, clustering and distances, Louvain communities against
  subgenres, bridge figures (betweenness and collaborator subgenre diversity),
  timing, what the pairwise projection loses, and an ego network.
- [`05_link_prediction_baselines.ipynb`](../notebooks/05_link_prediction_baselines.ipynb):
  the repeated-collaboration task year by year, time-based splits, heuristic
  scores, logistic regression and gradient boosting by feature group, feature
  importance, and the node-feature hook for temporal GDVs.
- [`06_temporal_clustering.ipynb`](../notebooks/06_temporal_clustering.ipynb):
  activity networks per 3-year window; four community-detection methods against
  randomized networks; how fast scene structure drifts; five data-placed eras;
  scene maps, subgenre composition and scene flows between eras (also saved as
  `notebooks/figures/06_scene_flows.html`); subgenre enrichment per scene;
  provincial, connector and kinless hubs per era; and robustness checks (seeds,
  Leiden, temporal Leiden). Settings (`WINDOW`, `METHOD`, `N_ERAS`, `MIN_SCENE`) are
  in the first code cell.

## Recommended workflow

1. Run script 00 to download the dump.
2. Run scripts 01–04 and check the coverage and incidence reports.
3. Run script 05 and review the class counts; edit `subgenres.csv` if needed.
4. Run scripts 06 and 07 (one or more views), and 08 for snapshots.
5. Run `python -m pytest tests` to check the outputs.
6. Explore with notebooks 01–06.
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
- Genre tags are user-contributed and favour well-known albums; about 20% of
  pilot albums have no genre tag at all.
- Reissue work is credited on the original recordings (for example remixes made
  decades later), so some artists appear active years before they were. This
  matters most for the temporal analyses.
- A missing composer credit does not mean the work has no writer; the
  recording-work or artist-work relationship may simply be missing in
  MusicBrainz.
- MusicBrainz completeness varies by period and genre. Older recordings should
  not be assumed to have complete personnel metadata.
- Keep each source separate when comparing hypotheses.
- `node_id`, `album_idx` and `recording_idx` are fixed for one dump. Use the
  MusicBrainz numeric ID or MBID for identities that last across dumps.
