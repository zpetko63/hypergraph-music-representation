"""Yearly snapshot networks and the repeated-collaboration prediction task.

Built on the tables from data_extraction/08_build_snapshots.py:

    import sys; sys.path.insert(0, "src")
    from hgmusic import temporal

    T = temporal.load("rock_primary-detail")
    G = T.snapshot(1975)                         # networkx graph at the end of 1975
    pairs = T.repeat_task(1975, horizon=1)       # u, v, label
    X = T.pair_features(1975, pairs)             # one row per pair, data up to 1975 only

Snapshot G_t links two artists once they share >= 2 albums released up to year t
(the "successful collaboration" edge). Snapshots are cumulative.

Repeat task at year t: the candidates are the pairs that have shared exactly one
album by the end of t (a first collaboration). The label is 1 if they share
another album in years t+1 .. t+horizon, i.e. the pair becomes an edge. Only
pairs that already met can be scored, so pairs whose first and second albums
both fall inside the label window are not candidates; `repeat_task` reports
what share of the window's new edges the candidates cover.

All features for year t use albums released up to t only.

Activity snapshots (for temporal clustering) are not cumulative: they link the
artists who worked together in one year, or in a window of years:

    g = T.activity_graph(1977, window=3, artists=temporal.network_artists())

Dynamic GDVs (data_extraction/09_build_dynamic_gdvs.py, src/hgmusic/dgdv.py) are
node features at year t from accumulating snapshots up to t:

    X, y, info = T.dataset(years, node_features=lambda t: T.dynamic_gdvs(t, window=1))
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import scipy.sparse as sp

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "data_extraction"))
import config  # noqa: E402

TEMPORAL_DIR = config.TEMPORAL_DIR
MIN_ALBUMS = 2   # albums a pair must share to count as a successful collaboration
RECENT_YEARS = 2  # window for "recent activity" features


def available():
    return sorted(p.name for p in TEMPORAL_DIR.iterdir() if (p / "manifest.json").exists()) \
        if TEMPORAL_DIR.exists() else []


def network_artists(view="rock_primary-detail_min2albums"):
    """node_ids of the artists with at least one edge in a view (07): the artists
    of the main collaboration network, used to filter activity snapshots."""
    from . import load as _load
    nodes = _load.view_nodes(view)
    return set(nodes.loc[nodes["degree"] > 0, "node_id"])


def load(name="rock_primary-detail"):
    path = TEMPORAL_DIR / name
    if not (path / "manifest.json").exists():
        raise FileNotFoundError(f"{path} not found. Run data_extraction/08_build_snapshots.py "
                                f"(available: {available()}).")
    return TemporalData(path)


class TemporalData:
    def __init__(self, path):
        self.path = Path(path)
        with open(self.path / "manifest.json") as f:
            self.manifest = json.load(f)
        self.pair_albums = pd.read_parquet(self.path / "pair_albums.parquet")
        self.artist_albums = pd.read_parquet(self.path / "artist_albums.parquet")
        self.albums = pd.read_parquet(self.path / "albums.parquet")
        self.year_min = int(self.albums["year"].min())
        self.year_max = int(self.albums["year"].max())
        self.n_nodes = int(self.artist_albums["node_id"].max()) + 1

    # ------------------------------------------------------------ snapshots
    def pair_state(self, t):
        """Every pair that has co-credited by the end of year t:
        u, v, n_albums, first_year, last_year, min_album_size."""
        pa = self.pair_albums[self.pair_albums["year"] <= t]
        pa = pa.merge(self.albums[["album_idx", "n_artists"]], on="album_idx")
        return (pa.groupby(["u", "v"])
                  .agg(n_albums=("album_idx", "size"), first_year=("year", "min"),
                       last_year=("year", "max"), min_album_size=("n_artists", "min"))
                  .reset_index())

    def snapshot_edges(self, t, min_albums=MIN_ALBUMS):
        """Edges (u, v, n_albums, first_year, last_year) of G_t."""
        s = self.pair_state(t)
        return s[s["n_albums"] >= min_albums].drop(columns="min_album_size").reset_index(drop=True)

    def snapshot(self, t, min_albums=MIN_ALBUMS):
        """G_t as an unweighted networkx.Graph (artists with no edge are left out)."""
        import networkx as nx
        e = self.snapshot_edges(t, min_albums)
        g = nx.Graph(year=t)
        g.add_edges_from(zip(e["u"], e["v"]))
        return g

    # ------------------------------------------------------------ activity snapshots
    def activity_years(self, window=1):
        """Years with a full window of data: year_min + window - 1 .. year_max."""
        return list(range(self.year_min + window - 1, self.year_max + 1))

    def activity_edges(self, year, window=1, artists=None, weight="albums"):
        """Who worked with whom in a period, not cumulative (for temporal clustering).

        Two artists are linked if they share an album released in
        year - window + 1 .. year (credited on the same recording, as in 07/08).

        artists: optional collection of node_ids to keep (both ends must be in it),
                 e.g. network_artists() for the artists of the main rock view.
        weight:  "albums" = albums shared in the window;
                 "size"   = sum over shared albums of 1 / (artists on album - 1), so a
                            30-artist album counts much less than a duo's album;
                 None     = 1 for every edge.

        Returns u, v (u < v), n_albums, weight.
        """
        if window < 1:
            raise ValueError("window must be >= 1")
        pa = self.pair_albums
        pa = pa[(pa["year"] > year - window) & (pa["year"] <= year)]
        if artists is not None:
            keep = np.asarray(sorted(set(artists)))
            pa = pa[np.isin(pa["u"], keep) & np.isin(pa["v"], keep)]
        if weight not in ("albums", "size", None):
            raise ValueError("weight must be 'albums', 'size' or None")
        pa = pa.merge(self.albums[["album_idx", "n_artists"]], on="album_idx")
        pa = pa.assign(size_w=1.0 / np.maximum(pa["n_artists"] - 1, 1))
        e = (pa.groupby(["u", "v"])
               .agg(n_albums=("album_idx", "size"), size_w=("size_w", "sum"))
               .reset_index())
        e["weight"] = {"albums": e["n_albums"].astype(float), "size": e["size_w"],
                       None: 1.0}[weight]
        return e.drop(columns="size_w")

    def activity_graph(self, year, window=1, artists=None, weight="albums"):
        """activity_edges() as an igraph.Graph for igraph / leidenalg.

        Vertices are the artists with at least one edge; vertex attribute "id" is
        the node_id (what leidenalg.find_partition_temporal matches across years),
        edge attribute "weight" the edge weight.
        """
        import igraph as ig
        e = self.activity_edges(year, window, artists, weight)
        ids = np.unique(e[["u", "v"]].to_numpy())
        index = pd.Series(np.arange(len(ids)), index=ids)
        g = ig.Graph(n=len(ids),
                     edges=list(zip(index[e["u"]].to_numpy(), index[e["v"]].to_numpy())))
        g.vs["id"] = ids.tolist()
        g.es["weight"] = e["weight"].tolist()
        g["year"], g["window"] = year, window
        return g

    # ------------------------------------------------------------ dynamic GDVs
    def dynamic_gdvs(self, t, window=1, k=3, n=3, delta_t=1, min_albums=MIN_ALBUMS,
                     causal=False, prefix="dgdv_"):
        """Dynamic GDVs at cutoff year t (albums up to t only), stored by
        data_extraction/09_build_dynamic_gdvs.py. DataFrame indexed by node_id,
        one column per orbit (`prefix` + orbit code, e.g. dgdv_1223_2). Artists
        without an edge by t are not listed (pair_features fills them with 0).

        As the node_features hook:
            T.dataset(years, node_features=lambda t: T.dynamic_gdvs(t, window=3))
        """
        from . import dgdv
        method = dgdv.method_name(window, k, n, delta_t, min_albums, causal)
        path = self.path / "dgdv" / method / f"gdv_{t}.parquet"
        if not path.exists():
            cmd = (f"python data_extraction/09_build_dynamic_gdvs.py --name {self.path.name} "
                   f"--window {window} --k {k} --n {n} --delta-t {delta_t} "
                   f"--min-albums {min_albums}" + (" --causal" if causal else ""))
            raise FileNotFoundError(f"{path} not found. Run: {cmd}")
        return pd.read_parquet(path).add_prefix(prefix)

    # ------------------------------------------------------------ static GDVs
    def gdvs(self, t, graph="G", prefix=None):
        """Static GDVs at cutoff year t (albums up to t only), counted with ORCA by
        data_extraction/10_build_gdvs.py. graph "G" = G_t (2+ shared albums),
        "C" = co-credit graph C_t (1+ shared album). DataFrame indexed by node_id,
        columns prefix + o0..o14 (default prefix "gdv<graph>_"). Artists without an
        edge in that graph are not listed (pair_features fills them with 0).
        """
        path = self.path / "gdv" / graph / f"gdv_{t}.parquet"
        if not path.exists():
            raise FileNotFoundError(f"{path} not found. Run: python data_extraction/10_build_gdvs.py "
                                    f"--name {self.path.name} --graphs {graph}")
        return pd.read_parquet(path).add_prefix(f"gdv{graph}_" if prefix is None else prefix)

    def new_edges(self, t, horizon=1, min_albums=MIN_ALBUMS):
        """Pairs that become edges in years t+1 .. t+horizon."""
        before = self.pair_state(t)
        after = self.pair_state(t + horizon)
        old = before.loc[before["n_albums"] >= min_albums, ["u", "v"]]
        new = after.loc[after["n_albums"] >= min_albums, ["u", "v"]]
        return new.merge(old, how="left", indicator=True).query("_merge == 'left_only'") \
                  .drop(columns="_merge").reset_index(drop=True)

    # ------------------------------------------------------------ task
    def repeat_task(self, t, horizon=1, min_albums=MIN_ALBUMS):
        """Candidates at year t (pairs one album short of an edge) and their labels.

        Returns u, v, label. `.attrs` holds the year, horizon and coverage counts.
        """
        if t + horizon > self.year_max:
            raise ValueError(f"labels for t={t}, horizon={horizon} need data after "
                             f"{self.year_max}")
        state = self.pair_state(t)
        cand = state.loc[state["n_albums"] == min_albums - 1, ["u", "v"]]
        new = self.new_edges(t, horizon, min_albums)
        new["label"] = 1
        out = cand.merge(new, on=["u", "v"], how="left")
        out["label"] = out["label"].fillna(0).astype(np.int8)
        out = out.reset_index(drop=True)
        out.attrs = {"year": t, "horizon": horizon, "candidates": len(out),
                     "positives": int(out["label"].sum()), "new_edges": len(new),
                     "coverage": float(out["label"].sum() / max(1, len(new)))}
        return out

    # ------------------------------------------------------------ features
    def _adjacency(self, pairs):
        n = self.n_nodes
        a = sp.coo_matrix((np.ones(len(pairs)), (pairs["u"].to_numpy(), pairs["v"].to_numpy())),
                          shape=(n, n))
        return (a + a.T).tocsr()

    def node_activity(self, t):
        """Per-artist career features from albums released up to t."""
        aa = self.artist_albums[self.artist_albums["year"] <= t]
        act = aa.groupby("node_id").agg(albums=("album_idx", "size"),
                                        first=("year", "min"), last=("year", "max"))
        recent = aa[aa["year"] > t - RECENT_YEARS].groupby("node_id").size()
        out = pd.DataFrame(index=act.index)
        out["albums"] = act["albums"]
        out["recent_albums"] = recent.reindex(act.index, fill_value=0)
        out["career_years"] = t - act["first"]
        out["idle_years"] = t - act["last"]
        return out

    def pair_features(self, t, pairs, node_features=None):
        """Feature table for (u, v) pairs at year t, symmetric in u and v.

        G = snapshot graph (2+ shared albums), C = co-credit graph (1+ album).
        node_features: optional DataFrame indexed by node_id (e.g. GDVs);
        each column f is added as f_sum and f_absdiff.
        """
        u = pairs["u"].to_numpy()
        v = pairs["v"].to_numpy()
        state = self.pair_state(t)
        X = pd.DataFrame(index=pairs.index)

        for name, min_alb in (("G", MIN_ALBUMS), ("C", 1)):
            A = self._adjacency(state[state["n_albums"] >= min_alb])
            deg = np.asarray(A.sum(axis=1)).ravel()
            Au, Av = A[u], A[v]
            cn = np.asarray(Au.multiply(Av).sum(axis=1)).ravel()
            with np.errstate(divide="ignore"):
                inv_log = np.where(deg > 1, 1 / np.log(np.maximum(deg, 2)), 0.0)
                inv_deg = np.where(deg > 0, 1 / np.maximum(deg, 1), 0.0)
            X[f"{name}_common"] = cn
            X[f"{name}_jaccard"] = cn / np.maximum(deg[u] + deg[v] - cn, 1)
            X[f"{name}_adamic_adar"] = np.asarray(Au.multiply(Av @ sp.diags(inv_log)).sum(axis=1)).ravel()
            X[f"{name}_resource_alloc"] = np.asarray(Au.multiply(Av @ sp.diags(inv_deg)).sum(axis=1)).ravel()
            X[f"{name}_deg_min"] = np.minimum(deg[u], deg[v])
            X[f"{name}_deg_max"] = np.maximum(deg[u], deg[v])
            X[f"{name}_pref_attach"] = deg[u] * deg[v]
            if name == "G":
                # shortest path in G_t, capped: 1, 2, 3, or 4 (= 4+ or unreachable)
                A2 = (A @ A).astype(bool).astype(np.float64)
                three = np.asarray(A2[u].multiply(Av).sum(axis=1)).ravel() > 0
                direct = np.asarray(Au[np.arange(len(u)), v]).ravel() > 0
                X["G_dist"] = np.select([direct, cn > 0, three], [1, 2, 3], default=4)

        key = pd.DataFrame({"u": np.minimum(u, v), "v": np.maximum(u, v)})  # stored as u < v
        hist = key.merge(state, on=["u", "v"], how="left")
        X["shared_albums"] = hist["n_albums"].fillna(0).to_numpy()
        X["years_since_first"] = (t - hist["first_year"]).fillna(-1).to_numpy()
        X["years_since_last"] = (t - hist["last_year"]).fillna(-1).to_numpy()
        X["shared_album_size"] = hist["min_album_size"].fillna(0).to_numpy()

        act = self.node_activity(t)
        for col in act.columns:
            au = act[col].reindex(u).fillna(0).to_numpy()
            av = act[col].reindex(v).fillna(0).to_numpy()
            X[f"{col}_min"] = np.minimum(au, av)
            X[f"{col}_max"] = np.maximum(au, av)

        if node_features is not None:
            for col in node_features.columns:
                fu = node_features[col].reindex(u).fillna(0).to_numpy()
                fv = node_features[col].reindex(v).fillna(0).to_numpy()
                X[f"{col}_sum"] = fu + fv
                X[f"{col}_absdiff"] = np.abs(fu - fv)
        return X

    # ------------------------------------------------------------ datasets
    def dataset(self, years, horizon=1, node_features=None):
        """Stack repeat_task + pair_features over several years.

        node_features: None, a DataFrame, or a function year -> DataFrame (so
        features such as GDVs can be computed from data up to that year).
        Returns (X, y, info) where info has u, v, year.
        """
        Xs, ys, infos = [], [], []
        for t in years:
            pairs = self.repeat_task(t, horizon)
            nf = node_features(t) if callable(node_features) else node_features
            Xs.append(self.pair_features(t, pairs, nf))
            ys.append(pairs["label"].to_numpy())
            infos.append(pairs[["u", "v"]].assign(year=t))
        return (pd.concat(Xs, ignore_index=True), np.concatenate(ys),
                pd.concat(infos, ignore_index=True))


def time_split(train_years, test_year, horizon=1):
    """Check that no training label comes from a year after the test year t
    (training labels end at t_train + horizon, which must be <= test_year)."""
    train_years = list(train_years)
    if max(train_years) + horizon > test_year:
        raise ValueError(f"train year {max(train_years)} + horizon {horizon} overlaps the "
                         f"test year {test_year}: use train years <= {test_year - horizon}")
    return train_years, test_year


def evaluate(y, score, ks=(100, 500)):
    """AUPR (and lift over the base rate), AUROC and precision@k."""
    from sklearn.metrics import average_precision_score, roc_auc_score
    y = np.asarray(y)
    score = np.asarray(score, dtype=float)
    base = y.mean()
    ap = average_precision_score(y, score)
    out = {"base_rate": base, "aupr": ap, "aupr_lift": ap / base if base else np.nan,
           "auroc": roc_auc_score(y, score)}
    order = np.argsort(-score, kind="stable")
    for k in ks:
        out[f"p@{k}"] = y[order[:k]].mean()
    return out
