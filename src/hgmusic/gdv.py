"""Static graphlet degree vectors (GDVs) of a snapshot network, counted with ORCA.

ORCA (ORbit Counting Algorithm; Hocevar & Demsar, Bioinformatics 30(4), 2014)
counts, for every node, how many times it touches each orbit of the 2- to
4-node graphlets (15 orbits, Przulj's numbering):

    o0      edge                          o8      4-cycle
    o1, o2  path of 3: end, middle        o9-11   triangle with a pendant: pendant, triangle node, hub
    o3      triangle                      o12,13  diamond: degree-2 node, degree-3 node
    o4, o5  path of 4: end, middle        o14     4-clique
    o6, o7  star: leaf, centre

Counts are of induced graphlets: a 3-node path only counts if its two ends are
not connected. ORCA is used unmodified, as a separate program (GPL-3): source in
graphlets/orca/ (github.com/thocevar/orca, commit e146a8b), compiled with

    g++ -O2 -std=c++11 -static -o graphlets/orca/orca.exe graphlets/orca/orca.cpp

data_extraction/10_build_gdvs.py counts every year and stores the results;
TemporalData.gdvs() loads them.
"""
import os
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np
import pandas as pd
import scipy.sparse as sp

REPO = Path(__file__).resolve().parents[2]
ORCA_DIR = REPO / "graphlets" / "orca"
SOURCE = ORCA_DIR / "orca.cpp"
BINARY = ORCA_DIR / ("orca.exe" if os.name == "nt" else "orca")
ORCA_COMMIT = "e146a8b1a99a90f5e3096b7bcc2ab0ea246c3ca7"
N_ORBITS = {4: 15, 5: 73}
COMPILE = ["g++", "-O2", "-std=c++11", "-static", "-o", str(BINARY), str(SOURCE)]


def compile_orca(force=False):
    """Build ORCA from its unmodified source if the binary is missing."""
    if BINARY.exists() and not force:
        return BINARY
    r = subprocess.run(COMPILE, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"compiling ORCA failed:\n{r.stderr}")
    return BINARY


def orca_gdv(edges, size=4, binary=BINARY):
    """Node orbit counts of an undirected graph.

    edges: DataFrame with columns u, v (any integer node ids, e.g. artist node_id).
    Returns (DataFrame indexed by node id with columns o0..o14, seconds ORCA took).
    Nodes without an edge are not listed.
    """
    e = edges[["u", "v"]].to_numpy()
    e = e[e[:, 0] != e[:, 1]]
    e = np.unique(np.sort(e, axis=1), axis=0)              # ORCA rejects duplicate edges
    ids, inv = np.unique(e.ravel(), return_inverse=True)   # node id -> 0..n-1
    pairs = inv.reshape(-1, 2)
    with tempfile.TemporaryDirectory() as d:
        src, out = Path(d) / "graph.in", Path(d) / "orbits.out"
        with open(src, "w") as f:
            f.write(f"{len(ids)} {len(pairs)}\n")
            np.savetxt(f, pairs, fmt="%d")
        start = time.perf_counter()
        r = subprocess.run([str(binary), "node", str(size), str(src), str(out)],
                           capture_output=True, text=True)
        seconds = time.perf_counter() - start
        if r.returncode != 0:
            raise RuntimeError(f"ORCA failed:\n{r.stdout}\n{r.stderr}")
        counts = np.loadtxt(out, dtype=np.int64, ndmin=2)
    if counts.shape != (len(ids), N_ORBITS[size]):
        raise RuntimeError(f"ORCA returned {counts.shape}, expected {(len(ids), N_ORBITS[size])}")
    return pd.DataFrame(counts, index=pd.Index(ids, name="node_id"),
                        columns=[f"o{i}" for i in range(N_ORBITS[size])]), seconds


def exact_orbits_0_3(edges):
    """Orbits 0-3 from the adjacency matrix, to check ORCA's output.

    o0 = degree, o3 = triangles = rowsum(A * A^2) / 2,
    o2 = d(d-1)/2 - o3 (middle of an induced 3-path),
    o1 = sum over neighbours of (d_nbr - 1) - 2*o3 (end of an induced 3-path).
    """
    e = edges[["u", "v"]].to_numpy()
    e = e[e[:, 0] != e[:, 1]]
    e = np.unique(np.sort(e, axis=1), axis=0)
    ids, inv = np.unique(e.ravel(), return_inverse=True)
    p = inv.reshape(-1, 2)
    n = len(ids)
    A = sp.coo_matrix((np.ones(len(p)), (p[:, 0], p[:, 1])), shape=(n, n))
    A = (A + A.T).tocsr()
    deg = np.asarray(A.sum(1)).ravel()
    tri = np.asarray(A.multiply(A @ A).sum(1)).ravel() / 2
    o1 = A @ (deg - 1) - 2 * tri
    o2 = deg * (deg - 1) / 2 - tri
    return pd.DataFrame({"o0": deg, "o1": o1, "o2": o2, "o3": tri},
                        index=pd.Index(ids, name="node_id")).astype(np.int64)


# small graphs whose orbit counts are known by hand: (edges, {node: {orbit: count}}),
# every orbit not listed is 0
KNOWN = {
    "4-clique": ([(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)],
                 {n: {"o0": 3, "o3": 3, "o14": 1} for n in range(4)}),
    "star": ([(0, 1), (0, 2), (0, 3)],
             {0: {"o0": 3, "o2": 3, "o7": 1}, **{n: {"o0": 1, "o1": 2, "o6": 1} for n in (1, 2, 3)}}),
    "4-cycle": ([(0, 1), (1, 2), (2, 3), (3, 0)],
                {n: {"o0": 2, "o1": 2, "o2": 1, "o8": 1} for n in range(4)}),
    "4-path": ([(0, 1), (1, 2), (2, 3)],
               {0: {"o0": 1, "o1": 1, "o4": 1}, 3: {"o0": 1, "o1": 1, "o4": 1},
                1: {"o0": 2, "o1": 1, "o2": 1, "o5": 1}, 2: {"o0": 2, "o1": 1, "o2": 1, "o5": 1}}),
    "paw": ([(0, 1), (1, 2), (2, 0), (2, 3)],   # triangle 0-1-2 with pendant 3 on node 2
            {3: {"o0": 1, "o1": 2, "o9": 1}, 0: {"o0": 2, "o1": 1, "o3": 1, "o10": 1},
             1: {"o0": 2, "o1": 1, "o3": 1, "o10": 1}, 2: {"o0": 3, "o2": 2, "o3": 1, "o11": 1}}),
    "diamond": ([(0, 1), (0, 2), (1, 2), (1, 3), (2, 3)],   # 4-cycle 0-1-3-2 plus chord 1-2
                {0: {"o0": 2, "o1": 2, "o3": 1, "o12": 1}, 3: {"o0": 2, "o1": 2, "o3": 1, "o12": 1},
                 1: {"o0": 3, "o2": 1, "o3": 2, "o13": 1}, 2: {"o0": 3, "o2": 1, "o3": 2, "o13": 1}}),
}


def check_known_graphs(binary=BINARY):
    """Run ORCA on the KNOWN graphs; raise if any orbit count differs."""
    for name, (edges, expected) in KNOWN.items():
        got, _ = orca_gdv(pd.DataFrame(edges, columns=["u", "v"]), binary=binary)
        for node, orbits in expected.items():
            want = pd.Series(0, index=got.columns, dtype=np.int64)
            for o, c in orbits.items():
                want[o] = c
            if not got.loc[node].equals(want):
                raise AssertionError(f"{name}, node {node}: ORCA {got.loc[node].tolist()} "
                                     f"expected {want.tolist()}")
    return True
