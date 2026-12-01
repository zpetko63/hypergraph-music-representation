"""Compute and store dynamic graphlet degree vectors (dynamic GDVs) per cutoff year.

Run after 08_build_snapshots.py:

    python data_extraction/09_build_dynamic_gdvs.py                  # 1 year per snapshot
    python data_extraction/09_build_dynamic_gdvs.py --window 3 --jobs 4

For every cutoff year t, the snapshot networks up to t are written in the input
format of the research counter dynamic_graphlets/src/count_tmp_graphlets.cpp
(used unmodified; compiled into dynamic_graphlets/build/ on first use), the
counter is run, and its per-node orbit counts are saved. GDVs for year t use
albums released up to t only, so they can be used as prediction features
(TemporalData.dynamic_gdvs, the node_features hook of TemporalData.dataset).

Snapshots: an edge is a pair with >= --min-albums shared albums; it appears in
the snapshot where it reaches that count and stays in every later one. Each
snapshot covers --window years; the bins end at t. See src/hgmusic/dgdv.py.

Outputs (data/processed/temporal/<name>/dgdv/w<window>_k<k>_n<n>_dt<dt>_m<min_albums>[_causal]/):
  gdv_<t>.parquet   node_id (index) x orbit counts, one file per cutoff year
  manifest.json     options, orbit list, per-year snapshots/events/runtime,
                    compile command, research-code checksum, dump and code version

Cutoffs that are already stored are skipped (use --force to recompute).
"""
import argparse
import importlib
import json
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

from config import REPO_ROOT, TEMPORAL_DIR, dump_info

sys.path.insert(0, str(REPO_ROOT / "src"))
from hgmusic import dgdv, temporal  # noqa: E402

git_version = importlib.import_module("07_build_view").git_version


def parse_args():
    p = argparse.ArgumentParser(description="Dynamic GDVs of the snapshot networks, per cutoff year.")
    p.add_argument("--name", default="rock_primary-detail",
                   help="Temporal tables from 08 (default: rock_primary-detail).")
    p.add_argument("--window", type=int, default=1, help="Years per snapshot (default 1).")
    p.add_argument("--k", type=int, default=3, help="Max events per graphlet (default 3).")
    p.add_argument("--n", type=int, default=3, help="Max nodes per graphlet (default 3).")
    p.add_argument("--delta-t", type=int, default=1,
                   help="Max gap between consecutive events, in snapshots (default 1).")
    p.add_argument("--min-albums", type=int, default=temporal.MIN_ALBUMS,
                   help="Shared albums that make an edge (default 2).")
    p.add_argument("--causal", action="store_true",
                   help="Count only causal graphlets (counter option -t): a graphlet is "
                        "extended only by edges not present in the previous delta_t snapshots.")
    p.add_argument("--years", type=int, nargs="+",
                   help="Cutoff years (default: every year in the data).")
    p.add_argument("--jobs", type=int, default=1, help="Cutoff years counted in parallel.")
    p.add_argument("--force", action="store_true", help="Recompute stored years.")
    p.add_argument("--keep-raw", action="store_true",
                   help="Keep snapshot files and raw counter output under raw/<year>/.")
    return p.parse_args()


def main():
    args = parse_args()
    T = temporal.load(args.name)
    codes = dgdv.orbit_codes(args.k, args.n)   # fails early for a missing orbit list
    years = sorted(args.years or range(T.year_min, T.year_max + 1))
    bad = [y for y in years if not T.year_min <= y <= T.year_max]
    if bad:
        raise SystemExit(f"years outside the data ({T.year_min}-{T.year_max}): {bad}")

    method = dgdv.method_name(args.window, args.k, args.n, args.delta_t, args.min_albums,
                              args.causal)
    out = TEMPORAL_DIR / args.name / "dgdv" / method
    out.mkdir(parents=True, exist_ok=True)
    binary = dgdv.compile_counter()

    manifest_path = out / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    manifest.update({
        "name": args.name,
        "method": method,
        "options": {"window": args.window, "k": args.k, "n": args.n, "delta_t": args.delta_t,
                    "min_albums": args.min_albums, "causal": args.causal,
                    "snapshots": "accumulating, bins end at the cutoff year"},
        "orbits": codes,
        "counter": {"source": str(dgdv.SOURCE.relative_to(REPO_ROOT)),
                    "source_sha256": dgdv.source_sha256(),
                    "compile": " ".join(dgdv.compile_command(binary))
                               .replace(str(REPO_ROOT) + "/", "")},
        "dump": dump_info(),
        "code": git_version(),
    })
    manifest.setdefault("years", {})

    todo = [y for y in years if args.force or not (out / f"gdv_{y}.parquet").exists()]
    print(f"Dynamic GDVs '{args.name}' / {method}: {len(codes)} orbits, "
          f"{len(todo)} of {len(years)} cutoff years to count", flush=True)
    if not todo:
        return
    starts = dgdv.edge_starts(T.pair_albums, args.min_albums)

    def one(year):
        if args.keep_raw:
            work = out / "raw" / str(year)
            work.mkdir(parents=True, exist_ok=True)
            return dgdv.dynamic_gdvs(starts, year, T.year_min, args.window, args.k, args.n,
                                     args.delta_t, args.causal, work, binary)
        with tempfile.TemporaryDirectory(prefix=f"dgdv_{year}_") as work:
            return dgdv.dynamic_gdvs(starts, year, T.year_min, args.window, args.k, args.n,
                                     args.delta_t, args.causal, work, binary)

    def save(year, gdv, info):
        gdv.to_parquet(out / f"gdv_{year}.parquet")
        manifest["years"][str(year)] = info
        manifest["years"] = dict(sorted(manifest["years"].items()))
        manifest["updated_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        manifest_path.write_text(json.dumps(manifest, indent=2))
        print(f"  {year}: {info['snapshots']:>2} snapshots, {info['events']:>10,} events, "
              f"{info['gdv_nodes']:>7,} nodes, {info['seconds']:>8.1f}s", flush=True)

    failed = {}
    # latest (largest) years first, so parallel jobs finish at about the same time
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        futures = {pool.submit(one, y): y for y in sorted(todo, reverse=True)}
        for f in as_completed(futures):
            year = futures[f]
            try:
                gdv, info = f.result()
            except Exception as e:  # keep the other years; report at the end
                failed[year] = f"{type(e).__name__}: {e}"
                print(f"  {year}: FAILED {failed[year][:300]}", flush=True)
                continue
            save(year, gdv, info)
    print(f"Wrote {out}")
    if failed:
        raise SystemExit(f"{len(failed)} cutoff year(s) failed: {sorted(failed)}")


if __name__ == "__main__":
    start = time.time()
    main()
    print(f"Finished in {time.time() - start:.1f}s")
