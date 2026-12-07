# Nākamais ej.uz

A static website (GitHub Pages, served from `docs/`) that shows random [ej.uz](https://ej.uz) short links.

- **`docs/index.html`**: generates random 4-character codes in JavaScript (ej.uz's shortest, and
  the only length where many codes are in use; Latvian letters and `- _` optional), skips the ones
  that don't exist or can't be shown, and opens the first good one in a frame. The next link is looked for in the background, so **Nākamais ej.uz**
  (or → / space) is usually instant; ← goes back. The current code is kept in the address (`#abcd`).
- **`docs/blocked.html`**: links found along the way that work but can't be shown in the frame,
  with the site they lead to. Kept in the browser's `localStorage`; can be downloaded as a text file.
- **`docs/probe.html`**: checks one code, in a hidden frame.
- **`docs/finder.js`**: runs the checks (at most 3 per second) and keeps one link ready.
- **`docs/store.js`**: code generation and the saved-links list.

## How a static page checks links

ej.uz sends no CORS headers and `Cross-Origin-Resource-Policy: same-origin`, so JavaScript can't read
its status codes or redirects. `probe.html` gets the answers from the browser instead:

1. An `<object>` pointed at `https://ej.uz/<code>` fires `error` when the page can't be shown in a frame
   (`X-Frame-Options`, CSP `frame-ancestors`), returns an error (including ej.uz's 404) or doesn't load,
   and `load` when it can be shown.
2. A Content-Security-Policy that lets frames load only `ej.uz` is added, and the code is loaded in a
   frame. If it exists, ej.uz redirects to another site; the browser blocks that and reports a
   `securitypolicyviolation` naming the site. A 404 has no redirect and so no report.
3. For links that can't be shown, a request to the site's home page tells a working site from a dead one.

`http://` links are opened over `https://` (`upgrade-insecure-requests`); sites without https count as dead.
A page that no longer exists on a working site (e.g. a deleted Google Drive file) can't be told apart
from a page that refuses frames, so a few of those end up in the saved list.

Tested in Chrome; other Chromium browsers (Edge) work the same.

## Running locally

Serve the folder (the checks don't work from `file://`): `python -m http.server -d docs`, then open
http://localhost:8000.
