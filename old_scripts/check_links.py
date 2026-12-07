"""
Check every link in a combinations CSV (columns: combination,url) and keep only
the ones that do NOT return 404.

- Sends a HEAD request to each link and does NOT follow redirects, so it only
  asks ej.uz whether the short code exists and never visits the target sites.
- Rate-limited (default 5 requests/second) so it doesn't overload the server.
- Can be stopped (Ctrl+C) and resumed: just run the same command again.

Output files:
  <output>          rows whose link exists (anything except 404), plus status code and
                    target (the page the link opens, from ej.uz's redirect)
  <output>.errors   rows that still failed after retries (timeouts etc.), to re-check later
  <output>.progress how many input rows are done (used for resuming)

Usage:
    python check_links.py combinations_4.csv                       # -> combinations_4_found.csv
    python check_links.py combinations_4.csv -o found.csv --rate 2 --workers 2
"""

import argparse
import csv
import http.client
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, urlsplit

USER_AGENT = "link-checker/1.0"

# About half of the codes made only of these exist; codes with Latvian letters or - _ are rare.
BASIC_CHARS = set("abcdefghijklmnopqrstuvwxyz0123456789")

# The repo root (this script lives in old_scripts/, the data files in the root).
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def find_input(path: str) -> str:
    """Use the path as given if it exists, otherwise look for it in the repo root."""
    if os.path.exists(path) or os.path.isabs(path):
        return path
    in_root = os.path.join(ROOT, path)
    return in_root if os.path.exists(in_root) else path


class RateLimiter:
    """Shared limiter: at most `rate` requests per second across all threads."""

    def __init__(self, rate: float):
        self.interval = 1.0 / rate
        self.next_time = time.monotonic()
        self.lock = threading.Lock()

    def wait(self) -> None:
        with self.lock:
            now = time.monotonic()
            if self.next_time < now:
                self.next_time = now
            sleep_for = self.next_time - now
            self.next_time += self.interval
        if sleep_for > 0:
            time.sleep(sleep_for)

    def pause(self, seconds: float) -> None:
        """Push everyone back (used when the server says 429 / too many requests)."""
        with self.lock:
            self.next_time = max(self.next_time, time.monotonic() + seconds)


_local = threading.local()


def get_conn(scheme: str, host: str, timeout: float) -> http.client.HTTPConnection:
    """One keep-alive connection per thread per host."""
    key = (scheme, host)
    conns = getattr(_local, "conns", None)
    if conns is None:
        conns = _local.conns = {}
    conn = conns.get(key)
    if conn is None:
        cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
        conn = conns[key] = cls(host, timeout=timeout)
    return conn


def drop_conn(scheme: str, host: str) -> None:
    conn = getattr(_local, "conns", {}).pop((scheme, host), None)
    if conn is not None:
        conn.close()


def to_full_url(url: str) -> str:
    return url if url.startswith(("http://", "https://")) else "https://" + url


def check(url: str, limiter: RateLimiter, retries: int, timeout: float):
    """Return (HTTP status code, page the link opens), or None if it failed after all retries."""
    parts = urlsplit(to_full_url(url))
    path = quote(parts.path or "/", safe="/-_.~")  # encodes Latvian letters (ā -> %C4%81)

    for attempt in range(retries + 1):
        limiter.wait()
        try:
            conn = get_conn(parts.scheme, parts.netloc, timeout)
            conn.request("HEAD", path, headers={"User-Agent": USER_AGENT})
            resp = conn.getresponse()
            resp.read()
            status = resp.status

            if status == 429 or status >= 500:
                retry_after = resp.getheader("Retry-After")
                wait = float(retry_after) if retry_after and retry_after.isdigit() else 5 * (attempt + 1)
                limiter.pause(wait)
                continue
            return status, resp.getheader("Location", "")
        except (OSError, http.client.HTTPException):
            drop_conn(parts.scheme, parts.netloc)
            time.sleep(2 * (attempt + 1))
    return None


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("input", nargs="?", default="combinations_4.csv",
                        help="CSV with columns combination,url (default: combinations_4.csv)")
    parser.add_argument("-o", "--output", help="output CSV (default: <input>_found.csv)")
    parser.add_argument("--rate", type=float, default=5, help="max requests per second (default 5)")
    parser.add_argument("--workers", type=int, default=4, help="parallel connections (default 4)")
    parser.add_argument("--retries", type=int, default=3, help="retries per link on errors (default 3)")
    parser.add_argument("--timeout", type=float, default=15, help="seconds per request (default 15)")
    parser.add_argument("--batch", type=int, default=500, help="rows per checkpoint (default 500)")
    parser.add_argument("--basic", action="store_true",
                        help="only check codes made of a-z and 0-9 (29%% of the rows, where most links are)")
    args = parser.parse_args()
    args.input = find_input(args.input)

    def wanted(code: str) -> bool:
        return not args.basic or set(code) <= BASIC_CHARS

    output = args.output or os.path.splitext(args.input)[0] + ("_basic" if args.basic else "") + "_found.csv"
    errors_path = output + ".errors"
    progress_path = output + ".progress"

    done = 0
    if os.path.exists(progress_path):
        with open(progress_path) as f:
            done = int(f.read().strip() or 0)

    # Count the rows, and how many of the remaining ones will be checked, for the progress display.
    with open(args.input, encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        code_col = next(reader).index("combination")
        total = todo = 0
        for row in reader:
            total += 1
            if total > done and wanted(row[code_col]):
                todo += 1

    if done >= total or not todo:
        print(f"Already finished: {output}")
        return
    if done:
        print(f"Resuming after {done:,} rows.")
    eta_hours = todo / args.rate / 3600
    print(f"Links to check: {todo:,}  at {args.rate:g}/s  ->  about {eta_hours:.1f} hours")

    limiter = RateLimiter(args.rate)
    mode = "a" if done else "w"
    found = errored = 0
    start = time.time()

    with open(args.input, encoding="utf-8-sig", newline="") as fin, \
         open(output, mode, encoding="utf-8-sig" if mode == "w" else "utf-8", newline="") as fout, \
         open(errors_path, mode, encoding="utf-8", newline="") as ferr, \
         ThreadPoolExecutor(max_workers=args.workers) as pool:

        reader = csv.reader(fin)
        header = next(reader)
        url_col = header.index("url")
        out = csv.writer(fout)
        err = csv.writer(ferr)
        if mode == "w":
            out.writerow(header + ["status", "target"])
            err.writerow(header)

        for _ in range(done):  # skip already-checked rows
            next(reader)

        processed = done
        checked = 0
        try:
            while True:
                batch = [row for _, row in zip(range(args.batch), reader)]
                if not batch:
                    break
                to_check = [row for row in batch if wanted(row[code_col])]
                statuses = list(pool.map(
                    lambda row: check(row[url_col], limiter, args.retries, args.timeout), to_check))

                for row, result in zip(to_check, statuses):
                    if result is None:
                        err.writerow(row)
                        errored += 1
                    elif result[0] != 404:
                        out.writerow(row + list(result))
                        found += 1

                processed += len(batch)
                checked += len(to_check)
                fout.flush()
                ferr.flush()
                with open(progress_path, "w") as f:
                    f.write(str(processed))

                rate = checked / (time.time() - start)
                eta = (todo - checked) / rate / 3600 if rate else 0
                print(f"\r{checked / todo * 100:6.2f}%  {checked:,}/{todo:,}  "
                      f"found {found:,}  errors {errored:,}  {rate:.1f}/s  ETA {eta:.1f} h   ",
                      end="", flush=True)
        except KeyboardInterrupt:
            print(f"\nStopped. {processed:,} rows done; run the same command again to resume.")
            pool.shutdown(wait=False, cancel_futures=True)
            return

    print(f"\nDone. {found:,} existing links written to {output}.")
    if errored:
        print(f"{errored:,} links failed after retries; see {errors_path} "
              f"(you can run this script on that file to re-check them).")


if __name__ == "__main__":
    main()
