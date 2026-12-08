"""Compute and store static graphlet degree vectors (GDVs) per cutoff year, with ORCA.

Run after 08_build_snapshots.py:

    python data_extraction/10_build_gdvs.py                 # both graphs, every year
    python data_extraction/10_build_gdvs.py --graphs G --years 1980 1988

For every cutoff year t, the snapshot at t (albums released up to t only) is
given to ORCA (graphlets/orca/, Hocevar & Demsar 2014, used unmodified), which
counts each artist's 15 node orbits of the 2- to 4-node graphlets. Two graphs:

  G   G_t, an edge for 2+ shared albums (TemporalData.snapshot_edges(t))
  C   C_t, the co-credit graph, an edge for 1+ shared album (TemporalData.pair_state(t))

Before counting, ORCA is checked on small graphs with hand-counted orbits, and
on every snapshot its orbits 0-3 are checked against exact matrix formulas.
See src/hgmusic/gdv.py.

Outputs (data/processed/temporal/<name>/gdv/<G|C>/):
  gdv_<t>.parquet   node_id (index) x o0..o14, one file per cutoff year
  manifest.json     options, ORCA commit and compile command, per-year size and runtime

Cutoffs that are already stored are skipped (use --force to recompute).
"""
import argparse
import importlib
import json
import sys
import time
from datetime import datetime, timezone

from config import REPO_ROOT, TEMPORAL_DIR, dump_info

sys.path.insert(0, str(REPO_ROOT / "src"))
from hgmusic import gdv, temporal  # noqa: E402

git_version = importlib.import_module("07_build_view").git_version

GRAPHS = {"G": "G_t: edge = 2+ shared albums up to t",
          "C": "C_t: co-credit graph, edge = 1+ shared album up to t"}


def parse_args():
    p = argparse.ArgumentParser(description="Static GDVs (ORCA, 4-node graphlets) per cutoff year.")
    p.add_argument("--name", default="rock_primary-detail",
                   help="Temporal tables from 08 (default: rock_primary-detail).")
    p.add_argument("--graphs", nargs="+", choices=list(GRAPHS), default=list(GRAPHS))
    p.add_argument("--years", type=int, nargs="+",
                   help="Cutoff years (default: every year in the data).")
    p.add_argument("--force", action="store_true", help="Recompute stored years.")
    return p.parse_args()


def edges_of(T, graph, t):
    return T.snapshot_edges(t) if graph == "G" else T.pair_state(t)


def main():
    args = parse_args()
    T = temporal.load(args.name)
    years = sorted(args.years or range(T.year_min, T.year_max + 1))
    bad = [y for y in years if not T.year_min <= y <= T.year_max]
    if bad:
        raise SystemExit(f"years outside the data ({T.year_min}-{T.year_max}): {bad}")

    gdv.compile_orca()
    gdv.check_known_graphs()
    print("ORCA passes the hand-counted test graphs", flush=True)

    for graph in args.graphs:
        out = TEMPORAL_DIR / args.name / "gdv" / graph
        out.mkdir(parents=True, exist_ok=True)
        manifest_path = out / "manifest.json"
        manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
        manifest.update({
            "name": args.name,
            "graph": graph,
            "description": GRAPHS[graph],
            "orbits": [f"o{i}" for i in range(15)],
            "counter": {"tool": "ORCA (Hocevar & Demsar, Bioinformatics 30(4), 2014)",
                        "source": "github.com/thocevar/orca",
                        "commit": gdv.ORCA_COMMIT,
                        "compile": " ".join(gdv.COMPILE).replace(str(REPO_ROOT) + "\\", "")
                                                        .replace(str(REPO_ROOT) + "/", ""),
                        "graphlet_size": 4},
            "dump": dump_info(),
            "code": git_version(),
        })
        manifest.setdefault("years", {})

        todo = [y for y in years if args.force or not (out / f"gdv_{y}.parquet").exists()]
        print(f"GDVs '{args.name}' / {graph}: {len(todo)} of {len(years)} cutoff years to count",
              flush=True)
        for year in todo:
            e = edges_of(T, graph, year)
            counts, seconds = gdv.orca_gdv(e)
            if not counts[["o0", "o1", "o2", "o3"]].equals(gdv.exact_orbits_0_3(e)):
                raise SystemExit(f"{graph} {year}: ORCA orbits 0-3 differ from the exact counts")
            counts.to_parquet(out / f"gdv_{year}.parquet")
            manifest["years"][str(year)] = {"edges": int(len(e)), "nodes": int(len(counts)),
                                            "orca_seconds": round(seconds, 3)}
            manifest["years"] = dict(sorted(manifest["years"].items()))
            manifest["updated_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            manifest_path.write_text(json.dumps(manifest, indent=2))
            print(f"  {year}: {len(e):>8,} edges, {len(counts):>7,} artists, {seconds:>6.1f}s",
                  flush=True)
        print(f"Wrote {out}")


if __name__ == "__main__":
    start = time.time()
    main()
    print(f"Finished in {time.time() - start:.1f}s")
