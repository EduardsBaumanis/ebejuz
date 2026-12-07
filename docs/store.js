// Shared by index.html and blocked.html: random ej.uz codes and the list of links that
// work but can't be shown in the main page. The list is kept in this browser (localStorage).

const EJUZ = "https://ej.uz/";

// ej.uz codes are case-insensitive. Only 4 characters: ej.uz's shortest, and the only length
// with many codes in use (about half of a-z0-9 codes exist; in a sample of 320 random 5- and
// 6-character codes, none did). Codes with Latvian letters or - _ exist too, but far fewer
// of them, so they're optional.
const CODE_LENGTH = 4;
const CHARS_BASIC = "abcdefghijklmnopqrstuvwxyz0123456789";
const CHARS_EXTRA = "āčēģīķļņšūž-_";

function randomCode(withExtra) {
  const chars = [...(withExtra ? CHARS_BASIC + CHARS_EXTRA : CHARS_BASIC)];
  const values = crypto.getRandomValues(new Uint32Array(CODE_LENGTH));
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

  // target: the site the link leads to, e.g. "https://www.youtube.com", if known
  add(code, target = "") {
    const list = this.all();
    if (!list.some(l => l.code === code)) {
      list.push({ code, target, saved: new Date().toISOString() });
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
