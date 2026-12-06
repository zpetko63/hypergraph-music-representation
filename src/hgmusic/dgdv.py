"""Dynamic graphlet degree vectors (dynamic GDVs) of the snapshot networks.

Translates the temporal tables (08) into the input of the research counter in
dynamic_graphlets/ (count_tmp_graphlets, used unmodified), runs it, and reads
its output back. data_extraction/09_build_dynamic_gdvs.py drives it and stores
the results; TemporalData.dynamic_gdvs() loads them:

    T = temporal.load()
    g = T.dynamic_gdvs(1975, window=1)     # node_id x orbit counts, data up to 1975

Snapshots (accumulating). An edge is a successful collaboration: the pair has
shared >= min_albums albums. It appears in the snapshot in which its
min_albums-th album falls and stays in every later snapshot (the research
code's "accumulating snapshots"). For cutoff year t and `window` years per
snapshot, the bins end at t:

    [t-window+1, t], [t-2*window+1, t-window], ... back to year_min

(the oldest bin may be shorter), and snapshot s is the graph G at the end of
bin s, so the last snapshot is exactly G_t (TemporalData.snapshot_edges(t)).

Counter input. Snapshot mode: one file per snapshot, one "u<TAB>v" line per
edge, the file's position in the list is its time. Each line is an *event*;
events chain into a dynamic graphlet when they touch and their times increase
by 1..delta_t snapshots. Orbits are listed in
dynamic_graphlets/vector_files/orbits_<k>_<n>.txt (k events, n nodes).
"""
import hashlib
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
DG_DIR = REPO / "dynamic_graphlets"
SOURCE = DG_DIR / "src" / "count_tmp_graphlets.cpp"
VECTOR_DIR = DG_DIR / "vector_files"
BINARY = DG_DIR / "build" / ("count_tmp_graphlets.exe" if os.name == "nt" else "count_tmp_graphlets")
# Compile-time shim: missing <unistd.h> + GNU-style getopt (see the header).
SHIM = REPO / "data_extraction" / "compat" / "gnu_getopt.h"


# ---------------------------------------------------------------- counter binary
def compile_command(binary=BINARY):
    cxx = os.environ.get("CXX") or shutil.which("c++") or shutil.which("g++") or "c++"
    # Serial build on purpose: the OpenMP build updates shared maps without locks.
    return [cxx, "-std=c++11", "-O2", "-include", str(SHIM), "-o", str(binary), str(SOURCE)]


def compile_counter(binary=BINARY, force=False):
    """Build count_tmp_graphlets from the unmodified research source if needed."""
    binary = Path(binary)
    if binary.exists() and not force and binary.stat().st_mtime >= SOURCE.stat().st_mtime:
        return binary
    binary.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(compile_command(binary), capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"compiling {SOURCE.name} failed:\n{r.stderr}")
    return binary


def source_sha256():
    return hashlib.sha256(SOURCE.read_bytes()).hexdigest()


def orbits_file(k, n):
    path = VECTOR_DIR / f"orbits_{k}_{n}.txt"
    if not path.exists():
        have = sorted(p.stem.replace("orbits_", "") for p in VECTOR_DIR.glob("orbits_*.txt"))
        raise FileNotFoundError(f"no orbit list for k={k} events, n={n} nodes "
                                f"(available k_n: {', '.join(have)})")
    return path


def orbit_codes(k, n):
    """Orbit names in the counter's column order, e.g. ['12_1', '1212_1', '1223_1', ...]."""
    with open(orbits_file(k, n)) as f:
        return [line.split("\t")[0].strip() for line in f if line.strip()]


# ---------------------------------------------------------------- snapshots
def method_name(window=1, k=3, n=3, delta_t=1, min_albums=2, causal=False):
    return f"w{window}_k{k}_n{n}_dt{delta_t}_m{min_albums}" + ("_causal" if causal else "")


def snapshot_bins(t, window, year_min):
    """[(start, end), ...] oldest first; the last bin ends at t, the first may be short."""
    if window < 1:
        raise ValueError("window must be >= 1")
    if t < year_min:
        raise ValueError(f"cutoff {t} is before the first year {year_min}")
    bins, end = [], t
    while end >= year_min:
        bins.append((max(end - window + 1, year_min), end))
        end -= window
    return bins[::-1]


def edge_starts(pair_albums, min_albums=2):
    """u, v, start: the year each pair reaches min_albums shared albums (pairs that
    never do are left out). G_y = the pairs with start <= y."""
    pa = pair_albums.sort_values(["u", "v", "year", "album_idx"], kind="stable")
    nth = pa.groupby(["u", "v"]).cumcount() + 1
    s = pa.loc[nth == min_albums, ["u", "v", "year"]].rename(columns={"year": "start"})
    return s.reset_index(drop=True)


def accumulating_snapshots(starts, bins):
    """One (u, v) array per bin: every edge that started by the end of that bin."""
    u, v, st = (starts[c].to_numpy() for c in ("u", "v", "start"))
    out = []
    for _, end in bins:
        m = st <= end
        out.append(np.column_stack([u[m], v[m]]))
    return out


def write_snapshots(snapshots, folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for i, e in enumerate(snapshots):
        p = folder / f"snap_{i:03d}.txt"
        # exactly one tab per line, no trailing whitespace (the counter's parser needs it)
        with open(p, "w") as f:
            f.writelines(f"{a}\t{b}\n" for a, b in e)
        paths.append(p)
    if any("," in str(p) for p in paths):
        raise ValueError(f"snapshot paths may not contain ',' (the counter splits on it): {folder}")
    return paths


# ---------------------------------------------------------------- counting
_INIT = re.compile(r"Network initialized: (\d+) nodes and (\d+) events")


def run_counter(snapshot_paths, k=3, n=3, delta_t=1, causal=False, workdir=None,
                binary=BINARY):
    """Run count_tmp_graphlets on snapshot files; return (gdv, info).

    gdv: DataFrame indexed by node_id (int), one int64 column per orbit
    (orbit_codes order). Nodes without any event are not listed.
    """
    binary = Path(binary)
    if not binary.exists():
        raise FileNotFoundError(f"{binary} not built; call compile_counter()")
    workdir = Path(workdir or Path(snapshot_paths[0]).parent)
    prefix = workdir / "out"
    n_snapshots = len(snapshot_paths)
    files = [str(p) for p in snapshot_paths]
    if n_snapshots == 1:
        # Without a comma the counter reads its other format (one "u v time" edge
        # list). An empty trailing snapshot keeps snapshot mode and changes no
        # count: it has no events, so nothing can chain into it.
        empty = workdir / "snap_empty_pad.txt"
        empty.write_text("")
        files.append(str(empty))
    cmd = [str(binary), ",".join(files), str(k), str(n), str(delta_t),
           str(prefix), f"-g{orbits_file(k, n)}"] + (["-t"] if causal else [])
    t0 = time.time()
    # stderr carries a per-event progress line: discard it.
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    seconds = time.time() - t0
    out = r.stdout
    if r.returncode != 0 or "ERROR" in out or "do not match the orbit file" in out:
        raise RuntimeError(f"count_tmp_graphlets failed (exit {r.returncode}):\n{out[-2000:]}")
    if causal and "causal" not in out:
        raise RuntimeError("count_tmp_graphlets ignored -t (option parsing); rebuild it with "
                           "compile_counter(force=True)")
    tag = "c" if causal else ""
    gdv_path = Path(f"{prefix}_d{tag}gdv_{k}_{n}_{delta_t}.txt")
    codes = orbit_codes(k, n)
    m = _INIT.search(out)
    info = {"snapshots": n_snapshots, "seconds": round(seconds, 3),
            "nodes": int(m.group(1)) if m else None, "events": int(m.group(2)) if m else None}

    if not gdv_path.exists():
        raise RuntimeError(f"count_tmp_graphlets wrote no GDV file ({gdv_path.name}); "
                           f"was -g ignored?\n{out[-2000:]}")
    if gdv_path.stat().st_size == 0:
        gdv = pd.DataFrame(columns=codes, dtype=np.int64)
    else:
        gdv = pd.read_csv(gdv_path, sep=" ", header=None, index_col=0)
        if gdv.shape[1] != len(codes):
            raise RuntimeError(f"GDV file has {gdv.shape[1]} orbit columns, orbit list {len(codes)}")
        gdv.columns = codes
    gdv.index = gdv.index.astype(np.int64)
    gdv.index.name = "node_id"
    gdv = gdv.astype(np.int64).sort_index()
    info["gdv_nodes"] = len(gdv)
    return gdv, info


def check_single_events(gdv, snapshots):
    """Orbit 12_1 counts the single events on a node: its degree summed over the
    snapshots. Guards against misaligned columns or node ids."""
    if not snapshots or len(gdv) == 0:
        return
    e = np.concatenate(snapshots)
    deg = pd.Series(np.concatenate([e[:, 0], e[:, 1]])).value_counts()
    got = gdv["12_1"]
    expect = deg.reindex(got.index).fillna(0).astype(np.int64)
    if not (got == expect).all() or set(deg.index) != set(got.index):
        raise AssertionError("orbit 12_1 does not match the snapshot degrees")


def dynamic_gdvs(starts, t, year_min, window=1, k=3, n=3, delta_t=1, causal=False,
                 workdir=None, binary=BINARY):
    """Dynamic GDVs at cutoff t from an edge_starts() table. Returns (gdv, info)."""
    bins = snapshot_bins(t, window, year_min)
    snaps = accumulating_snapshots(starts, bins)
    paths = write_snapshots(snaps, workdir)
    gdv, info = run_counter(paths, k, n, delta_t, causal, workdir, binary)
    check_single_events(gdv, snaps)
    info.update({"year": t, "bins": [list(b) for b in bins],
                 "edges_last_snapshot": int(len(snaps[-1]))})
    return gdv, info
