"""Tests for src/hgmusic/clustering.py on synthetic networks (no pipeline data needed).

    python -m pytest tests
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

igraph = pytest.importorskip("igraph")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from hgmusic import clustering as cl  # noqa: E402


def sbm_graph(blocks, p_in=0.3, p_out=0.005, seed=0):
    """igraph graph from a planted partition: blocks = list of node-id lists."""
    rng = np.random.default_rng(seed)
    ids = [n for b in blocks for n in b]
    block_of = {n: i for i, b in enumerate(blocks) for n in b}
    edges = [(i, j) for i in range(len(ids)) for j in range(i + 1, len(ids))
             if rng.random() < (p_in if block_of[ids[i]] == block_of[ids[j]] else p_out)]
    g = igraph.Graph(n=len(ids), edges=edges)
    g.vs["id"] = ids
    g.es["weight"] = [1.0] * g.ecount()
    return g


def blocks_from(perm, n_blocks):
    return [list(perm[i::n_blocks]) for i in range(n_blocks)]


# ---------------------------------------------------------------- eras
def block_similarity(lengths, inside=0.8, outside=0.2):
    years = list(range(2000, 2000 + sum(lengths)))
    era = np.repeat(np.arange(len(lengths)), lengths)
    s = np.where(era[:, None] == era[None, :], inside, outside).astype(float)
    np.fill_diagonal(s, 1)
    return pd.DataFrame(s, index=years, columns=years)


def test_find_eras_recovers_blocks():
    s = block_similarity([4, 6, 5])
    eras = cl.find_eras(s, 3)
    assert cl.era_segments(eras) == [(2000, 2003), (2004, 2009), (2010, 2014)]
    assert list(eras) == sorted(eras)                       # contiguous, in time order


def test_find_eras_min_length_and_limits():
    s = block_similarity([1, 7, 7])                          # a one-year "era" at the start
    segs = cl.era_segments(cl.find_eras(s, 3, min_length=3))
    assert all(e - b + 1 >= 3 for b, e in segs)
    assert segs[0][0] == 2000 and segs[-1][1] == 2014       # every year covered
    with pytest.raises(ValueError):
        cl.find_eras(s, 6, min_length=3)                     # 6 x 3 > 15 years
    assert cl.find_eras(s, 1).nunique() == 1


def test_era_quality_gap_positive_on_blocks():
    q = cl.era_quality(block_similarity([5, 5, 5]), max_eras=4)
    assert q["gap"].idxmax() == 3 or q.loc[3, "gap"] >= q["gap"].max() - 1e-9


# ---------------------------------------------------------------- planted change
def test_planted_change_is_found():
    """Years 0-5 share one community structure, years 6-11 another."""
    n, k = 160, 4
    rng = np.random.default_rng(1)
    before, after = rng.permutation(n), rng.permutation(n)
    graphs = {}
    for y in range(12):
        perm = before if y < 6 else after
        graphs[y] = sbm_graph(blocks_from(perm, k), seed=100 + y)
    parts = {y: cl.cluster_graph(g, "louvain") for y, g in graphs.items()}
    s = cl.year_similarity(parts)
    assert cl.era_segments(cl.find_eras(s, 2)) == [(0, 5), (6, 11)]
    assert np.diag(s.values, 1)[5] < 0.2 < np.diag(s.values, 1)[:5].min()


def test_rewired_keeps_degrees_and_weights():
    g = sbm_graph(blocks_from(np.arange(100), 4))
    g.es["weight"] = list(np.arange(g.ecount(), dtype=float))
    h = cl.rewired(g, seed=3)
    assert sorted(h.degree()) == sorted(g.degree())
    assert sorted(h.es["weight"]) == sorted(g.es["weight"])
    assert set(h.get_edgelist()) != set(g.get_edgelist())


# ---------------------------------------------------------------- partitions
def test_methods_recover_planted_blocks():
    blocks = blocks_from(np.arange(120), 3)
    g = sbm_graph(blocks, p_in=0.4, p_out=0.005)
    truth = pd.Series({n: i for i, b in enumerate(blocks) for n in b})
    for m in cl.METHODS:
        p = cl.cluster_graph(g, m)
        assert cl.partition_similarity(p, truth) > 0.9, m
        assert cl.modularity(g, p) > 0.5, m


def test_partition_similarity_edges():
    a = pd.Series([0, 0, 1, 1] * 5, index=range(20))
    assert cl.partition_similarity(a, a) == pytest.approx(1.0)
    b = pd.Series([0] * 20, index=range(100, 120))
    assert np.isnan(cl.partition_similarity(a, b))           # no shared artists


def test_temporal_leiden_keeps_ids_across_years():
    g = sbm_graph(blocks_from(np.arange(90), 3), p_in=0.4)
    parts = cl.temporal_leiden({1: g, 2: g.copy()}, interslice_weight=1.0)
    assert (parts[1] == parts[2].reindex(parts[1].index)).all()


# ---------------------------------------------------------------- tracking
def test_track_communities_events():
    a = pd.Series({**{i: 0 for i in range(0, 10)},           # continues as 10
                   **{i: 1 for i in range(10, 20)},           # splits into 11 and 12
                   **{i: 2 for i in range(20, 25)},           # merges with 3 into 13
                   **{i: 3 for i in range(25, 30)},
                   **{i: 4 for i in range(30, 40)}})          # dies (members leave)
    b = pd.Series({**{i: 10 for i in range(0, 10)},
                   **{i: 11 for i in range(10, 15)},
                   **{i: 12 for i in range(15, 20)},
                   **{i: 13 for i in range(20, 30)},
                   **{i: 14 for i in range(30, 35)},          # mixed with newcomers...
                   **{i: 15 for i in range(35, 40)},
                   **{i: 16 for i in range(100, 110)}})       # born (new artists only)
    b.loc[30:39] = [14, 15] * 5                               # ...so 4 splits weakly
    matches, events = cl.track_communities(a, b, min_jaccard=0.3, min_size=5)
    ev = {(r.side, r.community): r.event for r in events.itertuples()}
    assert ev[("a", 0)] == "continue"
    assert ev[("a", 1)] == "split"
    assert ev[("b", 13)] == "merge"
    # 16 has no artists in a, so it is not tracked (only shared artists count)
    assert ("b", 16) not in ev


# ---------------------------------------------------------------- labels and roles
def test_label_communities_finds_planted_enrichment():
    part = pd.Series([0] * 50 + [1] * 50, index=range(100))
    labels = pd.Series(["punk"] * 45 + ["folk"] * 5 + ["folk"] * 45 + ["punk"] * 5,
                       index=range(100))
    res = cl.label_communities(part, labels, min_size=10)
    top = res.sort_values("q").groupby("community").head(1).set_index("community")["label"]
    assert top[0] == "punk" and top[1] == "folk"
    assert (res["q"] >= res["p"]).all() and (res["fold"] > 1).all()


def test_benjamini_hochberg_matches_definition():
    p = np.array([0.01, 0.04, 0.03, 0.2])
    q = cl._benjamini_hochberg(p)
    # sorted p 0.01, 0.03, 0.04, 0.2 -> p * 4 / rank = 0.04, 0.06, 0.0533, 0.2,
    # then running minimum from the largest p down
    assert np.allclose(q, [0.04, 0.16 / 3, 0.16 / 3, 0.2])


def test_artist_roles_bridge_is_connector():
    # two groups joined through one artist who works with everyone in both
    blocks = [list(range(0, 30)), list(range(30, 60))]
    g = sbm_graph(blocks, p_in=0.5, p_out=0.0)
    bridge = g.vcount()
    g.add_vertices(1)
    g.vs[bridge]["id"] = 999
    g.add_edges([(bridge, i) for i in range(60)])
    g.es["weight"] = [1.0] * g.ecount()
    part = pd.Series({**{i: 0 for i in range(30)}, **{i: 1 for i in range(30, 60)}, 999: 0})
    roles = cl.artist_roles(g, part)
    assert roles["P"].between(0, 1).all()
    assert roles.loc[999, "P"] == pytest.approx(0.5)
    assert roles.loc[999, "z"] >= 2.5 and roles.loc[999, "role"] == "connector hub"
