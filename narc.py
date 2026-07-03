#!/usr/bin/env python3
"""NARC -- N-way Archive Redundancy Checker.

One entry point that figures out which direction to go:
  - given a single .narc archive (optionally + an output folder): extract it
  - given anything else (multiple paths, or one file/folder that isn't a
    .narc archive): compress it into a new .narc

Usage:
    python narc.py backup.narc                       # extract
    python narc.py backup.narc some/other/folder      # extract into folder
    python narc.py file1.txt file2.jpg -o backup      # compress
    python narc.py my_folder/ -o backup               # compress
    python narc.py bigfile.iso -o backup --shard-size 4MB --min-intact-percent 33

See narc_zip.py / narc_unzip.py for the full set of compress-side tuning
flags and extract-side behavior; this script is a thin dispatcher over both.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import narc_zip
import narc_unzip


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "paths",
        nargs="+",
        help="a .narc archive (extract) or files/folders to protect (compress)",
    )
    parser.add_argument(
        "-o", "--output",
        default=None,
        help="extraction folder (extract mode) or archive base name, default 'archive' (compress mode)",
    )
    parser.add_argument("--shard-size", type=narc_zip.parse_size, default="1MB", help="compress mode: see narc_zip.py")
    parser.add_argument("--min-intact-percent", type=float, default=50.0, help="compress mode: see narc_zip.py")
    parser.add_argument("--data-shards", type=int, default=None, help="compress mode: see narc_zip.py")
    parser.add_argument("--parity-shards", type=int, default=None, help="compress mode: see narc_zip.py")
    return parser.parse_args()


def main():
    args = parse_args()
    first = args.paths[0]

    if len(args.paths) <= 2 and narc_unzip.is_narc_archive(first):
        output = args.output
        if len(args.paths) == 2:
            if output is not None:
                sys.exit("error: give the output folder either as a second argument or via -o/--output, not both")
            output = args.paths[1]
        try:
            narc_unzip.unpack(first, output=output)
        except (ValueError, FileNotFoundError) as exc:
            sys.exit(f"error: {exc}")
        return

    try:
        narc_zip.pack(
            args.paths,
            output=args.output or "archive",
            shard_size=args.shard_size,
            min_intact_percent=args.min_intact_percent,
            data_shards=args.data_shards,
            parity_shards=args.parity_shards,
        )
    except (ValueError, FileNotFoundError) as exc:
        sys.exit(f"error: {exc}")


if __name__ == "__main__":
    main()
