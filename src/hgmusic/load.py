"""Load the hypergraph tables and graph views built by data_extraction/06 and 07.

    import sys; sys.path.insert(0, "src")   # from the repo root
    from hgmusic import load

    albums = load.albums()                               # labels + splits
    H = load.hypergraph(level="album", rock_only=True)   # artist-album memberships
    G = load.view("rock_primary-detail_min2albums")      # unweighted networkx.Graph

Every table uses the same integer IDs (node_id, album_idx, recording_idx), so
results from different views and models can be joined directly.

Filters are applied here, never by editing the base tables:
  sources    credit types to include (default: config.DEFAULT_SOURCES)
  rock_only  keep only albums with is_rock = TRUE (and recordings on them)
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "data_extraction"))
import config  # noqa: E402

HYPERGRAPH_DIR = config.HYPERGRAPH_DIR
VIEWS_DIR = config.VIEWS_DIR


def _read(name):
    path = HYPERGRAPH_DIR / f"{name}.parquet"
    if not path.exists():
        raise FileNotFoundError(f"{path} not found. Run data_extraction/06_build_hypergraph.py.")
    return pd.read_parquet(path)


# ---------------------------------------------------------------- entities
def artists():
    """One row per artist, indexed by node_id."""
    return _read("artists").set_index("node_id", drop=False).rename_axis(None)


def albums(rock_only=False):
    """One row per album with genre labels and split, indexed by album_idx."""
    df = _read("albums").set_index("album_idx", drop=False).rename_axis(None)
    return df[df["is_rock"] == True] if rock_only else df  # noqa: E712


def recordings():
    """One row per recording, indexed by recording_idx."""
    return _read("recordings").set_index("recording_idx", drop=False).rename_axis(None)


def labels(split=None):
    """Albums that have a train/val/test split (album-tag labels only).

    Returns album_idx, subgenre (main class), subgenres (all classes), split.
    """
    df = albums()
    df = df[df["split"].notna()]
    if split is not None:
        df = df[df["split"] == split]
    return df[["album_idx", "subgenre", "subgenres", "split"]]


# ---------------------------------------------------------------- hypergraph
def hypergraph(level="album", sources=None, rock_only=False):
    """Artist memberships of each hyperedge, one row per (hyperedge, artist).

    level="album":     hyperedge = album (album_idx), credits pooled over its tracks
    level="recording": hyperedge = recording (recording_idx), closer to one session

    Returns a DataFrame with columns node_id and album_idx / recording_idx. Use
    to_hyperedge_index() for PyTorch Geometric.
    """
    sources = sources or config.DEFAULT_SOURCES
    if level == "album":
        inc = _read("incidence_album")
        key = "album_idx"
        if rock_only:
            inc = inc[inc[key].isin(albums(rock_only=True).index)]
    elif level == "recording":
        inc = _read("incidence_recording")
        key = "recording_idx"
        if rock_only:
            ra = _read("recording_album")
            keep = ra.loc[ra["album_idx"].isin(albums(rock_only=True).index), key].unique()
            inc = inc[inc[key].isin(keep)]
    else:
        raise ValueError("level must be 'album' or 'recording'")
    inc = inc[inc["source"].isin(sources)]
    return inc[[key, "node_id"]].drop_duplicates().reset_index(drop=True)


def to_hyperedge_index(memberships):
    """(2, nnz) int64 array [node_id, hyperedge]: PyG's HypergraphConv format.

    Wrap with torch.from_numpy(...) when using PyTorch.
    """
    key = [c for c in memberships.columns if c != "node_id"][0]
    return np.vstack([memberships["node_id"].to_numpy(),
                      memberships[key].to_numpy()]).astype(np.int64)


# ---------------------------------------------------------------- views
def available_views():
    return sorted(p.name for p in VIEWS_DIR.iterdir() if (p / "manifest.json").exists()) \
        if VIEWS_DIR.exists() else []


def manifest(name):
    """Options, counts and dump version a view was built with."""
    with open(_view_dir(name) / "manifest.json") as f:
        return json.load(f)


def view_edges(name):
    """Edge table of a view: u, v, n_albums, n_recordings, first_year, last_year, sources."""
    return pd.read_parquet(_view_dir(name) / "edges.parquet")


def view_nodes(name):
    """Artists in a view's scope with their degree (0 = no edge in this view)."""
    return pd.read_parquet(_view_dir(name) / "nodes.parquet")


def view(name, include_isolates=False, attributes=True):
    """A view as an unweighted networkx.Graph keyed by node_id.

    Edge attributes (n_albums, n_recordings, ...) are attached but there is no
    `weight` attribute, so NetworkX algorithms run unweighted unless you pass
    weight="n_albums" explicitly.
    """
    import networkx as nx

    edges = view_edges(name)
    graph = nx.Graph(name=name)
    if include_isolates:
        graph.add_nodes_from(view_nodes(name)["node_id"].tolist())
    if attributes:
        cols = [c for c in edges.columns if c not in ("u", "v")]
        graph.add_edges_from((u, v, dict(zip(cols, rest)))
                             for u, v, *rest in edges.itertuples(index=False))
    else:
        graph.add_edges_from(zip(edges["u"], edges["v"]))
    return graph


def view_edge_index(name, undirected=True):
    """(2, E) int64 array of a view's edges for PyG; both directions if undirected."""
    edges = view_edges(name)
    ei = np.vstack([edges["u"].to_numpy(), edges["v"].to_numpy()]).astype(np.int64)
    return np.hstack([ei, ei[::-1]]) if undirected else ei


def _view_dir(name):
    path = VIEWS_DIR / name
    if not (path / "manifest.json").exists():
        raise FileNotFoundError(f"No view '{name}'. Available: {available_views()}. "
                                "Build one with data_extraction/07_build_view.py.")
    return path
