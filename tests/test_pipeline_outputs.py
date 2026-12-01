"""Consistency checks on the pipeline outputs.

    python -m pytest tests

The tests read data/processed (or MUSIC_HG_DATA_DIR) and are skipped when the
pipeline has not been run, so they also pass on a fresh clone.
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "data_extraction"))
sys.path.insert(0, str(REPO / "src"))
import config  # noqa: E402
from hgmusic import load  # noqa: E402

pytestmark = pytest.mark.skipif(
    not (config.HYPERGRAPH_DIR / "manifest.json").exists(),
    reason="pipeline outputs not built (run data_extraction/00-07)",
)


@pytest.fixture(scope="module")
def tables():
    return {name: pd.read_parquet(config.HYPERGRAPH_DIR / f"{name}.parquet")
            for name in ["artists", "albums", "recordings", "incidence_recording",
                         "incidence_album", "recording_album"]}


# ---------------------------------------------------------------- subgenres.csv
def test_subgenre_file_is_clean():
    mapping = pd.read_csv(config.SUBGENRES_FILE, dtype=str)
    assert list(mapping.columns) == ["tag", "subgenre"]
    assert not mapping["tag"].duplicated().any(), "tag listed twice in subgenres.csv"
    genres = pd.read_parquet(config.PARQUET_DIR / "genre.parquet")["name"].str.lower()
    unknown = set(mapping["tag"].str.lower()) - set(genres)
    assert not unknown, f"not MusicBrainz genres: {sorted(unknown)}"


# ---------------------------------------------------------------- base tables
@pytest.mark.parametrize("table, key", [("artists", "node_id"), ("albums", "album_idx"),
                                        ("recordings", "recording_idx")])
def test_ids_are_contiguous(tables, table, key):
    ids = tables[table][key].to_numpy()
    assert np.array_equal(np.sort(ids), np.arange(len(ids)))


def test_incidence_references_valid_ids(tables):
    n_art, n_alb, n_rec = (len(tables[t]) for t in ["artists", "albums", "recordings"])
    for name, key, n in [("incidence_recording", "recording_idx", n_rec),
                         ("incidence_album", "album_idx", n_alb)]:
        inc = tables[name]
        assert inc["node_id"].between(0, n_art - 1).all()
        assert inc[key].between(0, n - 1).all()
        assert inc["source"].isin(config.ALL_SOURCES).all()
    ra = tables["recording_album"]
    assert ra["recording_idx"].between(0, n_rec - 1).all()
    assert ra["album_idx"].between(0, n_alb - 1).all()


def test_no_placeholder_artists(tables):
    artists = tables["artists"]
    assert not artists["name"].str.lower().isin(config.PLACEHOLDER_NAMES).any()
    assert not (artists["mbid"] == config.VARIOUS_ARTISTS).any()


# ---------------------------------------------------------------- labels
def test_splits_use_album_labels_only(tables):
    albums = tables["albums"]
    split = albums[albums["split"].notna()]
    assert set(split["split"]) == {"train", "val", "test"}
    assert (split["label_source"] == "album").all()
    assert split["subgenre"].notna().all()
    assert (split["is_rock"] == True).all()  # noqa: E712
    share = split["split"].value_counts(normalize=True)
    for name, fraction in config.SPLIT_FRACTIONS.items():
        assert abs(share[name] - fraction) < 0.01


def test_main_subgenre_is_first_class(tables):
    albums = tables["albums"].dropna(subset=["subgenre"])
    assert (albums["subgenres"].map(lambda s: s[0]) == albums["subgenre"]).all()


# ---------------------------------------------------------------- views
VIEWS = load.available_views()


@pytest.mark.skipif(not VIEWS, reason="no views built (run 07_build_view.py)")
@pytest.mark.parametrize("name", VIEWS)
def test_view_edges_are_valid(name):
    edges, nodes = load.view_edges(name), load.view_nodes(name)
    options = load.manifest(name)["options"]
    assert "weight" not in edges.columns
    assert (edges["u"] < edges["v"]).all()
    assert not edges.duplicated(["u", "v"]).any()
    assert (edges["n_albums"] >= options["min_albums"]).all()
    assert set(edges["u"]) | set(edges["v"]) <= set(nodes["node_id"])
    degree = pd.concat([edges["u"], edges["v"]]).value_counts()
    nodes = nodes.set_index("node_id")["degree"]
    assert (nodes.reindex(degree.index) == degree).all()
    assert (nodes.drop(degree.index) == 0).all()


@pytest.mark.skipif(not VIEWS, reason="no views built (run 07_build_view.py)")
@pytest.mark.parametrize("name", VIEWS)
def test_view_edges_match_incidence(name, tables):
    """Recompute shared albums for a sample of edges from the base tables."""
    edges = load.view_edges(name)
    options = load.manifest(name)["options"]
    sample = edges.sample(min(50, len(edges)), random_state=0)

    inc = tables["incidence_recording"]
    inc = inc[inc["source"].isin(options["sources"])]
    ra = tables["recording_album"]
    if options["rock_only"]:
        albums = tables["albums"]
        ra = ra[ra["album_idx"].isin(albums.loc[albums["is_rock"] == True, "album_idx"])]  # noqa: E712
    inc = inc[inc["recording_idx"].isin(ra["recording_idx"])]

    for edge in sample.itertuples():
        recs_u = set(inc.loc[inc["node_id"] == edge.u, "recording_idx"])
        recs_v = set(inc.loc[inc["node_id"] == edge.v, "recording_idx"])
        shared = recs_u & recs_v
        assert len(shared) == edge.n_recordings
        assert ra.loc[ra["recording_idx"].isin(shared), "album_idx"].nunique() == edge.n_albums


# ---------------------------------------------------------------- temporal (08)
from hgmusic import temporal  # noqa: E402

TEMPORAL = temporal.available()


@pytest.mark.skipif(not TEMPORAL, reason="no temporal tables (run 08_build_snapshots.py)")
@pytest.mark.parametrize("name", TEMPORAL)
def test_temporal_final_snapshot_matches_view(name):
    """With matching options, the last snapshot equals the view built by 07."""
    T = temporal.load(name)
    opts = T.manifest["options"]
    matches = [v for v in VIEWS if load.manifest(v)["options"] ==
               {**opts, "min_albums": temporal.MIN_ALBUMS, "min_degree": 0}]
    if not matches:
        pytest.skip("no view with the same options")
    final = T.snapshot_edges(T.year_max)
    view = load.view_edges(matches[0])
    merged = final.merge(view, on=["u", "v"], suffixes=("", "_view"))
    assert len(final) == len(view) == len(merged)
    assert (merged["n_albums"] == merged["n_albums_view"]).all()


@pytest.mark.skipif(not TEMPORAL, reason="no temporal tables (run 08_build_snapshots.py)")
def test_repeat_task_labels_and_features():
    T = temporal.load(TEMPORAL[0])
    t = T.year_max - 2
    pairs = T.repeat_task(t, horizon=1)
    state = T.pair_state(t).set_index(["u", "v"])["n_albums"]
    later = T.pair_state(t + 1).set_index(["u", "v"])["n_albums"]
    idx = pd.MultiIndex.from_frame(pairs[["u", "v"]])
    assert (state.reindex(idx) == 1).all(), "candidates must share exactly one album"
    assert ((later.reindex(idx) >= 2).astype(int).to_numpy() == pairs["label"].to_numpy()).all()

    sample = pairs.sample(min(2000, len(pairs)), random_state=0)
    X = T.pair_features(t, sample)
    X_swapped = T.pair_features(t, sample.rename(columns={"u": "v", "v": "u"}))
    pd.testing.assert_frame_equal(X, X_swapped)          # order of u, v does not matter
    assert (X["G_dist"] >= 2).all()                      # candidates are not yet edges
    assert X.notna().all().all()
    with pytest.raises(ValueError):
        T.repeat_task(T.year_max, horizon=1)
    with pytest.raises(ValueError):
        temporal.time_split([t - 1, t], t, horizon=1)


@pytest.mark.skipif(not TEMPORAL, reason="no temporal tables (run 08_build_snapshots.py)")
def test_activity_snapshots_add_up():
    """Yearly activity snapshots partition the dated pair-album table."""
    T = temporal.load(TEMPORAL[0])
    years = T.activity_years(window=1)
    assert years == list(range(T.year_min, T.year_max + 1))
    total = sum(T.activity_edges(y)["n_albums"].sum() for y in years)
    assert total == len(T.pair_albums)

    y = years[len(years) // 2]
    one = T.activity_edges(y)
    three = T.activity_edges(y, window=3)
    assert set(map(tuple, one[["u", "v"]].values)) <= set(map(tuple, three[["u", "v"]].values))
    assert (one["u"] < one["v"]).all()
    assert (T.activity_edges(y, weight="size")["weight"] <= one["n_albums"].values).all()
    assert (T.activity_edges(y, weight=None)["weight"] == 1).all()

    keep = set(one["u"].head(200))
    sub = T.activity_edges(y, artists=keep)
    assert set(sub["u"]) | set(sub["v"]) <= keep


@pytest.mark.skipif(not TEMPORAL, reason="no temporal tables (run 08_build_snapshots.py)")
def test_activity_graph_matches_edges():
    T = temporal.load(TEMPORAL[0])
    y = T.year_min + 10
    e = T.activity_edges(y, window=2)
    g = T.activity_graph(y, window=2)
    assert g.ecount() == len(e)
    assert g.vcount() == len(set(e["u"]) | set(e["v"]))
    ids = g.vs["id"]
    pairs = {tuple(sorted((ids[a], ids[b]))) for a, b in g.get_edgelist()}
    assert pairs == set(map(tuple, e[["u", "v"]].values))
