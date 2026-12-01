"""Temporal clustering of the yearly activity networks (temporal.activity_graph).

    import sys; sys.path.insert(0, "src")
    from hgmusic import temporal, clustering as cl

    T = temporal.load()
    A = temporal.network_artists()
    years = T.activity_years(window=3)
    parts = cl.cluster_years(T, years, window=3, artists=A)      # {year: Series node_id -> community}
    sim = cl.year_similarity(parts)                             # year x year AMI
    eras = cl.find_eras(sim, n_eras=4)                          # year -> era (contiguous)

A partition is a pandas Series indexed by node_id whose values are community ids.
Community ids are arbitrary within each partition; use track_communities() to
follow communities from one partition to the next.

Methods:
  - Walktrap, Louvain, Infomap, Leiden on single graphs (python-igraph).
  - Temporal Leiden: multilayer modularity over all years at once, with each
    artist's copies in consecutive years coupled (Mucha et al. 2010; leidenalg).
  - Eras: contiguity-constrained agglomerative clustering of years on partition
    similarity (in the spirit of Multi-Step, Aynaud & Guillaume 2011).
  - Community tracking by Jaccard overlap with birth/death/merge/split events
    (Greene et al. 2010).
  - Subgenre enrichment by the hypergeometric test with Benjamini-Hochberg FDR.
  - Artist roles from within-community degree z-score and participation
    coefficient (Guimera & Amaral 2005).
  - A degree-preserving rewired null model for every graph.
"""
import random

import numpy as np
import pandas as pd

METHODS = ("walktrap", "louvain", "infomap", "leiden")


# ---------------------------------------------------------------- single graphs
def cluster_graph(g, method="walktrap", weights="weight", seed=0):
    """Partition one igraph.Graph (vertex attribute "id" = node_id)."""
    import igraph as ig  # noqa: F401  (python-igraph must be installed)
    w = weights if weights in g.es.attributes() else None
    random.seed(seed)  # igraph uses Python's random module
    if method == "walktrap":
        clustering = g.community_walktrap(weights=w, steps=4).as_clustering()
    elif method == "louvain":
        clustering = g.community_multilevel(weights=w)
    elif method == "infomap":
        clustering = g.community_infomap(edge_weights=w, trials=10)
    elif method == "leiden":
        import leidenalg as la
        clustering = la.find_partition(g, la.ModularityVertexPartition, weights=w, seed=seed)
    else:
        raise ValueError(f"method must be one of {METHODS}")
    return pd.Series(clustering.membership, index=pd.Index(g.vs["id"], name="node_id"),
                     name="community")


def modularity(g, partition, weights="weight"):
    """Modularity of a partition (Series node_id -> community) on graph g."""
    w = weights if weights in g.es.attributes() else None
    membership = partition.reindex(g.vs["id"]).to_numpy()
    if np.isnan(membership.astype(float)).any():
        raise ValueError("partition does not cover every vertex of g")
    return g.modularity(membership.astype(int).tolist(), weights=w)


def rewired(g, swaps_per_edge=10, seed=0):
    """Degree-preserving randomization: every artist keeps its number of
    collaborators, but who they are is shuffled (null model for eras)."""
    random.seed(seed)
    h = g.copy()
    h.rewire(n=swaps_per_edge * h.ecount())
    if "weight" in g.es.attributes():          # rewire drops edge attributes;
        h.es["weight"] = g.es["weight"]        # keep the same set of weights
    return h


# ---------------------------------------------------------------- over years
def year_graphs(T, years, window=1, artists=None, weight="albums", null=False, seed=0):
    """{year: igraph.Graph} of activity networks; null=True rewires each one."""
    graphs = {}
    for i, y in enumerate(years):
        g = T.activity_graph(y, window=window, artists=artists, weight=weight)
        graphs[y] = rewired(g, seed=seed + i) if null else g
    return graphs


def cluster_years(T, years, window=1, artists=None, weight="albums", method="walktrap",
                  seed=0, graphs=None):
    """Cluster every year's activity network independently: {year: partition}."""
    graphs = graphs or year_graphs(T, years, window, artists, weight)
    return {y: cluster_graph(graphs[y], method, seed=seed) for y in years}


def temporal_leiden(graphs, interslice_weight=1.0, resolution=1.0, seed=0, n_iterations=2):
    """Multilayer modularity over all years at once (leidenalg).

    graphs: {year: igraph.Graph} in time order. Each artist's copies in
    consecutive years are linked with `interslice_weight`: 0 clusters every year
    separately, large values force one partition for all years. Community ids
    are shared across years, so the same id means the same community.
    About 40 s on the 3-year rock windows (127k artist-year copies) with
    n_iterations=2; -1 iterates until no improvement (slower).
    """
    import leidenalg as la
    years = sorted(graphs)
    membership, _ = la.find_partition_temporal(
        [graphs[y] for y in years], la.RBConfigurationVertexPartition,
        interslice_weight=interslice_weight, resolution_parameter=resolution,
        vertex_id_attr="id", seed=seed, n_iterations=n_iterations)
    return {y: pd.Series(m, index=pd.Index(graphs[y].vs["id"], name="node_id"),
                         name="community")
            for y, m in zip(years, membership)}


# ---------------------------------------------------------------- eras
def partition_similarity(a, b, measure="ami", min_common=10):
    """Similarity of two partitions on the artists present in both (NaN if too few).

    measure: "ami" (adjusted mutual information, corrected for chance, so many
    small communities do not inflate it), "nmi" or "ari".
    """
    from sklearn import metrics
    common = a.index.intersection(b.index)
    if len(common) < min_common:
        return np.nan
    f = {"ami": metrics.adjusted_mutual_info_score, "nmi": metrics.normalized_mutual_info_score,
         "ari": metrics.adjusted_rand_score}[measure]
    return f(a.loc[common], b.loc[common])


def year_similarity(partitions, measure="ami", min_common=10):
    """Year x year matrix of partition similarity on shared artists."""
    years = sorted(partitions)
    s = pd.DataFrame(np.eye(len(years)), index=years, columns=years)
    for i, y1 in enumerate(years):
        for y2 in years[i + 1:]:
            s.loc[y1, y2] = s.loc[y2, y1] = partition_similarity(
                partitions[y1], partitions[y2], measure, min_common)
    return s


def find_eras(similarity, n_eras, min_length=3):
    """Split the years into `n_eras` contiguous eras (Series year -> era 0, 1, ...).

    Exact optimal segmentation by dynamic programming (Fisher's contiguous
    partition): minimises the total within-era cost, where an era's cost is
    sum of (1 - similarity) over its year pairs divided by its length (the
    within-cluster sum of squares for a contiguous cluster). Every era has at
    least `min_length` years, so single odd years cannot become eras.
    """
    years = list(similarity.index)
    k = len(years)
    if not 1 <= n_eras or n_eras * min_length > k:
        raise ValueError(f"cannot split {k} years into {n_eras} eras of >= {min_length} years")
    d = 1 - similarity.to_numpy(dtype=float)
    d = np.nan_to_num(d, nan=1.0)
    np.fill_diagonal(d, 0)
    # cost[i, j]: era covering years i .. j-1
    csum = np.zeros((k + 1, k + 1))
    csum[1:, 1:] = d.cumsum(0).cumsum(1)
    cost = np.full((k + 1, k + 1), np.inf)
    for i in range(k):
        for j in range(i + min_length, k + 1):
            block = csum[j, j] - csum[i, j] - csum[j, i] + csum[i, i]   # sum over both orders
            cost[i, j] = block / 2 / (j - i)
    best = np.full((n_eras + 1, k + 1), np.inf)
    arg = np.zeros((n_eras + 1, k + 1), dtype=int)
    best[0, 0] = 0
    for e in range(1, n_eras + 1):
        for j in range(e * min_length, k + 1):
            cands = best[e - 1, :j] + cost[:j, j]
            arg[e, j] = int(np.argmin(cands))
            best[e, j] = cands[arg[e, j]]
    bounds, j = [], k
    for e in range(n_eras, 0, -1):
        i = arg[e, j]
        bounds.append((i, j))
        j = i
    labels = np.empty(k, dtype=int)
    for era, (i, j) in enumerate(reversed(bounds)):
        labels[i:j] = era
    return pd.Series(labels, index=pd.Index(years, name="year"), name="era")


def era_segments(eras):
    """[(start_year, end_year), ...] from find_eras output."""
    return [(int(g.index.min()), int(g.index.max())) for _, g in eras.groupby(eras)]


def era_quality(similarity, max_eras=8, min_length=3):
    """How well n eras describe the similarity matrix, for n = 1 .. max_eras.

    within  = mean similarity of year pairs inside the same era
    between = mean similarity of year pairs in different eras
    A good number of eras has high within and a clear gap to between.
    """
    years = list(similarity.index)
    s = similarity.to_numpy(dtype=float)
    iu = np.triu_indices(len(years), 1)
    rows = []
    for n in range(1, min(max_eras, len(years) // min_length) + 1):
        e = find_eras(similarity, n, min_length).to_numpy()
        same = (e[:, None] == e[None, :])[iu]
        vals = s[iu]
        rows.append({"n_eras": n,
                     "within": np.nanmean(vals[same]) if same.any() else np.nan,
                     "between": np.nanmean(vals[~same]) if (~same).any() else np.nan,
                     "segments": era_segments(find_eras(similarity, n, min_length))})
    out = pd.DataFrame(rows).set_index("n_eras")
    out["gap"] = out["within"] - out["between"]
    return out


# ---------------------------------------------------------------- tracking
def track_communities(a, b, min_jaccard=0.3, min_size=5):
    """Match communities of partition a (earlier) to partition b (later).

    Overlap is measured on artists present in both partitions, so artists who
    stop or start working do not count against a match. Communities smaller
    than min_size (on those shared artists) are ignored.

    Returns (matches, events):
      matches: a_comm, b_comm, jaccard, shared, a_size, b_size
      events:  community, side ('a' or 'b'), event in
               continue (1 to 1), split (1 to many), merge (many to 1),
               death (a with no match), birth (b with no match)
    """
    common = a.index.intersection(b.index)
    a_s, b_s = a.loc[common], b.loc[common]
    a_sizes, b_sizes = a_s.value_counts(), b_s.value_counts()
    a_keep = a_sizes[a_sizes >= min_size].index
    b_keep = b_sizes[b_sizes >= min_size].index
    ct = pd.crosstab(a_s, b_s)
    rows = []
    for ca in a_keep:
        for cb in b_keep:
            shared = int(ct.at[ca, cb]) if (ca in ct.index and cb in ct.columns) else 0
            if shared == 0:
                continue
            jac = shared / (a_sizes[ca] + b_sizes[cb] - shared)
            if jac >= min_jaccard:
                rows.append({"a_comm": ca, "b_comm": cb, "jaccard": jac, "shared": shared,
                             "a_size": int(a_sizes[ca]), "b_size": int(b_sizes[cb])})
    matches = pd.DataFrame(rows, columns=["a_comm", "b_comm", "jaccard", "shared",
                                          "a_size", "b_size"])
    out_deg = matches.groupby("a_comm").size()
    in_deg = matches.groupby("b_comm").size()
    events = []
    for ca in a_keep:
        n = out_deg.get(ca, 0)
        events.append({"community": ca, "side": "a",
                       "event": "death" if n == 0 else ("split" if n > 1 else None)})
    for cb in b_keep:
        n = in_deg.get(cb, 0)
        events.append({"community": cb, "side": "b",
                       "event": "birth" if n == 0 else ("merge" if n > 1 else None)})
    for m in matches.itertuples():
        if out_deg[m.a_comm] == 1 and in_deg[m.b_comm] == 1:
            events.append({"community": m.a_comm, "side": "a", "event": "continue"})
    events = pd.DataFrame(events).dropna(subset=["event"]).reset_index(drop=True)
    return matches, events


# ---------------------------------------------------------------- labels
def artist_subgenres(T, years=None):
    """Main subgenre of each artist: the most common subgenre of the labelled
    albums they are credited on (optionally only albums from `years`)."""
    from . import load
    albums = load.albums()[["album_idx", "subgenre"]].dropna()
    aa = T.artist_albums
    if years is not None:
        lo, hi = years
        aa = aa[(aa["year"] >= lo) & (aa["year"] <= hi)]
    aa = aa.merge(albums, on="album_idx")
    counts = aa.groupby(["node_id", "subgenre"]).size().rename("n").reset_index()
    counts = counts.sort_values(["node_id", "n", "subgenre"], ascending=[True, False, True])
    return counts.drop_duplicates("node_id").set_index("node_id")["subgenre"]


def label_communities(partition, artist_labels, min_size=10, alpha=0.01):
    """Hypergeometric enrichment of labels (e.g. subgenres) in each community.

    For community c and label s: N labelled artists in the partition, m of them
    with s, n labelled members of c, k of them with s; p = P(X >= k). q values
    are Benjamini-Hochberg adjusted over all tests. Returns significant rows
    (q < alpha), most enriched first: community, size, label, k, n, expected,
    fold, p, q.
    """
    from scipy.stats import hypergeom
    lab = artist_labels.reindex(partition.index).dropna()
    part = partition.loc[lab.index]
    N = len(lab)
    m_s = lab.value_counts()
    sizes = partition.value_counts()
    rows = []
    for c, members in part.groupby(part):
        n = len(members)
        if sizes[c] < min_size or n == 0:
            continue
        ks = lab.loc[members.index].value_counts()
        for s, m in m_s.items():
            k = int(ks.get(s, 0))
            p = hypergeom.sf(k - 1, N, m, n)
            rows.append({"community": c, "size": int(sizes[c]), "label": s, "k": k, "n": n,
                         "expected": n * m / N, "p": p})
    res = pd.DataFrame(rows)
    if res.empty:
        return res
    res["fold"] = res["k"] / res["expected"]
    res["q"] = _benjamini_hochberg(res["p"].to_numpy())
    res = res[(res["q"] < alpha) & (res["fold"] > 1)]
    return res.sort_values(["community", "q"]).reset_index(drop=True)


def _benjamini_hochberg(p):
    p = np.asarray(p, dtype=float)
    order = np.argsort(p)
    ranked = p[order] * len(p) / np.arange(1, len(p) + 1)
    q = np.minimum.accumulate(ranked[::-1])[::-1]
    out = np.empty_like(q)
    out[order] = np.minimum(q, 1.0)
    return out


# ---------------------------------------------------------------- roles
def artist_roles(g, partition):
    """Guimera & Amaral (2005) roles of every artist in graph g.

    z: within-community degree, standardized within each community
    P: participation coefficient, 1 - sum_s (k_is / k_i)^2 (0 = all links in
       one community, near 1 = links spread over many)
    role: hubs have z >= 2.5. Hubs: provincial (P <= 0.30), connector
          (<= 0.75), kinless. Non-hubs: ultra-peripheral (P <= 0.05),
          peripheral (<= 0.62), connector (<= 0.80), kinless.
    Degrees are unweighted (number of collaborators).
    """
    ids = np.asarray(g.vs["id"])
    comm = partition.reindex(ids).to_numpy()
    el = np.asarray(g.get_edgelist())
    src = np.concatenate([el[:, 0], el[:, 1]])
    dst = np.concatenate([el[:, 1], el[:, 0]])
    k_is = pd.crosstab(src, comm[dst])                 # vertex x community link counts
    k = k_is.sum(axis=1)
    P = 1 - ((k_is.div(k, axis=0)) ** 2).sum(axis=1)
    own = pd.Series([k_is.at[v, comm[v]] for v in k_is.index], index=k_is.index)
    df = pd.DataFrame({"node_id": ids[k_is.index], "community": comm[k_is.index],
                       "degree": k.to_numpy(), "within": own.to_numpy(), "P": P.to_numpy()})
    grp = df.groupby("community")["within"]
    sd = grp.transform("std").replace(0, np.nan)
    df["z"] = ((df["within"] - grp.transform("mean")) / sd).fillna(0.0)
    hub = df["z"] >= 2.5
    df["role"] = np.select(
        [hub & (df["P"] <= 0.30), hub & (df["P"] <= 0.75), hub,
         df["P"] <= 0.05, df["P"] <= 0.62, df["P"] <= 0.80],
        ["provincial hub", "connector hub", "kinless hub",
         "ultra-peripheral", "peripheral", "connector"],
        default="kinless")
    return df.set_index("node_id").sort_values(["z", "P"], ascending=False)
