// Shared by index.html and blocked.html: random ej.uz codes and the saved-links list.
//
// A static page can't tell whether an ej.uz code exists or whether the target site
// allows being shown in a frame: ej.uz sends no CORS headers, so the browser hides the
// status code and the redirect target from JavaScript. The person looking at the page
// decides, and links that work but don't show in the frame are saved in this browser
// (localStorage).

const EJUZ = "https://ej.uz/";

// ej.uz codes are case-insensitive. Codes with Latvian letters or - _ exist too, but far
// fewer of them, so they're optional.
const CHARS_BASIC = "abcdefghijklmnopqrstuvwxyz0123456789";
const CHARS_EXTRA = "āčēģīķļņšūž-_";

function randomCode(length, withExtra) {
  const chars = [...(withExtra ? CHARS_BASIC + CHARS_EXTRA : CHARS_BASIC)];
  const values = crypto.getRandomValues(new Uint32Array(length));
  return Array.from(values, v => chars[v % chars.length]).join("");
}

function ejuzUrl(code) {
  return EJUZ + encodeURIComponent(code);
}

const Saved = {
  KEY: "ejuz-blocked",

  all() {
    try {
      const list = JSON.parse(localStorage.getItem(this.KEY) || "[]");
      return Array.isArray(list) ? list : [];
    } catch (e) {
      return [];
    }
  },

  write(list) {
    localStorage.setItem(this.KEY, JSON.stringify(list));
  },

  has(code) {
    return this.all().some(l => l.code === code);
  },

  add(code) {
    const list = this.all();
    if (!list.some(l => l.code === code)) {
      list.push({ code, saved: new Date().toISOString() });
      this.write(list);
    }
  },

  remove(code) {
    this.write(this.all().filter(l => l.code !== code));
  },

  clear() {
    localStorage.removeItem(this.KEY);
  },
};
