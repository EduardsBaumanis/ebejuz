"""
Build the link list for the "Nākamais ej.uz" website (docs/index.html).

A static website (GitHub Pages) can't check ej.uz links itself: browsers don't let
a page read another site's status codes or headers. So this script does the
checking on your computer and saves the good links to docs/links.json, which
the website then shows in random order.

It picks RANDOM codes and keeps a link only if:
  - ej.uz doesn't return 404 for it
  - the target site allows being shown in a frame (X-Frame-Options / CSP frame-ancestors)
  - the target works over https:// (GitHub Pages is HTTPS; browsers won't show
    http:// pages inside it) - for http:// links the https:// version is tried
  - the target doesn't return an error, isn't a download and actually responds
  - it isn't a file-sharing link (Google Docs/Drive, Dropbox, ...), which often
    point to documents meant to stay private (--include-file-shares to keep them)

Links that work but can't be shown in a frame (the site forbids it, or it only
works over http://) are saved separately to docs/blocked.json; the website lists
them on blocked.html, where they open in their own tab.

Run it again any time to add more links; codes already checked are skipped
(remembered in build_checked.txt, which is not published).

Usage:
    python build_links.py                 # add 100 links
    python build_links.py --count 500     # add 500 links
"""

import argparse
import http.client
import json
import os
import random
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from urllib.parse import quote, urljoin, urlsplit

from check_links import RateLimiter
from generate_combinations import CHARSET

HERE = os.path.dirname(os.path.abspath(__file__))
LINKS_PATH = os.path.join(HERE, "docs", "links.json")
BLOCKED_PATH = os.path.join(HERE, "docs", "blocked.json")  # work, but can't be shown in a frame
CHECKED_PATH = os.path.join(HERE, "build_checked.txt")

EJUZ_USER_AGENT = "link-checker/1.0"
# Target sites are requested the way a browser would load them, so they answer the same way.
BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
    "Accept-Language": "lv,en;q=0.8",
}
VIEWABLE_TYPES = ("text/", "image/", "video/", "audio/", "application/pdf", "application/xhtml+xml")
FILE_SHARE_DOMAINS = (
    "docs.google.com", "drive.google.com", "dropbox.com", "dropboxusercontent.com",
    "onedrive.live.com", "1drv.ms", "sharepoint.com", "box.com", "wetransfer.com", "we.tl",
    "mega.nz", "mega.co.nz", "icloud.com", "files.fm", "mediafire.com",
)


# --- target checks ------------------------------------------------------------

def frame_blocked(headers) -> str | None:
    """Why a browser would refuse to show this page in a frame on another site, or None."""
    has_frame_ancestors = False
    for csp in headers.get_all("Content-Security-Policy") or []:
        for directive in csp.split(";"):
            parts = directive.strip().lower().split()
            if parts and parts[0] == "frame-ancestors":
                has_frame_ancestors = True
                if not any(s in ("*", "https:") for s in parts[1:]):
                    return "frame blocked (CSP)"
    if has_frame_ancestors:  # frame-ancestors overrides X-Frame-Options
        return None
    xfo = (headers.get("X-Frame-Options") or "").lower()
    if "deny" in xfo or "sameorigin" in xfo:
        return "frame blocked (X-Frame-Options)"
    return None


def check_viewable(url: str, timeout: float):
    """Load url (following redirects). Returns (ok, reason, final_url)."""
    safe_url = quote(url, safe=":/?#[]@!$&'()*+,;=%~")
    req = urllib.request.Request(safe_url, headers=BROWSER_HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # body is never read
            headers, final_url = resp.headers, resp.geturl()
    except urllib.error.HTTPError as e:
        return False, f"target {e.code}", None
    except (OSError, http.client.HTTPException, ValueError):
        return False, "no response", None

    reason = frame_blocked(headers)
    if reason:
        return False, reason, final_url
    if "attachment" in (headers.get("Content-Disposition") or "").lower():
        return False, "download", final_url
    ctype = (headers.get("Content-Type") or "").lower()
    if ctype and not ctype.startswith(VIEWABLE_TYPES):
        return False, "not viewable", final_url
    return True, "", final_url


def classify(target: str, timeout: float):
    """Decide what to do with a link's target. Returns (kind, url, reason):

    ("show", https_url, "")       can be shown in the website's frame
    ("blocked", url, "frame"|"http")  works, but only in its own tab: the site forbids
                                  frames, or it only works over http:// (browsers won't
                                  show http:// pages inside an https:// site)
    ("skip", None, reason)        dead, error, download, ...
    """
    candidates = [target]
    if target.lower().startswith("http://"):
        candidates.append("https://" + target[len("http://"):])
    blocked = None
    reason = ""
    for url in candidates:
        ok, reason, final_url = check_viewable(url, timeout)
        if ok and final_url.lower().startswith("https://"):
            return "show", final_url, ""
        if blocked is None:
            if ok:
                blocked = (final_url, "http")
            elif reason.startswith("frame blocked"):
                blocked = (final_url, "frame")
    if blocked:
        return "blocked", blocked[0], blocked[1]
    return "skip", None, reason


def is_file_share(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in FILE_SHARE_DOMAINS)


# --- ej.uz check --------------------------------------------------------------

_local = threading.local()


def probe(base: str, code: str, limiter: RateLimiter, retries: int = 3):
    """HEAD the short link without following redirects. Returns (status, location) or (None, None)."""
    parts = urlsplit(base)
    path = quote(parts.path + code, safe="/-_.~")
    for attempt in range(retries + 1):
        limiter.wait()
        try:
            conn = getattr(_local, "conn", None)
            if conn is None:
                cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
                conn = _local.conn = cls(parts.netloc, timeout=15)
            conn.request("HEAD", path, headers={"User-Agent": EJUZ_USER_AGENT})
            resp = conn.getresponse()
            resp.read()
            if resp.status == 429 or resp.status >= 500:
                retry_after = resp.getheader("Retry-After")
                limiter.pause(float(retry_after) if retry_after and retry_after.isdigit() else 5 * (attempt + 1))
                continue
            location = resp.getheader("Location")
            return resp.status, urljoin(base + code, location) if location else None
        except (OSError, http.client.HTTPException):
            if getattr(_local, "conn", None) is not None:
                _local.conn.close()
            _local.conn = None
    return None, None


# --- main ---------------------------------------------------------------------

class Builder:
    def __init__(self, args):
        self.args = args
        self.base = args.base.rstrip("/") + "/"
        self.total = len(CHARSET) ** args.length
        self.limiter = RateLimiter(args.rate)
        self.lock = threading.Lock()
        self.stop = threading.Event()

        self.checked = set()
        if os.path.exists(CHECKED_PATH):
            with open(CHECKED_PATH, encoding="utf-8") as f:
                self.checked = {line.strip() for line in f if line.strip()}
        self.links = self.load(LINKS_PATH)
        self.blocked = self.load(BLOCKED_PATH)
        self.start_count = len(self.links)
        self.stats = {"checked": 0, "404": 0, "blocked": 0, "skipped": 0, "added": 0, "errors": 0}
        self.checked_file = open(CHECKED_PATH, "a", encoding="utf-8")

    def random_code(self) -> str | None:
        with self.lock:
            if len(self.checked) >= self.total:
                return None
            while True:
                i = random.randrange(self.total)
                chars = []
                for _ in range(self.args.length):
                    i, r = divmod(i, len(CHARSET))
                    chars.append(CHARSET[r])
                code = "".join(chars)
                if code not in self.checked:
                    self.checked.add(code)  # reserve it so no other thread takes it
                    return code

    @staticmethod
    def load(path: str) -> list:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return json.load(f).get("links", [])
        return []

    @staticmethod
    def save(path: str, links: list) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                       "links": links}, f, ensure_ascii=False, indent=0)
        os.replace(tmp, path)

    def worker(self) -> None:
        while not self.stop.is_set():
            code = self.random_code()
            if code is None:
                self.stop.set()
                return
            status, location = probe(self.base, code, self.limiter)
            if status is None:  # network trouble: forget it so it can be tried again later
                with self.lock:
                    self.checked.discard(code)
                    self.stats["errors"] += 1
                continue

            kind, url, reason = "skip", None, ""
            if status != 404 and location and (self.args.include_file_shares or not is_file_share(location)):
                kind, url, reason = classify(location, self.args.timeout)
                if url and not self.args.include_file_shares and is_file_share(url):
                    kind = "skip"

            with self.lock:
                self.checked_file.write(code + "\n")
                self.checked_file.flush()
                self.stats["checked"] += 1
                if status == 404:
                    self.stats["404"] += 1
                elif kind == "blocked":
                    self.blocked.append({"code": code, "url": url, "reason": reason})
                    self.stats["blocked"] += 1
                    self.save(BLOCKED_PATH, self.blocked)
                elif kind == "skip":
                    self.stats["skipped"] += 1
                elif self.stats["added"] < self.args.count:
                    self.links.append({"code": code, "url": url})
                    self.stats["added"] += 1
                    self.save(LINKS_PATH, self.links)
                if self.stats["added"] >= self.args.count:
                    self.stop.set()

    def run(self) -> None:
        print(f"Links in list: {self.start_count:,}. Adding {self.args.count:,} more "
              f"(random codes, {self.args.rate:g} checks/s to ej.uz). Ctrl+C stops safely.", flush=True)
        threads = [threading.Thread(target=self.worker, daemon=True) for _ in range(self.args.workers)]
        for t in threads:
            t.start()
        try:
            while any(t.is_alive() for t in threads):
                for t in threads:
                    t.join(timeout=1)
                s = self.stats
                print(f"\rchecked {s['checked']:,}  404 {s['404']:,}  no frame {s['blocked']:,}  "
                      f"dead/other {s['skipped']:,}  added {s['added']:,}/{self.args.count:,}   ",
                      end="", flush=True)
        except KeyboardInterrupt:
            print("\nStopping...", flush=True)
            self.stop.set()
            for t in threads:
                t.join(timeout=self.args.timeout * 2 + 5)
        with self.lock:
            self.save(LINKS_PATH, self.links)
            self.save(BLOCKED_PATH, self.blocked)
            self.checked_file.close()
        print(f"\nDone. docs/links.json has {len(self.links):,} links, "
              f"docs/blocked.json has {len(self.blocked):,} links that only open in their own tab.")


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--count", type=int, default=100, help="how many links to add (default 100)")
    parser.add_argument("--rate", type=float, default=5, help="max checks per second to ej.uz (default 5)")
    parser.add_argument("--workers", type=int, default=8,
                        help="links checked in parallel; target sites are slow to answer (default 8)")
    parser.add_argument("--timeout", type=float, default=8, help="seconds to wait for a target site (default 8)")
    parser.add_argument("--length", type=int, default=4, help="code length (default 4)")
    parser.add_argument("--include-file-shares", action="store_true",
                        help="also keep Google Docs/Drive, Dropbox, OneDrive, ... links")
    parser.add_argument("--base", default="https://ej.uz/", help=argparse.SUPPRESS)  # for testing
    Builder(parser.parse_args()).run()


if __name__ == "__main__":
    main()
