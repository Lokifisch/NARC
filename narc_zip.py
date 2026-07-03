#!/usr/bin/env python3
"""NARC -- N-way Archive Redundancy Checker.

Zip input files/folders, then split the archive into RAID-style redundant
shards. The checksum in every shard narcs on corruption the moment it
happens, and the parity shards mean it doesn't matter.

Usage:
    python narc_zip.py file1.txt file2.jpg -o backup
    python narc_zip.py my_folder/ notes.txt -o code_backup
    python narc_zip.py bigfile.iso -o backup --shard-size 4MB
    python narc_zip.py bigfile.iso -o backup --min-intact-percent 33
    python narc_zip.py bigfile.iso -o backup --data-shards 6 --parity-shards 2

Folders are added recursively (their full subtree, preserving structure)
before compression, so compression and RAID-splitting happen on the single
resulting zip rather than per-file.

By default the number of data shards (k) scales with the total archive
size (one shard per --shard-size, default 1MB), so a 10-byte input and a
10GB input both get a sensible, non-wasteful shard count. The number of
parity shards (m) then defaults to whatever satisfies
--min-intact-percent (default 50: at least half of all shards must
survive for full recovery). --data-shards / --parity-shards, if given,
override the automatic values directly.

Output: a single container file "<output>.narc" holding the data + parity
shards and a manifest.json "config" describing k, m and everything else
needed to reconstruct the archive. narc_unzip.py reads that manifest and
adapts its behavior to it automatically -- it never needs to be told k, m
or the recovery threshold, since every .narc carries its own.
"""
import argparse
import hashlib
import io
import json
import math
import os
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import narc_erasure as erasure

MAX_TOTAL_SHARDS = 256  # GF(256) ceiling: k + m can never exceed this
MAX_AUTO_SHARDS = 128  # cap on auto-derived k, so m can still fit under the ceiling


def add_to_zip(zf, path):
    if os.path.isdir(path):
        parent = os.path.dirname(os.path.normpath(path)) or "."
        for root, _dirs, files in os.walk(path):
            for name in files:
                full = os.path.join(root, name)
                zf.write(full, arcname=os.path.relpath(full, parent))
    else:
        zf.write(path, arcname=os.path.basename(path))


def parse_size(text):
    text = text.strip().upper()
    units = {"B": 1, "K": 1024, "KB": 1024, "M": 1024**2, "MB": 1024**2, "G": 1024**3, "GB": 1024**3}
    for suffix in sorted(units, key=len, reverse=True):
        if text.endswith(suffix) and text[: -len(suffix)].strip():
            try:
                value = float(text[: -len(suffix)].strip()) * units[suffix]
                return max(1, int(value))
            except ValueError:
                break
    try:
        return max(1, int(text))
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid size: {text!r} (examples: 1MB, 512K, 2048)")


def pack(paths, output="archive", shard_size=1024 * 1024, min_intact_percent=50.0,
         data_shards=None, parity_shards=None):
    """Zip `paths` and write a redundant "<output>.narc" container. Returns the output path."""
    if not 0 < min_intact_percent < 100:
        raise ValueError("min_intact_percent must be between 0 and 100 (exclusive)")
    if data_shards is not None and data_shards < 1:
        raise ValueError("data_shards must be at least 1")
    if parity_shards is not None and parity_shards < 1:
        raise ValueError("parity_shards must be at least 1 (need redundancy to recover anything)")

    for path in paths:
        if not os.path.exists(path):
            raise FileNotFoundError(f"no such file or folder: {path}")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in paths:
            add_to_zip(zf, path)
    zip_bytes = buf.getvalue()
    original_size = len(zip_bytes)
    if original_size == 0:
        raise ValueError("nothing to archive")

    if data_shards is not None:
        k = data_shards
    else:
        k = max(1, min(MAX_AUTO_SHARDS, math.ceil(original_size / shard_size)))

    if parity_shards is not None:
        m = parity_shards
    else:
        fraction_intact = min_intact_percent / 100
        m = max(1, round(k * (1 - fraction_intact) / fraction_intact))

    if k + m > MAX_TOTAL_SHARDS:
        raise ValueError(
            f"k + m = {k + m} exceeds the maximum of {MAX_TOTAL_SHARDS} shards; "
            "use a larger shard_size, a smaller data_shards, or a higher min_intact_percent"
        )

    real_shard_size = -(-original_size // k)  # ceil division
    padded = zip_bytes + bytes(real_shard_size * k - original_size)
    data_shard_bytes = [padded[i * real_shard_size:(i + 1) * real_shard_size] for i in range(k)]

    all_shards = erasure.encode(data_shard_bytes, k, m)

    width = max(2, len(str(len(all_shards) - 1)))
    shard_meta = []
    for idx, shard in enumerate(all_shards):
        shard_meta.append({
            "index": idx,
            "filename": f"shard_{idx:0{width}d}.bin",
            "sha256": hashlib.sha256(shard).hexdigest(),
            "kind": "data" if idx < k else "parity",
        })

    manifest = {
        "format": "NARC",
        "version": 1,
        "k": k,
        "m": m,
        "min_intact_percent": round(k / (k + m) * 100, 2),
        "shard_size": real_shard_size,
        "original_size": original_size,
        "zip_sha256": hashlib.sha256(zip_bytes).hexdigest(),
        "files": [os.path.basename(p) for p in paths],
        "shards": shard_meta,
    }

    out_path = f"{output}.narc"
    with zipfile.ZipFile(out_path, "w") as container:
        container.writestr("manifest.json", json.dumps(manifest, indent=2))
        for idx, shard in enumerate(all_shards):
            # ZIP_STORED (no compression): shard bytes are already the output
            # of erasure coding / a compressed zip, and storing them raw
            # keeps any future corruption localized to its own byte range
            # instead of cascading through a deflate stream.
            container.writestr(shard_meta[idx]["filename"], shard, compress_type=zipfile.ZIP_STORED)

    total = k + m
    tolerance = m / total * 100
    print(f"Wrote {total} shards ({k} data + {m} parity, ~{real_shard_size} bytes each) into {out_path}")
    print(
        f"Needs {manifest['min_intact_percent']:.0f}% of shards intact to rebuild "
        f"(tolerates losing up to {m} of {total}, i.e. {tolerance:.0f}%)."
    )
    return out_path


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="+", help="files and/or folders to zip and protect")
    parser.add_argument("-o", "--output", default="archive", help="output base name (default: archive)")
    parser.add_argument(
        "--shard-size",
        type=parse_size,
        default="1MB",
        help="target size per data shard, used to auto-derive --data-shards from the archive's "
        "total size (default: 1MB). Accepts suffixes like 512K, 4MB, 2GB.",
    )
    parser.add_argument(
        "--min-intact-percent",
        type=float,
        default=50.0,
        help="percentage of total shards that must survive for full recovery (default: 50, "
        "meaning half of all shards can be lost/corrupted). Lower = more parity/safety, "
        "higher = less overhead/less safety. Used to auto-derive --parity-shards.",
    )
    parser.add_argument(
        "--data-shards",
        type=int,
        default=None,
        help="explicit number of data shards, k (overrides --shard-size auto-sizing)",
    )
    parser.add_argument(
        "--parity-shards",
        type=int,
        default=None,
        help="explicit number of parity shards, m (overrides --min-intact-percent auto-sizing)",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    try:
        pack(
            args.files,
            output=args.output,
            shard_size=args.shard_size,
            min_intact_percent=args.min_intact_percent,
            data_shards=args.data_shards,
            parity_shards=args.parity_shards,
        )
    except (ValueError, FileNotFoundError) as exc:
        sys.exit(f"error: {exc}")


if __name__ == "__main__":
    main()
