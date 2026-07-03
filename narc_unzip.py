#!/usr/bin/env python3
"""NARC -- N-way Archive Redundancy Checker.

Reconstruct and extract a RAID-protected .narc archive created by
narc_zip.py.

Usage:
    python narc_unzip.py backup.narc
    python narc_unzip.py backup.narc some/other/folder

The first argument is the .narc archive. The second (optional) argument is
where to extract to:
  - omitted: a new folder named after the archive is created next to the
    archive itself (e.g. /path/to/backup.narc -> /path/to/backup/)
  - given: extraction happens directly inside that folder, no extra
    subfolder is created

Reads manifest.json out of the .narc container -- this is the archive's
own config, written by narc_zip.py, recording k (data shards), m (parity
shards) and the resulting recovery threshold. This script takes no flags
for any of that: it adapts fully to whatever a given .narc was built
with, checksums every shard with SHA-256, discards any
missing/corrupt/unreadable shard, and reconstructs the original zip from
any k surviving shards. The reconstructed zip is written out and then
extracted.
"""
import argparse
import hashlib
import json
import os
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import narc_erasure as erasure


def is_narc_archive(path):
    """True if `path` is a zip container with a NARC manifest.json inside."""
    if not os.path.isfile(path) or not zipfile.is_zipfile(path):
        return False
    try:
        with zipfile.ZipFile(path) as zf:
            if "manifest.json" not in zf.namelist():
                return False
            manifest = json.loads(zf.read("manifest.json"))
            return "k" in manifest and "m" in manifest and "shards" in manifest
    except Exception:
        return False


def unpack(archive_path, output=None):
    """Verify, reconstruct and extract a .narc archive. Returns the extraction dir."""
    if not os.path.isfile(archive_path):
        raise FileNotFoundError(f"no such file: {archive_path}")

    try:
        container = zipfile.ZipFile(archive_path)
    except zipfile.BadZipFile:
        raise ValueError(f"{archive_path} is unreadable as a container (its own structure is corrupted)")

    with container:
        try:
            manifest = json.loads(container.read("manifest.json"))
        except Exception as exc:
            raise ValueError(f"could not read manifest.json from container: {exc}")

        k, m = manifest["k"], manifest["m"]
        total = k + m
        min_intact_percent = manifest.get("min_intact_percent", k / total * 100)
        names = set(container.namelist())
        surviving = {}
        bad = []
        for entry in manifest["shards"]:
            if entry["filename"] not in names:
                bad.append((entry["index"], "missing"))
                continue
            try:
                data = container.read(entry["filename"])
            except Exception:
                bad.append((entry["index"], "unreadable in container"))
                continue
            if hashlib.sha256(data).hexdigest() != entry["sha256"]:
                bad.append((entry["index"], "checksum mismatch"))
                continue
            surviving[entry["index"]] = data

    print(f"Archive config: k={k} data, m={m} parity, needs {min_intact_percent:.0f}% of shards intact")
    print(f"Shards intact: {len(surviving)}/{total} (need {k} to fully recover)")
    for idx, reason in bad:
        print(f"  shard {idx}: {reason}")

    if len(surviving) < k:
        raise ValueError(
            f"cannot recover. Only {len(surviving)} of {k} required shards are intact "
            f"(this archive tolerates losing up to {m} of {total} shards, i.e. {m/total*100:.0f}%)."
        )

    data_shards = erasure.decode(surviving, k, m)
    zip_bytes = b"".join(data_shards)[:manifest["original_size"]]

    actual_sha = hashlib.sha256(zip_bytes).hexdigest()
    if actual_sha != manifest["zip_sha256"]:
        raise ValueError("reconstructed archive failed checksum verification, recovery unsuccessful")

    archive_dir = os.path.dirname(os.path.abspath(archive_path))
    archive_base = os.path.splitext(os.path.basename(archive_path))[0]
    extract_dir = os.path.join(archive_dir, archive_base) if output is None else output
    os.makedirs(extract_dir, exist_ok=True)

    zip_path = os.path.join(extract_dir, archive_base + ".zip")
    with open(zip_path, "wb") as f:
        f.write(zip_bytes)
    print(f"Reconstructed archive verified and written to {zip_path}")

    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(extract_dir)
        extracted_names = zf.namelist()
    print(f"Extracted {len(extracted_names)} file(s) to {extract_dir}/: {', '.join(extracted_names)}")
    print("Recovery: 100% of data restored.")
    return extract_dir


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("archive_path", help="the *.narc container produced by narc_zip.py")
    parser.add_argument(
        "output",
        nargs="?",
        default=None,
        help="folder to extract into (default: a new folder named after the archive, next to it)",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    try:
        unpack(args.archive_path, output=args.output)
    except (ValueError, FileNotFoundError) as exc:
        sys.exit(f"error: {exc}")


if __name__ == "__main__":
    main()
