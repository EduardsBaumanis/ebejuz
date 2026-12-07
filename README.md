# Nākamais ej.uz

A static website (GitHub Pages, served from `docs/`) that shows random [ej.uz](https://ej.uz) short links.

- **`docs/index.html`**: generates a random code in JavaScript and opens `https://ej.uz/<code>` in a frame.
  Press **Nākamais ej.uz** (or → / space) for the next one, ← to go back. Code length and whether to
  include Latvian letters and `- _` can be changed in the header. The current code is kept in the address
  (`#abcd`), so a link can be shared.
- **`docs/blocked.html`**: links that work but can't be shown in the frame, saved with the
  **Darbojas, bet nerādās** button. The list is kept in the browser's `localStorage`, and can be
  downloaded as a text file.
- **`docs/store.js`**: code generation and the saved-links storage, shared by both pages.

## Why links aren't checked automatically

ej.uz sends no CORS headers, so a page on another site can't read its status codes or redirect targets.
A static page therefore can't tell whether a random code exists (404) or whether the target site refuses
to be shown in a frame (`X-Frame-Options`, CSP `frame-ancestors`, or `http://`-only sites on an
`https://` page). In both cases the frame shows the browser's "refused to connect" page; open the link
in a new tab to see which it is.

## Running locally

Open `docs/index.html` directly, or serve the folder: `python -m http.server -d docs`.
