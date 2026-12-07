"""
Generate a CSV with every possible combination of N symbols (default 5) from:
  a–z, Latvian letters (ā č ē ģ ī ķ ļ ņ š ū ž), 0–9, -, _   (lowercase only)

Each row: code,url   e.g.  abč_,ej.uz/abč_
49 symbols total -> 49^5 = 282,475,249 rows (~5.3 GB file) for length 5.

Usage:
    python generate_combinations.py                    # 5 symbols -> combinations.csv
    python generate_combinations.py -n 3 -o test.csv   # smaller test run
"""

import argparse
import itertools
import os
import shutil
import sys
import time

LOWER = "abcdefghijklmnopqrstuvwxyz"
LV_LOWER = "āčēģīķļņšūž"
DIGITS = "0123456789"
EXTRA = "-_"

CHARSET = LOWER + LV_LOWER + DIGITS + EXTRA
PLACEHOLDER = "\x00"  # not part of CHARSET, replaced by each prefix


def estimate_bytes(length: int, url_prefix: str) -> int:
    """Exact UTF-8 size of the output (without header/BOM)."""
    one = sum(1 for c in CHARSET if len(c.encode("utf-8")) == 1)
    two = len(CHARSET) - one
    total = len(CHARSET) ** length
    # Each character position: 'one' chars of 1 byte, 'two' chars of 2 bytes, evenly distributed.
    avg_bytes_per_pos = (one * 1 + two * 2) / len(CHARSET)
    # code + "," + url_prefix + code + newline
    return int(total * (2 * avg_bytes_per_pos * length + len(url_prefix.encode("utf-8")) + 2))


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def main() -> None:
    # Make the Windows console print Latvian letters correctly.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-n", "--length", type=int, default=5, help="symbols per combination (default 5)")
    parser.add_argument("-o", "--output", default="combinations.csv", help="output CSV path")
    parser.add_argument("--url-prefix", default="ej.uz/", help='text before each code in the url column (default "ej.uz/")')
    parser.add_argument("--no-header", action="store_true", help="don't write a header row")
    parser.add_argument("-y", "--yes", action="store_true", help="skip the confirmation prompt")
    args = parser.parse_args()

    n = args.length
    if n < 1:
        sys.exit("Length must be at least 1.")

    total = len(CHARSET) ** n
    size = estimate_bytes(n, args.url_prefix)
    print(f"Symbols: {len(CHARSET)}  ->  {CHARSET}")
    print(f"Combinations of length {n}: {total:,}")
    print(f"Estimated file size: {human(size)}")

    out_dir = os.path.dirname(os.path.abspath(args.output))
    free = shutil.disk_usage(out_dir).free
    if size > free:
        sys.exit(f"Not enough disk space: need ~{human(size)}, have {human(free)} free.")

    if not args.yes and total > 10_000_000:
        if input("Continue? [y/N] ").strip().lower() != "y":
            sys.exit("Aborted.")

    # Speed trick: build one big template block for the last k symbols once,
    # then for every prefix do a C-speed str.replace instead of building
    # billions of strings in Python.
    k = min(3, n)
    prefix_len = n - k
    # Each row: code,url   e.g.  AbČ_,ej.uz/AbČ_
    url_prefix = args.url_prefix
    template = "".join(
        PLACEHOLDER + "".join(s) + "," + url_prefix + PLACEHOLDER + "".join(s) + "\n"
        for s in itertools.product(CHARSET, repeat=k)
    )
    rows_per_block = len(CHARSET) ** k

    written = 0
    start = time.time()
    last_report = start

    # utf-8-sig adds a BOM so Excel/LibreOffice show Latvian letters correctly.
    with open(args.output, "w", encoding="utf-8-sig", newline="") as f:
        if not args.no_header:
            f.write("combination,url\n")
        for prefix in itertools.product(CHARSET, repeat=prefix_len):
            f.write(template.replace(PLACEHOLDER, "".join(prefix)))
            written += rows_per_block

            now = time.time()
            if now - last_report >= 5:
                pct = written / total * 100
                rate = written / (now - start)
                eta = (total - written) / rate
                print(f"\r{pct:6.2f}%  {written:,}/{total:,}  ETA {eta/60:.1f} min   ", end="", flush=True)
                last_report = now

    print(f"\rDone: {written:,} rows written to {args.output} in {(time.time()-start)/60:.1f} min.        ")


if __name__ == "__main__":
    main()
