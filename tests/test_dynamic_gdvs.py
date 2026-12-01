"""Tests for src/hgmusic/dgdv.py on tiny hand-built networks (no pipeline data needed).

    python -m pytest tests/test_dynamic_gdvs.py

The counter tests compile dynamic_graphlets/src/count_tmp_graphlets.cpp into a
temporary folder and are skipped when no C++ compiler is available.
"""
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from hgmusic import dgdv  # noqa: E402


# ---------------------------------------------------------------- snapshots
def test_bins_end_at_cutoff():
    assert dgdv.snapshot_bins(1967, 1, 1965) == [(1965, 1965), (1966, 1966), (1967, 1967)]
    assert dgdv.snapshot_bins(1975, 3, 1965) == [(1965, 1966), (1967, 1969), (1970, 1972),
                                                 (1973, 1975)]
    assert dgdv.snapshot_bins(1965, 5, 1965) == [(1965, 1965)]
    for t in range(1965, 1990):
        for w in range(1, 6):
            bins = dgdv.snapshot_bins(t, w, 1965)
            assert bins[-1][1] == t and bins[0][0] == 1965
            assert all(b[0] == a[1] + 1 for a, b in zip(bins, bins[1:]))   # contiguous


def test_edge_starts_at_second_album():
    pa = pd.DataFrame({"u": [1, 1, 1, 2, 3, 3], "v": [2, 2, 2, 3, 4, 4],
                       "album_idx": [10, 11, 12, 13, 14, 15],
                       "year": [1970, 1968, 1975, 1969, 1972, 1972]})
    s = dgdv.edge_starts(pa, min_albums=2).set_index(["u", "v"])["start"]
    assert s.to_dict() == {(1, 2): 1970, (3, 4): 1972}    # 2-3 has one album: no edge
    s1 = dgdv.edge_starts(pa, min_albums=1).set_index(["u", "v"])["start"]
    assert s1[(1, 2)] == 1968 and s1[(2, 3)] == 1969


def test_edges_persist():
    starts = pd.DataFrame({"u": [1, 2], "v": [2, 3], "start": [1966, 1968]})
    snaps = dgdv.accumulating_snapshots(starts, dgdv.snapshot_bins(1969, 1, 1965))
    sizes = [len(s) for s in snaps]
    assert sizes == [0, 1, 1, 2, 2]          # 1965 .. 1969: 1-2 from 1966, 2-3 from 1968
    snaps = dgdv.accumulating_snapshots(starts, dgdv.snapshot_bins(1969, 2, 1965))
    assert [len(s) for s in snaps] == [0, 1, 2]   # bins 1965, 1966-67, 1968-69


# ---------------------------------------------------------------- counter
@pytest.fixture(scope="module")
def binary(tmp_path_factory):
    if not (shutil.which("c++") or shutil.which("g++")):
        pytest.skip("no C++ compiler")
    return dgdv.compile_counter(tmp_path_factory.mktemp("bin") / "count_tmp_graphlets")


def count(binary, tmp_path, snapshots, causal=False):
    snaps = [np.array(s, dtype=np.int64).reshape(-1, 2) for s in snapshots]
    paths = dgdv.write_snapshots(snaps, tmp_path)
    gdv, info = dgdv.run_counter(paths, 3, 3, 1, causal, tmp_path, binary)
    dgdv.check_single_events(gdv, snaps)
    return gdv, info


def test_path_forming_over_time(binary, tmp_path):
    # a-b starts in snapshot 0, b-c in snapshot 1; a-b persists
    gdv, info = count(binary, tmp_path, [[(10, 20)], [(10, 20), (20, 30)]])
    assert info["events"] == 3 and list(gdv.columns) == dgdv.orbit_codes(3, 3)
    assert gdv.loc[10, ["12_1", "1212_1", "1223_1"]].tolist() == [2, 1, 1]
    assert gdv.loc[20, ["12_1", "1212_1", "1223_2"]].tolist() == [3, 1, 1]
    assert gdv.loc[30, ["12_1", "1223_3"]].tolist() == [1, 1]
    assert gdv.to_numpy().sum() == 2 + 1 + 1 + 3 + 1 + 1 + 1 + 1


def test_causal_keeps_only_new_edges(binary, tmp_path):
    both = [(10, 20), (20, 30)]
    plain, _ = count(binary, tmp_path / "plain", [both, both])
    causal, _ = count(binary, tmp_path / "causal", [both, both], causal=True)
    # persistence (1212) is counted either way ...
    assert (plain["1212_1"] == causal["1212_1"]).all() and causal["1212_1"].sum() == 4
    # ... but "b-c after a-b" needs b-c to be new in snapshot 1 under causal counting
    assert plain[["1223_1", "1223_2", "1223_3"]].to_numpy().sum() > 0
    assert causal[["1223_1", "1223_2", "1223_3"]].to_numpy().sum() == 0
    # with b-c new in snapshot 1, the causal count keeps it
    new, _ = count(binary, tmp_path / "new", [[(10, 20)], both], causal=True)
    assert new.loc[20, "1223_2"] == 1


def test_single_snapshot(binary, tmp_path):
    # one file = no comma in the file list; must stay in snapshot mode (cutoff = first year)
    gdv, info = count(binary, tmp_path, [[(1, 2), (2, 3)]])
    assert info["snapshots"] == 1 and info["events"] == 2
    assert gdv["12_1"].to_dict() == {1: 1, 2: 2, 3: 1}
    assert gdv.drop(columns="12_1").to_numpy().sum() == 0


def test_empty_and_gap_snapshots(binary, tmp_path):
    # empty snapshots still take a time step: a 2-step gap breaks the chain at delta_t=1
    gdv, info = count(binary, tmp_path, [[(1, 2)], [], [(2, 3)]])
    assert info["snapshots"] == 3 and info["events"] == 2
    assert gdv.drop(columns="12_1").to_numpy().sum() == 0
