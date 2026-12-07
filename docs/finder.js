// Finds random ej.uz links that can be shown in a frame. Each code is checked by
// probe.html in a hidden frame (see the comment there for how).
//
// Links that exist and whose site works, but can't be shown in a frame, are saved to the
// list on blocked.html along the way.

const CHECKS_PER_SECOND = 3;  // keeps the load on ej.uz low
const PARALLEL = 3;
const GIVE_UP_AFTER = 300;    // checks without a single showable link

function checkCode(code) {
  return new Promise(resolve => {
    const frame = document.createElement("iframe");
    // The checked page is loaded in here too: no popups, downloads or navigating this page.
    frame.sandbox = "allow-scripts allow-same-origin";
    frame.setAttribute("aria-hidden", "true");
    frame.tabIndex = -1;
    // Not display:none: hidden <object>s don't load.
    frame.style.cssText = "position:fixed;left:-10000px;top:0;width:400px;height:400px;border:0;opacity:0;pointer-events:none";

    const finish = answer => {
      window.removeEventListener("message", onMessage);
      clearTimeout(timer);
      frame.remove();
      resolve({ code, ...answer });
    };
    const onMessage = e => {
      if (e.source === frame.contentWindow && e.data && e.data.probe === code) finish(e.data);
    };
    const timer = setTimeout(finish, 40000, { result: "error" });
    window.addEventListener("message", onMessage);
    frame.src = "probe.html#" + encodeURIComponent(code);
    document.body.append(frame);
  });
}

class LinkFinder {
  // options(): { length, withExtra }, read each time a new code is made
  // onChange(): called whenever stats or the ready list change
  constructor(options, onChange) {
    this.options = options;
    this.onChange = onChange;
    this.ready = [];          // links found and not shown yet
    this.running = 0;
    this.lastStart = 0;
    this.generation = 0;      // bumped by reset(): answers for older settings are dropped
    this.stats = { checked: 0, missing: 0, blocked: 0, dead: 0, errors: 0 };
    this.sinceFound = 0;
    this.waiting = null;      // resolve() of a next() call that is waiting for a link
    this.gaveUp = false;
    document.addEventListener("visibilitychange", () => this.pump());
  }

  // Resolves with the next showable link ({ code, target, unverified }), or null if none was found.
  next() {
    if (this.ready.length) {
      const link = this.ready.shift();
      this.pump();  // start looking for the one after it
      return Promise.resolve(link);
    }
    if (this.waiting) this.waiting(null);
    this.gaveUp = false;
    this.sinceFound = 0;
    const promise = new Promise(resolve => { this.waiting = resolve; });
    this.pump();
    this.onChange();
    return promise;
  }

  get searching() {
    return this.waiting !== null;
  }

  // Settings changed: forget links found with the old ones.
  reset() {
    this.generation++;
    this.ready = [];
    this.pump();
  }

  wanted() {
    if (this.gaveUp) return false;
    if (this.waiting) return true;
    return this.ready.length < 1 && !document.hidden;  // keep one link ready
  }

  pump() {
    clearTimeout(this.pumpTimer);
    while (this.wanted() && this.running < PARALLEL) {
      const delay = this.lastStart + 1000 / CHECKS_PER_SECOND - performance.now();
      if (delay > 0) {
        this.pumpTimer = setTimeout(() => this.pump(), delay);
        return;
      }
      this.lastStart = performance.now();
      this.start();
    }
  }

  async start() {
    this.running++;
    const generation = this.generation;
    const { length, withExtra } = this.options();
    const answer = await checkCode(randomCode(length, withExtra));
    this.running--;
    this.count(answer);
    const found = answer.result === "show" || answer.result === "unknown";
    if (found && generation === this.generation) {
      // unverified: exists, but this browser can't tell whether it can be shown
      const link = { code: answer.code, target: answer.target || "", unverified: answer.result === "unknown" };
      this.sinceFound = 0;
      if (this.waiting) {
        const resolve = this.waiting;
        this.waiting = null;
        resolve(link);
      } else {
        this.ready.push(link);
      }
    } else if (this.waiting && ++this.sinceFound >= GIVE_UP_AFTER) {
      this.gaveUp = true;
      const resolve = this.waiting;
      this.waiting = null;
      resolve(null);
    }
    this.pump();
    this.onChange();
  }

  count({ result, code, target }) {
    const s = this.stats;
    s.checked++;
    if (result === "missing") s.missing++;
    else if (result === "dead") s.dead++;
    else if (result === "error") s.errors++;
    else if (result === "blocked") {
      s.blocked++;
      Saved.add(code, target);
    }
  }
}
