"""Download and extract a MusicBrainz full-export dump into data/raw/.

    python data_extraction/00_download_dump.py                 # latest dump
    python data_extraction/00_download_dump.py --dump 20261118-002316
    python data_extraction/00_download_dump.py --no-derived    # skip tags/genres

The mirror only keeps the most recent few dumps, so the exact dump used for an
analysis may disappear. The dump ID that was downloaded is written to
data/raw/DUMP_ID; record it alongside any results you report.

Archives are checked against the mirror's SHA256SUMS before extraction.
The main dump is about 7 GB compressed and about 27 GB extracted; the derived
dump (tags and genres) adds about 0.5 GB compressed.
"""
import argparse
import hashlib
import shutil
import tarfile
import urllib.request

from config import DOWNLOADS_DIR, RAW_DIR

MIRROR = "https://data.metabrainz.org/pub/musicbrainz/data/fullexport"
CHUNK = 8 * 1024 * 1024


def fetch_text(url):
    with urllib.request.urlopen(url) as resp:
        return resp.read().decode("utf-8")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def download(url, dest):
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(url) as resp, open(tmp, "wb") as out:
        total = int(resp.headers.get("Content-Length", 0))
        done = 0
        while chunk := resp.read(CHUNK):
            out.write(chunk)
            done += len(chunk)
            if total:
                print(f"\r  {done / 1e9:6.2f} / {total / 1e9:.2f} GB", end="", flush=True)
    print()
    tmp.replace(dest)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dump", default="LATEST",
                        help="Dump directory name, e.g. 20261118-002316 (default: latest).")
    parser.add_argument("--no-derived", dest="derived", action="store_false",
                        help="Skip mbdump-derived.tar.bz2 (tags and genres, needed by "
                             "05_genre_labels.py).")
    parser.add_argument("--delete-archives", action="store_true",
                        help="Delete the .tar.bz2 files after a successful extraction.")
    args = parser.parse_args()

    dump_id = fetch_text(f"{MIRROR}/LATEST").strip() if args.dump == "LATEST" else args.dump
    base = f"{MIRROR}/{dump_id}"
    print(f"MusicBrainz dump: {dump_id}")

    checksums = {}
    for line in fetch_text(f"{base}/SHA256SUMS").splitlines():
        digest, name = line.split(maxsplit=1)
        checksums[name.lstrip("*")] = digest

    archives = ["mbdump.tar.bz2"] + (["mbdump-derived.tar.bz2"] if args.derived else [])
    DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)

    for name in archives:
        dest = DOWNLOADS_DIR / name
        if dest.exists() and sha256(dest) == checksums[name]:
            print(f"{name}: already downloaded and verified")
        else:
            print(f"{name}: downloading")
            download(f"{base}/{name}", dest)
            if sha256(dest) != checksums[name]:
                raise SystemExit(f"{name}: SHA256 mismatch. Delete {dest} and retry.")
            print(f"{name}: verified")

        print(f"{name}: extracting into {RAW_DIR} (this can take a while)")
        with tarfile.open(dest, "r|bz2") as tar:
            tar.extractall(RAW_DIR, filter="data")

        if args.delete_archives:
            dest.unlink()

    (RAW_DIR / "DUMP_ID").write_text(dump_id + "\n")
    free = shutil.disk_usage(RAW_DIR).free / 1e9
    print(f"Done. Dump {dump_id} extracted to {RAW_DIR} ({free:,.0f} GB free).")


if __name__ == "__main__":
    main()
