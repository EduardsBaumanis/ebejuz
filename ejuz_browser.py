"""
"Nākamais ej.uz" – a small local website for walking through ej.uz short links.

The page has a banner with a "Nākamais ej.uz" button. Each click checks the next
code in the list (same order as combinations_4.csv: aaaa, aaab, ...) and shows the
first link that can actually be displayed below the banner. Skipped:
  - codes that return 404 on ej.uz
  - target sites that forbid being shown in a frame (X-Frame-Options / CSP frame-ancestors)
  - targets that return an error (4xx/5xx), don't respond, or are file downloads

Why a local server: a web page can't see another site's HTTP status or headers
(browser security), so this script does the checking and serves the page.

- ej.uz is checked with HEAD requests, at most 5 per second (--rate).
- For codes that exist, the target page is requested once to read its headers.
- Remembers where it stopped (ejuz_state.json), so the next run continues there.
- Every existing link is saved to ejuz_found.csv, with whether it could be shown.

Usage:
    python ejuz_browser.py            # opens http://127.0.0.1:8000 in your browser
    python ejuz_browser.py --port 8080 --length 4
"""

import argparse
import csv
import http.client
import json
import os
import sys
import threading
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, urljoin, urlsplit

from check_links import RateLimiter
from generate_combinations import CHARSET

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.path.join(HERE, "ejuz_state.json")
FOUND_PATH = os.path.join(HERE, "ejuz_found.csv")
USER_AGENT = "link-checker/1.0"
# Target sites are requested the way the browser will load them, so they answer the same way.
BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
    "Accept-Language": "lv,en;q=0.8",
}
VIEWABLE_TYPES = ("text/", "image/", "video/", "audio/", "application/pdf", "application/xhtml+xml")


def frame_blocked(headers) -> str | None:
    """Why the browser would refuse to show this response in a frame, or None if it's allowed."""
    has_frame_ancestors = False
    for csp in headers.get_all("Content-Security-Policy") or []:
        for directive in csp.split(";"):
            parts = directive.strip().lower().split()
            if parts and parts[0] == "frame-ancestors":
                has_frame_ancestors = True
                sources = parts[1:]
                if not any(s in ("*", "http:") or "127.0.0.1" in s for s in sources):
                    return "neļauj rādīt rāmī (CSP)"
    if has_frame_ancestors:  # frame-ancestors overrides X-Frame-Options
        return None
    xfo = (headers.get("X-Frame-Options") or "").lower()
    if "deny" in xfo or "sameorigin" in xfo:
        return "neļauj rādīt rāmī (X-Frame-Options)"
    return None


def check_viewable(url: str, timeout: float = 10):
    """Load the target (following redirects) and decide whether it can be shown in the frame.

    Returns (visible, reason, final_url).
    """
    safe_url = quote(url, safe=":/?#[]@!$&'()*+,;=%~")
    req = urllib.request.Request(safe_url, headers=BROWSER_HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # body is never read
            headers, final_url = resp.headers, resp.geturl()
    except urllib.error.HTTPError as e:
        return False, f"lapa atgriež {e.code}", None
    except (OSError, http.client.HTTPException, ValueError):
        return False, "lapa neatbild", None

    reason = frame_blocked(headers)
    if reason:
        return False, reason, final_url
    if "attachment" in (headers.get("Content-Disposition") or "").lower():
        return False, "faila lejupielāde", final_url
    ctype = (headers.get("Content-Type") or "").lower()
    if ctype and not ctype.startswith(VIEWABLE_TYPES):
        return False, f"nav skatāms saturs ({ctype.split(';')[0]})", final_url
    return True, "", final_url


class Walker:
    """Keeps the current position in the list and checks links one at a time."""

    def __init__(self, base: str, length: int, rate: float):
        self.base = base.rstrip("/") + "/"
        self.length = length
        self.total = len(CHARSET) ** length
        self.limiter = RateLimiter(rate)
        self.lock = threading.Lock()
        self.conn = None
        self.index = 0
        if os.path.exists(STATE_PATH):
            with open(STATE_PATH, encoding="utf-8") as f:
                state = json.load(f)
            if state.get("length") == length:
                self.index = state.get("index", 0)

    # --- list position <-> code ------------------------------------------
    def code_at(self, i: int) -> str:
        chars = []
        for _ in range(self.length):
            i, r = divmod(i, len(CHARSET))
            chars.append(CHARSET[r])
        return "".join(reversed(chars))

    def index_of(self, code: str) -> int:
        if len(code) != self.length or any(c not in CHARSET for c in code):
            raise ValueError(f"Kodam jābūt {self.length} simbolus garam, tikai no: {CHARSET}")
        i = 0
        for c in code:
            i = i * len(CHARSET) + CHARSET.index(c)
        return i

    def save(self) -> None:
        with open(STATE_PATH, "w", encoding="utf-8") as f:
            json.dump({"index": self.index, "length": self.length}, f)

    # --- checking ---------------------------------------------------------
    def probe(self, code: str, retries: int = 3):
        """HEAD the short link. Returns (status, location) or (None, None) on failure."""
        parts = urlsplit(self.base)
        path = quote(parts.path + code, safe="/-_.~")
        for attempt in range(retries + 1):
            self.limiter.wait()
            try:
                if self.conn is None:
                    cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
                    self.conn = cls(parts.netloc, timeout=15)
                self.conn.request("HEAD", path, headers={"User-Agent": USER_AGENT})
                resp = self.conn.getresponse()
                resp.read()
                if resp.status == 429 or resp.status >= 500:
                    retry_after = resp.getheader("Retry-After")
                    self.limiter.pause(float(retry_after) if retry_after and retry_after.isdigit()
                                       else 5 * (attempt + 1))
                    continue
                location = resp.getheader("Location")
                return resp.status, urljoin(self.base + code, location) if location else None
            except (OSError, http.client.HTTPException):
                if self.conn is not None:
                    self.conn.close()
                self.conn = None
        return None, None

    def step(self) -> dict:
        """Check the link at the current position and move forward (unless it failed)."""
        with self.lock:
            if self.index >= self.total:
                return {"done": True, "index": self.index, "total": self.total}
            code = self.code_at(self.index)
            status, target = self.probe(code)
            result = {"code": code, "url": self.base + code, "status": status,
                      "target": target, "index": self.index, "total": self.total}
            if status is None:  # network trouble: stay on this code so it's retried
                return result
            if status != 404:
                if target is None:  # no redirect: the ej.uz page itself would be shown
                    self.limiter.wait()
                visible, reason, final_url = check_viewable(target or self.base + code)
                result.update(visible=visible, reason=reason, show=final_url or target or self.base + code)
                new_file = not os.path.exists(FOUND_PATH)
                with open(FOUND_PATH, "a", encoding="utf-8-sig" if new_file else "utf-8", newline="") as f:
                    w = csv.writer(f)
                    if new_file:
                        w.writerow(["combination", "url", "status", "target", "visible", "reason"])
                    w.writerow([code, self.base + code, status, target or "", "yes" if visible else "no", reason])
            self.index += 1
            self.save()
            result["index"] = self.index
            return result

    def goto(self, code: str) -> dict:
        with self.lock:
            self.index = self.index_of(code)
            self.save()
            return self.state()

    def state(self) -> dict:
        nxt = self.code_at(self.index) if self.index < self.total else None
        return {"index": self.index, "total": self.total, "next": nxt}


PAGE = """<!DOCTYPE html>
<html lang="lv">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Nākamais ej.uz</title>
<style>
  * { box-sizing: border-box; }
  html, body { margin: 0; height: 100%; font-family: system-ui, -apple-system, "Segoe UI", sans-serif; }
  body { display: flex; flex-direction: column; background: #f4f4f2; color: #1c1c1c; }
  header {
    display: flex; align-items: center; gap: 16px; padding: 10px 16px;
    background: #1d2a3a; color: #fff; box-shadow: 0 1px 4px rgba(0,0,0,.25); z-index: 1;
  }
  .brand { font-weight: 700; font-size: 18px; letter-spacing: .2px; white-space: nowrap; }
  .info { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
  .current { font-size: 15px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .current a { color: #9cc7ff; }
  .status { font-size: 13px; color: #b9c3cf; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .status.error { color: #ffb4a8; }
  form { display: flex; gap: 6px; }
  input {
    width: 120px; padding: 7px 9px; border-radius: 6px; border: 1px solid #4a5a6e;
    background: #24344a; color: #fff; font: inherit; font-size: 14px;
  }
  input::placeholder { color: #8e9bab; }
  .ghost {
    padding: 7px 12px; border-radius: 6px; border: 1px solid #4a5a6e; background: transparent;
    color: #fff; font: inherit; font-size: 14px; cursor: pointer; text-decoration: none; white-space: nowrap;
  }
  .ghost:hover { background: #2b3d55; }
  .ghost[aria-disabled="true"] { opacity: .4; pointer-events: none; }
  #next {
    padding: 10px 20px; border: 0; border-radius: 8px; background: #f2b632; color: #1d1d1d;
    font: inherit; font-weight: 700; font-size: 16px; cursor: pointer; white-space: nowrap; min-width: 170px;
  }
  #next:hover { background: #ffc94d; }
  #next.searching { background: #e8e8e8; }
  main { flex: 1; position: relative; }
  iframe { position: absolute; inset: 0; width: 100%; height: 100%; border: 0; background: #fff; }
  .empty {
    position: absolute; inset: 0; display: flex; align-items: center; justify-content: center;
    text-align: center; color: #5b6470; padding: 24px; line-height: 1.6;
  }
  .hint { font-size: 12px; color: #8e9bab; }
</style>
</head>
<body>
<header>
  <div class="brand">ej.uz</div>
  <div class="info">
    <div class="current" id="current">Vēl nekas nav atvērts</div>
    <div class="status" id="status">&nbsp;</div>
  </div>
  <form id="goto" title="Pāriet uz citu vietu sarakstā">
    <input id="gotoCode" placeholder="sākt no koda" autocomplete="off" spellcheck="false">
    <button class="ghost" type="submit">Iet</button>
  </form>
  <a class="ghost" id="newtab" target="_blank" rel="noopener noreferrer" aria-disabled="true">Atvērt jaunā cilnē ↗</a>
  <button id="next">Nākamais ej.uz</button>
</header>
<main>
  <div class="empty" id="empty">
    <div>
      Spied <b>Nākamais ej.uz</b>, lai atrastu nākamo saiti, kas eksistē.<br>
      Saites, kas atgriež 404 vai kuras nevar parādīt šeit, tiek izlaistas automātiski.
    </div>
  </div>
  <iframe id="view" hidden referrerpolicy="no-referrer"
          sandbox="allow-scripts allow-same-origin allow-forms allow-popups allow-popups-to-escape-sandbox"></iframe>
</main>
<script>
const $ = id => document.getElementById(id);
const fmt = n => n.toLocaleString("lv-LV");
let searching = false, stopRequested = false;

function setStatus(text, isError = false) {
  $("status").textContent = text;
  $("status").classList.toggle("error", isError);
}

async function refreshState(prefix = "") {
  const s = await (await fetch("/api/state")).json();
  setStatus(prefix + (s.next ? `Nākamais pārbaudāmais: ${s.next} · pozīcija ${fmt(s.index)} / ${fmt(s.total)}`
                             : "Saraksts ir beidzies."));
}

function show(r) {
  const target = r.show;
  const cur = $("current");
  cur.textContent = "";
  cur.append(`ej.uz/${r.code} → `);
  const a = document.createElement("a");
  a.href = target; a.target = "_blank"; a.rel = "noopener noreferrer"; a.textContent = target;
  cur.append(a);
  $("newtab").href = target;
  $("newtab").setAttribute("aria-disabled", "false");
  $("empty").hidden = true;
  $("view").hidden = false;
  $("view").src = target;
}

$("next").addEventListener("click", async () => {
  if (searching) { stopRequested = true; return; }
  searching = true; stopRequested = false;
  $("next").textContent = "Apturēt"; $("next").classList.add("searching");
  let checked = 0, hidden = 0;
  try {
    while (!stopRequested) {
      const r = await (await fetch("/api/step", { method: "POST" })).json();
      if (r.done) { setStatus("Saraksts ir beidzies."); break; }
      checked++;
      if (r.status === null) {
        setStatus(`Neizdevās sasniegt ej.uz (${r.code}). Spied vēlreiz, lai mēģinātu atkal.`, true);
        break;
      }
      if (r.status === 404 || !r.visible) {
        if (r.status !== 404) hidden++;
        const why = r.status === 404 ? "404" : r.reason;
        setStatus(`Meklē… pārbaudīti ${fmt(checked)}` + (hidden ? ` (${fmt(hidden)} eksistē, bet nav rādāmas)` : "") +
                  ` · ${r.code} → ${why} · pozīcija ${fmt(r.index)} / ${fmt(r.total)}`);
        continue;
      }
      show(r);
      setStatus(`Atrasts pēc ${fmt(checked)} pārbaudēm` + (hidden ? `, izlaistas ${fmt(hidden)} nerādāmas saites` : "") +
                ` · pozīcija ${fmt(r.index)} / ${fmt(r.total)}`);
      break;
    }
    if (stopRequested) await refreshState("Apturēts. ");
  } catch (e) {
    setStatus("Savienojums ar lokālo serveri pārtrūka. Vai ejuz_browser.py vēl darbojas?", true);
  } finally {
    searching = false;
    $("next").textContent = "Nākamais ej.uz"; $("next").classList.remove("searching");
  }
});

$("goto").addEventListener("submit", async e => {
  e.preventDefault();
  if (searching) return;
  const code = $("gotoCode").value.trim();
  if (!code) return;
  const res = await fetch("/api/goto", { method: "POST", body: JSON.stringify({ code }) });
  const data = await res.json();
  if (!res.ok) { setStatus(data.error, true); return; }
  $("gotoCode").value = "";
  await refreshState();
});

refreshState();
</script>
</body>
</html>
"""


def make_handler(walker: Walker):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the console quiet
            pass

        def send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, data: dict, code: int = 200) -> None:
            self.send(code, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def do_GET(self):
            if self.path == "/":
                self.send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
            elif self.path == "/api/state":
                self.send_json(walker.state())
            else:
                self.send_json({"error": "not found"}, 404)

        def do_POST(self):
            if self.path == "/api/step":
                self.send_json(walker.step())
            elif self.path == "/api/goto":
                length = int(self.headers.get("Content-Length") or 0)
                try:
                    code = json.loads(self.rfile.read(length) or b"{}").get("code", "")
                    self.send_json(walker.goto(code))
                except ValueError as e:
                    self.send_json({"error": str(e)}, 400)
            else:
                self.send_json({"error": "not found"}, 404)

    return Handler


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8000, help="local port (default 8000)")
    parser.add_argument("--length", type=int, default=4, help="code length (default 4)")
    parser.add_argument("--rate", type=float, default=5, help="max checks per second to ej.uz (default 5)")
    parser.add_argument("--base", default="https://ej.uz/", help=argparse.SUPPRESS)  # for testing
    parser.add_argument("--no-browser", action="store_true", help="don't open the browser automatically")
    args = parser.parse_args()

    walker = Walker(args.base, args.length, args.rate)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(walker))
    url = f"http://127.0.0.1:{args.port}"
    print(f"Nākamais ej.uz is running at {url}  (Ctrl+C to stop)", flush=True)
    print(f"Next code to check: {walker.code_at(walker.index)}  ({walker.index:,} / {walker.total:,})", flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
