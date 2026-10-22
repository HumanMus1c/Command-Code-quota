"""Behaviour tests for the injected readout, driven through a DOM stub in Node.

``app/web/widget.js`` only runs inside the Command Code renderer, so these
assertions exercise it against a minimal DOM implementation instead of a live
app. Skipped when Node is unavailable.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

WIDGET = Path(__file__).resolve().parent.parent / "app" / "web" / "widget.js"

NODE_DRIVER = r"""
const fs = require("fs");
const vm = require("vm");
const source = fs.readFileSync(process.argv[2], "utf8");

let VERSION = null;
const OVERVIEW = {
  user: { name: "tester" },
  windowLimits: {
    limited: true,
    fiveHour: { used: 0.223064208, cap: 3, exceeded: false, resetAt: Date.now() + 2 * 3600e3 },
    weekly: { used: 5.6, cap: 6, exceeded: false, resetAt: Date.now() + 3 * 86400e3 },
  },
  credits: { monthlyCredits: 7.2, purchasedCredits: 0, freeCredits: 0 },
  usage: {
    totalCount: 834,
    totalTokens: 351471408,
    totalCost: 2.77562987,
    averageCost: 0.0033280933,
    successRate: 100,
  },
};

class El {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.children = [];
    this.parentElement = null;
    this.attrs = {};
    this.dataset = {};
    this.style = { setProperty: (k, v) => { this.style[k] = String(v); } };
    this._class = new Set();
    this.shadow = null;
    this._html = "";
    this._text = "";
    this.id = "";
    this.rect = { top: 0, bottom: 40, left: 0, right: 600, width: 600, height: 40 };
  }
  get classList() {
    const set = this._class;
    return {
      add: (c) => set.add(c),
      remove: (c) => set.delete(c),
      contains: (c) => set.has(c),
      toggle: (c, on) => (on ? set.add(c) : set.delete(c)),
    };
  }
  set className(v) { this._class = new Set(String(v).split(/\s+/).filter(Boolean)); }
  get className() { return [...this._class].join(" "); }
  addEventListener() {}
  removeEventListener() {}
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === "id") this.id = String(v); }
  removeAttribute(k) { delete this.attrs[k]; if (k === "id") this.id = ""; }
  getAttribute(k) { return this.attrs[k]; }
  hasAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k); }
  removeAttribute(k) { delete this.attrs[k]; }
  append(...nodes) { for (const n of nodes) { n.parentElement = this; this.children.push(n); } }
  insertBefore(node, ref) {
    const index = ref ? this.children.indexOf(ref) : this.children.length;
    node.parentElement = this;
    this.children.splice(index < 0 ? this.children.length : index, 0, node);
    return node;
  }
  remove() {
    if (!this.parentElement) return;
    const i = this.parentElement.children.indexOf(this);
    if (i >= 0) this.parentElement.children.splice(i, 1);
    this.parentElement = null;
  }
  attachShadow() { this.shadow = new El("#shadow-root"); this.shadow.host = this; return this.shadow; }
  get shadowRoot() { return this.shadow; }
  // Width has to react to child count, otherwise shedding chips changes
  // nothing and the degradation path can never be observed.
  // Line-count model so the wrap/trim tiers are observable: ~50px per chip,
  // 24px per line, and a two-line ceiling while wrapping.
  get _naturalWidth() {
    // Bars and countdowns cost real width, otherwise the tier that sheds them
    // could never be observed.
    const visible = (sel) => this.querySelectorAll(sel).filter((el) => !el.classList.contains("shed")).length;
    return 30 + this.children.length * 50 + visible(".bar") * 20 + visible(".cd") * 30;
  }
  get _wrappedLike() {
    const host = this.parentElement && this.parentElement.host;
    return Boolean(host && host.dataset &&
      ["wrapped", "tall", "editing"].indexOf(host.dataset.layout) >= 0);
  }
  get _heightCapped() {
    const host = this.parentElement && this.parentElement.host;
    return Boolean(host && host.dataset && host.dataset.layout === "wrapped");
  }
  get scrollWidth() {
    if (this._naturalWidthOverride !== undefined) return this._naturalWidthOverride;
    return this._wrappedLike ? this.clientWidth : this._naturalWidth;
  }
  set scrollWidth(v) { this._naturalWidthOverride = v; }
  get clientWidth() { return this._clientWidth === undefined ? 600 : this._clientWidth; }
  set clientWidth(v) { this._clientWidth = v; }
  get scrollHeight() {
    const lines = Math.max(1, Math.ceil(this._naturalWidth / Math.max(1, this.clientWidth)));
    return lines * 24;
  }
  get clientHeight() { return this._heightCapped ? 72 : this.scrollHeight; }
  set innerHTML(v) {
    this._html = String(v);
    const parts = [...String(v).matchAll(/<span class="chip([^"]*)"([^>]*)>([\s\S]*?)(?=<span class="chip|<span class="tools|$)/g)];
    this.children = parts.map((m) => {
      const node = new El("span");
      node.className = "chip" + m[1];
      for (const attr of (m[2] || "").matchAll(/([a-z-]+)="([^"]*)"/g)) {
        node.attrs[attr[1]] = attr[2];
        if (attr[1].startsWith("data-")) {
          node.dataset[attr[1].slice(5).replace(/-([a-z])/g, (_x, c) => c.toUpperCase())] = attr[2];
        }
      }
      const label = /^\s*<b>([^<]*)<\/b>/.exec(m[3] || "");
      node.label = label ? label[1] : "";
      node.parentElement = this;   // without this, remove() is a no-op
      const inner = m[3] || "";
      for (const kind of ["bar", "cd", "hide"]) {
        const hits = inner.match(new RegExp('class="' + kind + '[ "]', "g"));
        for (let i = 0; i < (hits ? hits.length : 0); i += 1) {
          const child = new El("span");
          child.className = kind;
          child.parentElement = node;
          node.children.push(child);
        }
      }
      return node;
    });
  }
  get innerHTML() { return this._html; }
  set textContent(v) { this._text = String(v); }
  get textContent() { return this._text; }
  getBoundingClientRect() { return this.rect; }
  getClientRects() { return this.rect ? [this.rect] : []; }
  contains(other) {
    let node = other;
    while (node) {
      if (node === this) return true;
      node = node.parentElement || (node.host && node.host.parentElement) || null;
    }
    return false;
  }
  get isConnected() {
    let node = this;
    while (node.parentElement) node = node.parentElement;
    return node.tagName === "HTML" || Boolean(node.host);
  }
  closest(sel) {
    let node = this;
    while (node) {
      if (matches(node, sel)) return node;
      node = node.parentElement || (node.host && node.host.parentElement) || null;
    }
    return null;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  querySelectorAll(sel) {
    const out = [];
    const walk = (node) => {
      for (const child of node.children) {
        if (matches(child, sel)) out.push(child);
        walk(child);
      }
    };
    walk(this);
    return out;
  }
  getElementById(id) { return findById(this, id); }
}

function findById(node, id) {
  if (node.id === id) return node;
  for (const child of node.children) {
    const hit = findById(child, id);
    if (hit) return hit;
  }
  return null;
}

function matches(node, sel) {
  if (sel.includes(",")) return sel.split(",").some((part) => matches(node, part.trim()));
  if (sel.startsWith(".")) return sel.slice(1).split(".").every((cls) => node._class.has(cls));
  const bare = /^\[([a-z-]+)\]$/.exec(sel);
  if (bare) return node.attrs[bare[1]] !== undefined || node.dataset[bare[1].slice(5)] !== undefined;
  const attr = /\[([a-z-]+)="([^"]*)"\]/.exec(sel);
  if (attr) {
    if (attr[1] === "rows") return node.attrs.rows === attr[2];
    return String(node.dataset[attr[1]] || node.attrs[attr[1]] || "") === attr[2];
  }
  if (sel.includes(".")) {
    const [tag, cls] = sel.split(".");
    return (!tag || node.tagName === tag.toUpperCase()) && node._class.has(cls);
  }
  return node.tagName === sel.toUpperCase();
}

function makeDoc(lang) {
  const root = new El("html");
  root.lang = lang || "zh-Hans";   // the host sets <html lang> on startup
  return {
    documentElement: root,
    hidden: false,
    createElement: (tag) => new El(tag),
    getElementById: (id) => findById(root, id),
    querySelector: (sel) => {
      const walk = (node) => {
        for (const child of node.children) {
          if (matches(child, sel)) return child;
          const hit = walk(child);
          if (hit) return hit;
        }
        return null;
      };
      return walk(root);
    },
    querySelectorAll(sel) {
      const out = [];
      const walk = (node) => {
        for (const child of node.children) {
          if (matches(child, sel)) out.push(child);
          walk(child);
        }
      };
      walk(root);
      return out;
    },
    elementFromPoint: (x, y) =>
      (typeof root._hitAt === "function" ? root._hitAt(x, y) : null),
    addEventListener: () => {},
  };
}

function composerDoc(lang) {
  const doc = makeDoc(lang);
  const feed = new El("div");
  feed.className = "cc-feed-body";
  const composer = new El("div");
  composer.className = "cc-composer";
  const surface = new El("div");
  surface.className = "cc-composer-surface";
  const area = new El("textarea");
  area.setAttribute("rows", "1");
  // The composer box starts below where the readout sits; without this the
  // stub's default rect(0..40) overlaps every widget.
  surface.rect = { top: 44, bottom: 200, left: 0, right: 600, width: 600, height: 156 };
  surface.append(area);
  composer.append(surface);
  feed.append(composer);
  doc.documentElement.append(feed);
  return { doc, feed, composer, surface, area };
}

const resizeObservers = [];
class FakeResizeObserver {
  constructor(cb) { this.cb = cb; this.targets = []; this.disconnected = false; resizeObservers.push(this); }
  observe(node) { this.targets.push(node); }
  disconnect() { this.disconnected = true; }
  fire() { this.cb([]); }
}

function fakeStorage() {
  const map = new Map();
  return {
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => map.set(k, String(v)),
    removeItem: (k) => map.delete(k),
    map,
  };
}

const observers = [];
class FakeObserver {
  constructor(cb) { this.cb = cb; observers.push(this); }
  observe() {}
  disconnect() { this.disconnected = true; }
}

function run(env) {
  if (env.reuse) {
    // A re-injection into the SAME page: one window, one set of globals, one set
    // of timers. Rebuilding the context would model a page reload instead, and the
    // widget's single-painter rule is decided by what the shared window says.
    vm.runInContext(source, env.reuse.context, { filename: "widget.js" });
    return env.reuse;
  }
  const timers = [];
  const win = {
    location: { origin: "https://app.commandcode.ai", protocol: "https:" },
    electronAPI: env.electronAPI,
    document: env.doc,
    MutationObserver: FakeObserver,
    ResizeObserver: FakeResizeObserver,
    console,
    setInterval: (fn, ms) => { timers.push(["interval", fn, ms, false]); return timers.length; },
    clearInterval: () => {},
    setTimeout: (fn, ms) => { timers.push(["timeout", fn, ms, false]); return timers.length; },
    clearTimeout: () => {},
    getComputedStyle: (element) => ({
      display: (element && element._display) || "flex",
      flexDirection: "column",
      visibility: (element && element._visibility) || "visible",
      getPropertyValue: (name) => (env && env.tokens ? env.tokens[name] || "" : ""),
      _el: element,
    }),
    addEventListener: (type, fn) => { (win._listeners || (win._listeners = {}))[type] = fn; },
    removeEventListener: (type) => { if (win._listeners) delete win._listeners[type]; },
  };
  win.window = win;
  const context = {
    window: win,
    document: env.doc,
    location: win.location,
    console,
    setInterval: win.setInterval,
    clearInterval: win.clearInterval,
    setTimeout: win.setTimeout,
    clearTimeout: win.clearTimeout,
    getComputedStyle: win.getComputedStyle,
    localStorage: env.storage || fakeStorage(),
    MutationObserver: win.MutationObserver,
    ResizeObserver: win.ResizeObserver,
    requestAnimationFrame: (fn) => setTimeout(fn, 0),
    Date, Math, JSON, Number, String, Object, Array, Boolean, RegExp, Error, TypeError,
    Promise, Infinity, isFinite: (v) => Number.isFinite(v),
  };
  context.globalThis = context;
  vm.createContext(context);
  vm.runInContext(source, context, { filename: "widget.js" });
  const fire = async (kind) => {
    const entry = timers.find((t) => t[0] === kind && !t[3]);
    if (!entry) return false;
    entry[3] = true;
    await entry[1]();
    return true;
  };
  const fireHeartbeat = () => {
    const entry = timers.find((t) => t[0] === "interval");
    return entry ? entry[1]() : false;
  };
  return { win, timers, fire, fireHeartbeat, context };
}

// The context and per-chat chips are pulled from sessionStats, so a world that counts
// every metric has to answer the whole bridge - accountOverview alone covers no `ctx`.
const BRIDGE = (extra) => Object.assign({
  accountOverview: async () => OVERVIEW,
  getAppState: async () => ({ success: true, state: { activeThreadId: "t1" } }),
  sessionStats: async () => ({
    success: true,
    stats: { branches: 2, messages: 6, contextUsage: { current: 92000, limit: 256000 },
             tokens: { input: 1000, output: 200, cacheRead: 400, cacheWrite: 10 } },
  }),
}, extra || {});

const results = [];
function check(name, condition, detail) {
  results.push({ name, ok: Boolean(condition), detail: detail === undefined ? "" : String(detail) });
}
const tick = () => new Promise((r) => setTimeout(r, 5));

// The board's metric count, pinned once: DEFAULT_ORDER in app/web/widget.js.
// Adding a metric is a deliberate act, so every test below derives from this
// number instead of each carrying its own literal that rots silently.
const METRICS = 13;

// The status dot carries a data-metric now so it can be dragged (widget.js STATUS_ID),
// but it is not a metric. Every "does the whole metric set render" assertion below has
// to count the table's ids, not every chip that happens to have one.
const METRIC_IDS = new Set(["five", "week", "month", "ctx", "session", "chatcost", "burn",
  "cache", "rate", "requests", "tokens", "cost", "avg"]);
const onlyMetrics = (ids) => ids.filter((id) => METRIC_IDS.has(id));
// Values only: labels intentionally change with the host language, while every
// number, bar and countdown must survive the switch untouched.
const metricValues = (row) => row.children
  .filter((chip) => chip.dataset && METRIC_IDS.has(chip.dataset.metric))
  .map((chip) => {
    const hit = /<em>([\s\S]*?)<\/em>/.exec(chip.innerHTML || "");
    return `${chip.dataset.metric}=${hit ? hit[1] : ""}`;
  })
  .join("|");

(async () => {
  // ---- 1. mounts directly above the composer, inside its flex column ----
  const world = composerDoc();
  const first = run({ doc: world.doc, electronAPI: { accountOverview: async () => OVERVIEW } });
  VERSION = first.win.window.__ccqWidgetVersion;
  check("contract: widget announces a protocol version", Boolean(VERSION), String(VERSION));
  const widget = findById(world.doc.documentElement, "command-code-quota-widget");
  check("mount: widget exists", widget);
  check("mount: sits before .cc-composer in the same column",
    widget && world.feed.children[0] === widget && world.feed.children[1] === world.composer,
    world.feed.children.map((c) => c.className || c.id).join(">"));
  check("mount: open shadow root with a row", Boolean(widget && widget.shadow && widget.shadow.getElementById("row")));

  // ---- 2. a second injection into the same page must not duplicate ----
  // The real host gets `Runtime.evaluate` again on every reconcile, sharing one
  // window; that is the case the single-painter rule has to hold on.
  run({ reuse: first });
  let copies = 0;
  const walk = (node) => { for (const c of node.children) { if (c.id === "command-code-quota-widget") copies += 1; walk(c); } };
  walk(world.doc.documentElement);
  check("mount: exactly one copy", copies === 1, `found ${copies}`);
  check("reinjection: the same row keeps serving, and no second heartbeat",
    findById(world.doc.documentElement, "command-code-quota-widget") === widget &&
      first.timers.filter((t) => t[0] === "interval").length === 1,
    `intervals=${first.timers.filter((t) => t[0] === "interval").length}`);

  // ---- 3. the widget's own poll pulls host data ----
  check("poll: timer armed", await first.fire("timeout"));
  await tick();
  const html = widget.shadow.getElementById("row").innerHTML;
  check("render: 5h meter shows used/cap", /5h/.test(html) && /0\.22\/3/.test(html), html.slice(0, 120));
  check("render: weekly meter shows used/cap", /周/.test(html) && /5\.60\/6/.test(html));
  check("render: monthly without a known ceiling shows the remainder",
    /月<\/b><em>7\.20 cr 剩余/.test(html), html.slice(0, 260));
  check("render: request count shown", /<em>834</.test(html));
  check("render: token volume compacted", /351\.47M/.test(html), html.slice(0, 200));
  check("render: cost and average shown", /\$2\.78/.test(html) && /\$0\.0033/.test(html));
  check("render: bars are clamped percentages",
    [...html.matchAll(/width:([\d.]+)%/g)].length >= 2 &&
      [...html.matchAll(/width:([\d.]+)%/g)].every((m) => Number(m[1]) >= 0 && Number(m[1]) <= 100),
    [...html.matchAll(/width:([\d.]+)%/g)].map((m) => m[1]).join(","));
  check("render: window over 85% escalates tone", /chip meter warn/.test(html));
  check("render: reset countdown shown on the meter", /class="cd">\d+h/.test(html));
  check("status: dot text is hover-only", /class="chip dot"[^>]*title="/.test(html) && !/>同步[^<]*</.test(html));
  check("render: countdown is not link-styled", !/<u>/.test(html));

  // ---- 4. derived metrics are pushed in, not fetched ----
  const pushed = first.win.window.__ccqUpdate({
    version: VERSION,
    server_time: Date.now(),
    monthly: { cap: 20, remaining: 7.2, reset_at: Date.now() + 18 * 86400e3 },
    rates: { tokens_per_sec: 62.4, hit_rate_pct: 91.24 },
    projections: { five_hour: { burn_per_hour: 4.7612, verdict: "before_reset" } },
  });
  check("push: acknowledged", Boolean(pushed && pushed.ok === true), JSON.stringify(pushed));
  const afterPush = widget.shadow.getElementById("row").innerHTML;
  check("push: throughput rendered in tok/s", /吞吐<\/b><em>62\.4 tok\/s/.test(afterPush),
    afterPush.slice(0, 200));
  check("push: the per-minute request unit is off the board", !/次\/分|\/min/.test(afterPush),
    afterPush.slice(0, 200));
  // The board reads credits per minute; the service reports them per hour.
  check("push: consumption converted from cr/h to c/m", /消耗<\/b><em>0\.079 c\/m/.test(afterPush),
    afterPush.slice(0, 200));
  check("push: no per-hour unit is left on the board", !/cr\/h/.test(afterPush), afterPush.slice(0, 200));
  // The chip is always on the board now; what D-2 forbids is inventing a reading.
  check("push: context keeps its slot and dashes without host stats",
    /上下文<\/b><em>—/.test(afterPush) && !/上下文<\/b><em>[0-9]/.test(afterPush),
    afterPush.slice(0, 200));
  check("push: cache hit rendered", /命中<\/b><em>91\.2%/.test(afterPush));
  check("push: monthly ceiling turns it into a used/cap meter",
    /月<\/b><em>12\.8\/20<\/em>/.test(afterPush), afterPush.slice(0, 260));
  const wrong = first.win.window.__ccqUpdate({ version: "9", rates: {} });
  check("push: wrong protocol version rejected", wrong.ok === false && wrong.reason === "version");

  // ---- 5. hostile strings never reach the DOM ----
  first.win.window.__ccqUpdate({
    version: VERSION,
    server_time: Date.now(),
    rates: { tokens_per_sec: "<img src=x onerror=alert(1)>", hit_rate_pct: "1;alert(2)" },
    projections: { five_hour: { burn_per_hour: "x", verdict: "before_reset" } },
  });
  const dirty = widget.shadow.getElementById("row").innerHTML;
  check("safety: non-numeric values are dropped", !/onerror|alert|1;/.test(dirty), dirty.slice(0, 100));

  // ---- 6. probe reflects reality ----
  const probe = first.win.window.__ccqProbe();
  check("probe: mounted + host + pushed",
    probe.mounted === true && probe.host === true && probe.pushed === true, JSON.stringify(probe));

  // ---- 7. narrow layout blocks instead of covering the host ----
  const tight = composerDoc();
  const narrow = run({ doc: tight.doc, electronAPI: { accountOverview: async () => OVERVIEW } });
  await narrow.fire("timeout");
  await tick();
  const tightWidget = findById(tight.doc.documentElement, "command-code-quota-widget");
  const tightRow = tightWidget.shadow.getElementById("row");
  tightRow.clientWidth = 120;
  tightWidget.rect = { top: 0, bottom: 30, left: 0, right: 120, width: 120, height: 30 };
  tight.surface.rect = { top: 20, bottom: 60, left: 0, right: 120, width: 120, height: 40 };
  narrow.win.window.__ccqUpdate({ version: VERSION, server_time: Date.now(), rates: {}, projections: {} });
  check("fit: blocked instead of overlapping", tightWidget.dataset.layout === "blocked", tightWidget.dataset.layout);

  // ---- 8. the four width tiers, driven only by clientWidth ----
  const midWorld = composerDoc();
  const mid = run({ doc: midWorld.doc, electronAPI: BRIDGE() });
    await mid.fire("timeout");
  await tick();
  // The first cycle only adopts the thread id - sessionStats is fetched on the next,
  // and the context chip needs those stats.
  await mid.fire("timeout");
  await tick();
  mid.win.window.__ccqUpdate({
    version: VERSION,
    server_time: Date.now(),
    monthly: { cap: 20, remaining: 7.2, reset_at: Date.now() + 18 * 86400e3 },
    rates: { tokens_per_sec: 40, hit_rate_pct: 90 },
    projections: { five_hour: { burn_per_hour: 2, verdict: "after_reset" } },
  });
  await tick();
  const midWidget = findById(midWorld.doc.documentElement, "command-code-quota-widget");
  const midRow = midWidget.shadow.getElementById("row");
  const metricCount = () => midRow.children.filter((c) => METRIC_IDS.has(c.attrs["data-metric"])).length;
  const decorations = () => [...midRow.querySelectorAll('.cd, .bar')].filter((el) => !el.classList.contains('shed')).length;

  // Width must never change which metrics are on the board.
  const PUSH = () => mid.win.window.__ccqUpdate({
    version: VERSION,
    server_time: Date.now() + Math.random(),
    monthly: { cap: 20, remaining: 7.2, reset_at: Date.now() + 18 * 86400e3 },
    rates: { tokens_per_sec: 40, hit_rate_pct: 90 },
    projections: { five_hour: { burn_per_hour: 2, verdict: "after_reset" } },
  });

  const baseline = metricCount();
  check("tier: every metric renders when there is room", baseline === METRICS, `got ${baseline}`);

  midRow.clientWidth = 400;
  PUSH();
  await tick();
  check("tier: 400px wraps onto a second line", midWidget.dataset.layout === "wrapped",
    midWidget.dataset.layout);
  check("tier: wrapping drops no metric and no decoration",
    metricCount() === baseline && decorations() === 7,
    `metrics=${metricCount()} deco=${decorations()}`);

  midRow.clientWidth = 180;
  PUSH();
  await tick();
  check("tier: 180px exceeds the height budget, so decoration goes",
    decorations() === 0, `deco=${decorations()}`);
  check("tier: 180px gives up the height budget rather than a metric",
    midWidget.dataset.layout === "tall" && metricCount() === baseline,
    `layout=${midWidget.dataset.layout} metrics=${metricCount()}`);
  const tallHtml = midRow.innerHTML;
  check("tier: every meter keeps its numbers when tall",
    /5h<\/b><em>0\.22\/3/.test(tallHtml) && /月<\/b><em>12\.8\/20/.test(tallHtml),
    tallHtml.slice(0, 140));

  // Wide enough for the whole row *and* the 12px of slack the tier needs to climb
  // back to one line - each metric added since has pushed this number up, which is the
  // point of the tier: the row wraps before anything is dropped.
  midRow.clientWidth = 1000;
  const resizer = resizeObservers.find((o) => o.targets.includes(midWidget));
  check("refit: widget registered a ResizeObserver", Boolean(resizer));
  resizer.fire();
  await tick();
  await tick();
  check("refit: widening returns to one line with every metric",
    midWidget.dataset.layout === "full" && metricCount() === baseline && decorations() === 7,
    `layout=${midWidget.dataset.layout} metrics=${metricCount()} deco=${decorations()}`);

  // ---- 8c. the editor and the board must agree at a narrow width ----
  const agreeWorld = composerDoc("zh-Hans");
  const agree = run({ doc: agreeWorld.doc, electronAPI: BRIDGE() });
    await agree.fire("timeout");
  await tick();
  // The first cycle only adopts the thread id - sessionStats is fetched on the next,
  // and the context chip needs those stats.
  await agree.fire("timeout");
  await tick();
  const agreeWidget = findById(agreeWorld.doc.documentElement, "command-code-quota-widget");
  const agreeRow = agreeWidget.shadowRoot.getElementById("row");
  const AGREE = (extra) => agree.win.window.__ccqUpdate(Object.assign({
    version: VERSION,
    server_time: Date.now() + Math.random(),
    monthly: { cap: 20, remaining: 7.2, reset_at: Date.now() + 18 * 86400e3 },
    rates: { tokens_per_sec: 61, hit_rate_pct: 91.2 },
    projections: { five_hour: { burn_per_hour: 4.76, verdict: "before_reset" } },
  }, extra || {}));
  AGREE();
  await tick();
  agreeRow.clientWidth = 180;
  AGREE();
  await tick();
  const boardIds = agreeRow.children.map((c) => c.attrs["data-metric"]).filter(Boolean);
  agree.win.window.__ccqLayout("edit");
  await tick();
  const editorIds = agreeRow.children.map((c) => c.attrs["data-metric"]).filter(Boolean);
  agree.win.window.__ccqLayout("cancel");
  await tick();
  check("consistency: editor shows exactly what the board shows at 180px",
    boardIds.join(",") === editorIds.join(",")
      && onlyMetrics(boardIds).length === METRICS,
    `board=${boardIds.join(",")} editor=${editorIds.join(",")}`);
  // Exiting the editor used to leave data-layout="editing" behind, which matches no
  // tier rule: the row fell back to nowrap + overflow hidden and clipped the tail.
  check("exit editor: the tier attribute comes back, not left as editing",
    ["full", "wrapped", "tall"].indexOf(agreeWidget.dataset.layout) >= 0,
    agreeWidget.dataset.layout);
  check("exit editor: the narrow board still shows every metric",
    onlyMetrics(agreeRow.children.map((c) => c.attrs["data-metric"]).filter(Boolean)).length === METRICS,
    String(agreeRow.children.length));

  // ---- 9. dispose leaves nothing behind ----
  const disposed = first.win.window.__ccqDispose();
  check("dispose: ok", disposed.ok === true);
  check("dispose: node removed", findById(world.doc.documentElement, "command-code-quota-widget") === null);
  check("dispose: observer disconnected", observers.some((o) => o.disconnected === true));
  check("dispose: resize observer disconnected", resizeObservers.some((o) => o.disconnected === true));

  // ---- 10. missing host bridge is stated, not silently blank ----
  const silent = composerDoc();
  const nb = run({ doc: silent.doc, electronAPI: undefined });
  await nb.fire("timeout");
  await tick();
  check("degrade: no bridge reported", nb.win.window.__ccqProbe().hostError === "no-bridge",
    JSON.stringify(nb.win.window.__ccqProbe()));
  const nbWidget = findById(silent.doc.documentElement, "command-code-quota-widget");
  check("degrade: empty hint visible", /等待宿主额度数据/.test(nbWidget.shadow.getElementById("row").innerHTML));

  // ---- 11. composer arrives late, which is the normal injection case ----
  const bare = makeDoc();
  const late = run({ doc: bare, electronAPI: { accountOverview: async () => OVERVIEW } });
  check("late host: nothing mounts before the composer exists",
    findById(bare.documentElement, "command-code-quota-widget") === null);
  check("late host: retry machinery is installed anyway",
    late.timers.filter((t) => t[0] === "interval").length === 1);
  check("late host: no polling before mount",
    late.timers.filter((t) => t[0] === "timeout").length === 0);

  const feed = new El("div");
  feed.className = "cc-feed-body";
  const composer = new El("div");
  composer.className = "cc-composer";
  const surface = new El("div");
  surface.className = "cc-composer-surface";
  surface.rect = { top: 44, bottom: 200, left: 0, right: 600, width: 600, height: 156 };
  composer.append(surface);
  feed.append(composer);
  bare.documentElement.append(feed);
  late.fireHeartbeat();
  await tick();
  const lateWidget = findById(bare.documentElement, "command-code-quota-widget");
  check("late host: heartbeat mounts once the composer appears", Boolean(lateWidget));
  check("late host: polling starts only after mounting",
    late.timers.filter((t) => t[0] === "timeout").length === 1);
  await late.fire("timeout");
  await tick();
  check("late host: data renders after the late mount",
    /5h/.test(lateWidget.shadow.getElementById("row").innerHTML));
  bare.documentElement.lang = "en";
  late.fireHeartbeat();
  await tick();
  check("late host: language switch still honoured after a late mount",
    /<b>Week<\/b>/.test(lateWidget.shadow.getElementById("row").innerHTML));

  // ---- 12. English host locale ----
  const enWorld = composerDoc("en");
  const enRun = run({ doc: enWorld.doc, electronAPI: { accountOverview: async () => OVERVIEW } });
  await enRun.fire("timeout");
  await tick();
  const enWidget = findById(enWorld.doc.documentElement, "command-code-quota-widget");
  const enHtml = enWidget.shadow.getElementById("row").innerHTML;
  check("i18n: english labels used", /<b>Week<\/b>/.test(enHtml) && /<b>Month<\/b>/.test(enHtml), enHtml.slice(0, 120));
  check("i18n: no chinese glyphs in english mode", !/[一-鿿]/.test(enHtml));
  check("i18n: english aria label", enWidget.getAttribute("aria-label") === "Command Code quota and usage",
    enWidget.getAttribute("aria-label"));

  // ---- 13. any non-Chinese locale falls back to english ----
  const frWorld = composerDoc("fr-FR");
  const frRun = run({ doc: frWorld.doc, electronAPI: { accountOverview: async () => OVERVIEW } });
  await frRun.fire("timeout");
  await tick();
  check("i18n: fr falls back to english",
    /<b>Week<\/b>/.test(findById(frWorld.doc.documentElement, "command-code-quota-widget").shadow.getElementById("row").innerHTML));

  // ---- 14. switching the host language re-renders without re-injection ----
  const live = composerDoc("zh-Hans");
  const liveRun = run({ doc: live.doc, electronAPI: { accountOverview: async () => OVERVIEW } });
  await liveRun.fire("timeout");
  await tick();
  const liveWidget = findById(live.doc.documentElement, "command-code-quota-widget");
  check("i18n: starts chinese", /<b>周<\/b>/.test(liveWidget.shadow.getElementById("row").innerHTML));
  const liveValues = metricValues(liveWidget.shadow.getElementById("row"));
  live.doc.documentElement.lang = "en";
  liveRun.fireHeartbeat();
  await tick();
  check("i18n: language switch leaves every value untouched",
    liveValues === metricValues(liveWidget.shadow.getElementById("row")),
    `${liveValues} -> ${metricValues(liveWidget.shadow.getElementById("row"))}`);
  check("i18n: heartbeat picks up the language switch",
    /<b>Week<\/b>/.test(liveWidget.shadow.getElementById("row").innerHTML) &&
      !/<b>周<\/b>/.test(liveWidget.shadow.getElementById("row").innerHTML),
    liveWidget.shadow.getElementById("row").innerHTML.slice(0, 90));

  // ---- 15. layout editor ----
  const edWorld = composerDoc("zh-Hans");
  const edStore = fakeStorage();
  const ed = run({ doc: edWorld.doc, electronAPI: BRIDGE(), storage: edStore });
  await ed.fire("timeout");
  await tick();
  await ed.fire("timeout");
  await tick();
  const edW = findById(edWorld.doc.documentElement, "command-code-quota-widget");
  // Without a push the derived metrics have no data at all, which would make
  // the hide/add assertions pass vacuously.
  ed.win.window.__ccqUpdate({
    version: VERSION,
    server_time: Date.now(),
    monthly: { cap: 20, remaining: 7.2, reset_at: Date.now() + 18 * 86400e3 },
    rates: { tokens_per_sec: 61, hit_rate_pct: 91.2 },
    projections: { five_hour: { burn_per_hour: 4.76, verdict: "before_reset" } },
  });
  await tick();
  const edRow = () => edW.shadow.getElementById("row").innerHTML;
  const labels0 = edW.shadow.getElementById("row").children.map((c) => c.label).join(",");
  check("fixture: every metric is live before editing",
    labels0.split(",").filter(Boolean).length === METRICS, labels0);
  check("edit: closed by default, gear offered",
    edW.dataset.edit === "off" && /data-act="edit"/.test(edRow()) && !/data-act="save"/.test(edRow()));
  ed.win.window.__ccqLayout("edit");
  await tick();
  const editing = edRow();
  check("edit: the three buttons appear only in edit mode",
    edW.dataset.edit === "on" && /data-act="add"/.test(editing) &&
      /data-act="cancel"/.test(editing) && /data-act="save"/.test(editing));
  check("edit: every chip gains a hide control", /class="hide"/.test(editing));
  check("edit: never blocked or trimmed while editing", edW.dataset.layout === "editing");
  ed.win.window.__ccqLayout("picker");
  await tick();
  check("edit: add opens a picker listing nothing hidden yet",
    /没有已隐藏的信息/.test(edRow()) || /Nothing hidden/.test(edRow()), edRow().slice(0, 80));

  const labels = () => edW.shadow.getElementById("row").children.map((c) => c.label).join(",");
  ed.win.window.__ccqLayout("picker");   // close it again
  ed.win.window.__ccqLayout("hide", "cache");
  await tick();
  check("hide: metric leaves the board", !labels().includes("命中"), labels());
  check("hide: metric is tracked as hidden",
    ed.win.window.__ccqLayout().hidden.indexOf("cache") >= 0,
    JSON.stringify(ed.win.window.__ccqLayout().hidden));
  ed.win.window.__ccqLayout("add", "cache");
  await tick();
  check("add: metric comes back from the picker", labels().includes("命中"), labels());

  // Adopting the dot into the order must not move it: it sits at the tail, exactly
  // where the tools used to paint it, so an existing board looks the same on upgrade.
  const chips0 = edW.shadow.getElementById("row").children.map((c) => c.attrs["data-metric"]);
  check("status: adopted at the tail, where it was drawn before it was movable",
    chips0[chips0.length - 1] === "status" && chips0.filter((id) => id === "status").length === 1,
    chips0.join(","));

  ed.win.window.__ccqLayout("move", { from: "ctx", to: "five", before: true });
  await tick();
  const moved = ed.win.window.__ccqLayout().order;
  check("move: drag reorder changes the sequence",
    moved.indexOf("ctx") < moved.indexOf("week"), moved.join(","));

  // The status dot is a board member now (STATUS_ID): it has to drag like a chip and
  // serve as a drop target, but it is not a metric - so no hide control, and it must
  // never land in `hidden`, where the picker would offer a non-metric for adding back.
  const dotChip = () => edW.shadow.getElementById("row").children
    .filter((c) => c.attrs["data-metric"] === "status")[0];
  ed.win.window.__ccqLayout("move", { from: "status", to: "five", before: true });
  await tick();
  const dotOrder = ed.win.window.__ccqLayout().order;
  const chipsNow = edW.shadow.getElementById("row").children.map((c) => c.attrs["data-metric"]);
  check("move: the status dot drags like a chip and the row follows the order",
    dotOrder.indexOf("status") < dotOrder.indexOf("five")
      && chipsNow.join(",") === dotOrder.filter((id) => chipsNow.indexOf(id) >= 0).join(","),
    `${dotOrder.join(",")} | row=${chipsNow.join(",")}`);
  check("status: the editor keeps the data age and adds the drag hint",
    /拖动/.test((dotChip() || {}).attrs.title || "")
      && /同步/.test((dotChip() || {}).attrs.title || ""),
    (dotChip() || {}).attrs.title);
  ed.win.window.__ccqLayout("hide", "status");
  await tick();
  check("status: not a metric, so it cannot be hidden and offers no ×",
    ed.win.window.__ccqLayout().hidden.indexOf("status") === -1
      && !/data-hide="status"/.test(edRow()) && Boolean(dotChip()),
    JSON.stringify(ed.win.window.__ccqLayout().hidden));

  ed.win.window.__ccqLayout("hide", "tokens");
  ed.win.window.__ccqLayout("cancel");
  await tick();
  const afterCancel = ed.win.window.__ccqLayout();
  check("cancel: discards the draft and exits",
    afterCancel.hidden.indexOf("tokens") === -1 && afterCancel.editing === false,
    JSON.stringify(afterCancel.hidden));
  check("cancel: the layout key stays unwritten",
    edStore.getItem("command-code-quota-layout-v2") === null);
  check("cancel: the row is back on a tier the stylesheet knows",
    ["full", "wrapped", "tall"].indexOf(edW.dataset.layout) >= 0, edW.dataset.layout);

  ed.win.window.__ccqLayout("edit");
  ed.win.window.__ccqLayout("hide", "tokens");
  ed.win.window.__ccqLayout("save");
  await tick();
  // Read the layout by key: the board also keeps a monthly-plan record in the same
  // storage, and "the first value in the map" silently became that one.
  const saved = JSON.parse(edStore.getItem("command-code-quota-layout-v2"));
  check("save: persists order and hidden set", saved.hidden.indexOf("tokens") >= 0, JSON.stringify(saved));
  check("save: exits edit mode and re-renders without the hidden metric",
    edW.dataset.edit === "off" && !labels().includes("TOKEN"), labels());

  const reloadWorld = composerDoc("zh-Hans");
  const reload = run({ doc: reloadWorld.doc, electronAPI: { accountOverview: async () => OVERVIEW }, storage: edStore });
  await reload.fire("timeout");
  await tick();
  check("reload: stored layout is restored on next injection",
    reload.win.window.__ccqLayout().hidden.indexOf("tokens") >= 0,
    JSON.stringify(reload.win.window.__ccqLayout().hidden));

  // ---- 16. host theme inheritance ----
  const lightWorld = composerDoc("zh-Hans");
  lightWorld.doc.documentElement.attrs["data-theme"] = "light";
  const light = run({
    doc: lightWorld.doc,
    electronAPI: { accountOverview: async () => OVERVIEW },
    tokens: { "--primary": "#2f6fed", "--background": "#f7f8fa" },
  });
  await light.fire("timeout");
  await tick();
  const lightWidget = findById(lightWorld.doc.documentElement, "command-code-quota-widget");
  check("theme: accent inherits the host --primary",
    lightWidget.style["--ccq-accent"] === "#2f6fed", String(lightWidget.style["--ccq-accent"]));
  check("theme: light host reports light", lightWidget.dataset.dark === "0", lightWidget.dataset.dark);

  const darkWorld = composerDoc("zh-Hans");
  darkWorld.doc.documentElement.attrs["data-theme"] = "purple-dark";
  const dark = run({
    doc: darkWorld.doc,
    electronAPI: { accountOverview: async () => OVERVIEW },
    tokens: { "--primary": "#8b5cf6" },
  });
  await dark.fire("timeout");
  await tick();
  const darkWidget = findById(darkWorld.doc.documentElement, "command-code-quota-widget");
  check("theme: dark host reports dark", darkWidget.dataset.dark === "1", darkWidget.dataset.dark);
  darkWorld.doc.documentElement.attrs["data-theme"] = "light";
  dark.fireHeartbeat();
  await tick();
  check("theme: host theme switch is picked up without re-injection",
    findById(darkWorld.doc.documentElement, "command-code-quota-widget").dataset.dark === "0");

  // ---- 17. a metric the user took off the board must keep its slot ----
  // Membership is constant now (every kept metric renders, dash or not), so the
  // only way a chip leaves the board is the user hiding it - and P-6 says such a
  // metric must not be shoved to the tail by a commit that never saw it.
  const gapWorld = composerDoc("zh-Hans");
  const gapStore = fakeStorage();
  const gap = run({ doc: gapWorld.doc, electronAPI: { accountOverview: async () => OVERVIEW }, storage: gapStore });
  await gap.fire("timeout");
  await tick();
  gap.win.window.__ccqUpdate({
    version: VERSION,
    server_time: Date.now(),
    monthly: { cap: 20, remaining: 7.2, reset_at: Date.now() + 18 * 86400e3 },
    rates: { hit_rate_pct: 91.2 },          // no tokens_per_sec: that one stays a dash
    projections: { five_hour: { burn_per_hour: 4.76, verdict: "before_reset" } },
  });
  await tick();
  const gapWidget = findById(gapWorld.doc.documentElement, "command-code-quota-widget");
  // The stub only understands simple selectors, so filter in JS.
  const rendered = [...gapWidget.shadowRoot.getElementById("row").querySelectorAll(".chip")]
    .map((c) => c.attrs["data-metric"]).filter((id) => METRIC_IDS.has(id));
  check("board: every kept metric is present, dash or not",
    rendered.length === METRICS && rendered.includes("ctx") && rendered.includes("rate"),
    rendered.join(","));

  gap.win.window.__ccqLayout("hide", "avg");
  gap.win.window.__ccqLayout("edit");
  await tick();
  // The row is read exactly as a drag release reads it: every chip with an id, the
  // status dot included, in the order the DOM holds them.
  const onBoard = [...gapWidget.shadowRoot.getElementById("row").querySelectorAll(".chip")]
    .map((c) => c.attrs["data-metric"]).filter((id) => id && id !== "avg");
  gap.win.window.__ccqLayout("commit", onBoard);
  await tick();
  const afterCommit = gap.win.window.__ccqLayout().order;
  check("commit: a hidden metric keeps the slot it had",
    afterCommit.indexOf("avg") === METRICS - 1
      && afterCommit.length === METRICS + 1
      && afterCommit[METRICS] === "status",
    afterCommit.join(","));
  check("commit: the metrics on screen took the committed order",
    afterCommit.slice(0, METRICS - 1).join(",") === onlyMetrics(onBoard).join(","),
    afterCommit.join(","));

  // ---- host contract: the bridge answers an envelope, and only a visible,
  // unambiguous composer is an anchor (both were proven against the live host) ----
  const boxed = composerDoc();
  const envelopeRun = run({
    doc: boxed.doc,
    electronAPI: { accountOverview: async () => ({ success: true, overview: OVERVIEW }) },
  });
  await envelopeRun.fire("timeout");
  await tick();
  const boxedWidget = findById(boxed.doc.documentElement, "command-code-quota-widget");
  const boxedRow = boxedWidget && boxedWidget.shadow.getElementById("row").innerHTML;
  check("envelope: mounts from a {success, overview} reply", boxedWidget);
  check("envelope: quota reads through the envelope", /5h/.test(boxedRow || ""), String(boxedRow).slice(0, 70));

  const hiddenWorld = composerDoc();
  hiddenWorld.composer._visibility = "hidden";
  const hiddenRun = run({
    doc: hiddenWorld.doc,
    electronAPI: { accountOverview: async () => ({ success: true, overview: OVERVIEW }) },
  });
  await hiddenRun.fire("timeout");
  await tick();
  hiddenRun.fireHeartbeat();
  await tick();
  check("visibility: a hidden composer is not an anchor",
    !findById(hiddenWorld.doc.documentElement, "command-code-quota-widget"));

  const twinWorld = composerDoc();
  const twin = new El("div");
  twin.className = "cc-composer";
  twin.append(new El("div"));
  twinWorld.feed.append(twin);
  const twinRun = run({
    doc: twinWorld.doc,
    electronAPI: { accountOverview: async () => ({ success: true, overview: OVERVIEW }) },
  });
  await twinRun.fire("timeout");
  await tick();
  twinRun.fireHeartbeat();
  await tick();
  check("ambiguity: two visible composers mount nothing rather than guess",
    !findById(twinWorld.doc.documentElement, "command-code-quota-widget"));

  // ---- a null from the server is absence, not a measured zero ----
  const zeroWorld = composerDoc();
  const zeroRun = run({
    doc: zeroWorld.doc,
    electronAPI: { accountOverview: async () => ({ success: true, overview: OVERVIEW }) },
  });
  await zeroRun.fire("timeout");
  await tick();
  const zeroWidget = findById(zeroWorld.doc.documentElement, "command-code-quota-widget");
  const accepted = zeroRun.win.window.__ccqUpdate({
    version: VERSION,
    rates: { hit_rate_pct: null, tokens_per_sec: null },
    projections: { five_hour: { burn_per_hour: null } },
    monthly: {},
  });
  check("null: payload still accepted", accepted && accepted.ok, JSON.stringify(accepted));
  const zeroHtml = zeroWidget.shadow.getElementById("row").innerHTML;
  check("null: no fake 0.0% painted for an absent measurement",
    !/0\.0%/.test(zeroHtml), zeroHtml.slice(0, 80));
  check("null: an absent measurement keeps its slot and shows a dash",
    zeroHtml.includes('data-metric="cache"') && /命中<\/b><em>—/.test(zeroHtml),
    zeroHtml.slice(0, 80));

  // ---- a meter whose balance is unknown must not paint a bar at all ----
  // Two ways this arrives from the host: `used: null`, or the field missing entirely.
  // Number(null) is 0, so the first used to render "0/3" with an empty bar (a measured
  // zero we never had); Number(undefined) is NaN, and `width:NaN%` is an invalid
  // declaration, so the fill fell back to its auto width and painted a FULL bar.
  const blindOverview = JSON.parse(JSON.stringify(OVERVIEW));
  blindOverview.windowLimits.fiveHour = { used: null, cap: 3, exceeded: false, resetAt: Date.now() + 2 * 3600e3 };
  blindOverview.windowLimits.weekly = { cap: 6, exceeded: false, resetAt: Date.now() + 3 * 86400e3 };
  const blindWorld = composerDoc();
  const blindRun = run({
    doc: blindWorld.doc,
    electronAPI: { accountOverview: async () => ({ success: true, overview: blindOverview }) },
  });
  await blindRun.fire("timeout");
  await tick();
  const blindHtml = findById(blindWorld.doc.documentElement, "command-code-quota-widget")
    .shadow.getElementById("row").innerHTML;
  check("meter: an unknown balance never reaches the style attribute",
    !/width:NaN%/.test(blindHtml) && (blindHtml.match(/width:([\d.]+)%/g) || []).length >= 2,
    blindHtml.slice(0, 120));
  check("meter: unknown balance shows a dash, not a fake zero",
    /5h<\/b><em>--\/3/.test(blindHtml) && /周<\/b><em>--\/6/.test(blindHtml),
    blindHtml.slice(0, 200));
  check("meter: the unknown bar is marked as unknown and drawn empty",
    (blindHtml.match(/class="bar unknown"><i style="width:0\.0%"/g) || []).length === 2,
    (blindHtml.match(/class="bar[^"]*"/g) || []).join(","));
  check("meter: an unknown share claims no progressbar semantics",
    !/aria-valuenow="NaN"/.test(blindHtml), blindHtml.slice(0, 120));

  // ---- occlusion: hiding takes a real pointer hit, and hiding means inert ----
  const covered = composerDoc();
  const floatButton = new El("button");
  floatButton.className = "send";
  covered.feed.append(floatButton);
  covered.doc.documentElement._hitAt = () => floatButton;
  run({
    doc: covered.doc,
    electronAPI: { accountOverview: async () => ({ success: true, overview: OVERVIEW }) },
  });
  const coveredNode = findById(covered.doc.documentElement, "command-code-quota-widget");
  check("occlusion: a real hit on a host control hides the bar",
    coveredNode && coveredNode.dataset.layout === "blocked",
    coveredNode && coveredNode.dataset.layout);
  check("occlusion: the hidden bar is inert and out of the a11y tree",
    coveredNode && coveredNode.inert === true && coveredNode.getAttribute("aria-hidden") === "true");

  const clear = composerDoc();
  const twinButton = new El("button");
  twinButton.className = "send";
  clear.feed.append(twinButton);
  // Same geometry as the covered case; the only difference is who owns the point.
  clear.doc.documentElement._hitAt = () => findById(clear.doc.documentElement, "command-code-quota-widget");
  run({
    doc: clear.doc,
    electronAPI: { accountOverview: async () => ({ success: true, overview: OVERVIEW }) },
  });
  const clearNode = findById(clear.doc.documentElement, "command-code-quota-widget");
  check("occlusion: a rectangle the bar is merely painted over keeps it visible",
    clearNode && clearNode.inert === false && clearNode.dataset.layout !== "blocked",
    clearNode && `${clearNode.dataset.layout}/${clearNode.inert}`);

  // ---- a layout that was corrupted by another writer must not survive it ----
  // The live board once showed the same metric twice with its neighbour gone: a
  // foreign write put a duplicate in the row, the drag-end commit read the row
  // back, and that became the user's saved layout. Both ends have to refuse it.
  const poisonStore = fakeStorage();
  poisonStore.setItem(
    "command-code-quota-layout-v2",
    JSON.stringify({
      order: ["five", "week", "week", "month", "ctx", "burn", "cache", "rate", "requests", "tokens", "cost", "avg"],
      hidden: ["cache", "cache"],
    })
  );
  const healWorld = composerDoc("zh-Hans");
  const heal = run({
    doc: healWorld.doc,
    electronAPI: { accountOverview: async () => ({ success: true, overview: OVERVIEW }) },
    storage: poisonStore,
  });
  await heal.fire("timeout");
  await tick();
  const healed = heal.win.window.__ccqLayout();
  check("storage: a duplicated order entry is read once",
    onlyMetrics(healed.order).length === METRICS
      && new Set(onlyMetrics(healed.order)).size === METRICS
      && healed.order.filter((id) => id === "status").length === 1,
    healed.order.join(","));
  check("storage: a duplicated hidden entry is read once",
    healed.hidden.join(",") === "cache", healed.hidden.join(","));

  // ---- a layout saved before a metric existed must adopt it, not lose it ----
  // This is the shipping path for every board that already has a saved order: the
  // user's own slots stay exactly where they put them and the new metric joins at
  // the tail. Losing it silently would mean a metric nobody can un-hide, and
  // shuffling the row would read as "the update rearranged my board".
  const AGED_ORDER = ["month", "five", "week", "ctx", "burn", "cache", "rate",
                      "requests", "tokens", "cost", "avg"];
  const agedStore = fakeStorage();
  agedStore.setItem("command-code-quota-layout-v2",
    JSON.stringify({ order: AGED_ORDER, hidden: ["cache"] }));
  const agedWorld = composerDoc("zh-Hans");
  const aged = run({
    doc: agedWorld.doc,
    electronAPI: { accountOverview: async () => ({ success: true, overview: OVERVIEW }) },
    storage: agedStore,
  });
  await aged.fire("timeout");
  await tick();
  const agedLayout = aged.win.window.__ccqLayout();
  check("merge: an older saved layout keeps every slot in the order it saved",
    agedLayout.order.slice(0, AGED_ORDER.length).join(",") === AGED_ORDER.join(","),
    agedLayout.order.join(","));
  check("metrics added after that save join at the tail, in table order",
    agedLayout.order.length === METRICS + 1
      && agedLayout.order.slice(AGED_ORDER.length).join(",") === "session,chatcost,status",
    agedLayout.order.join(","));
  check("merge: the hide choice from the saved layout survives the merge",
    agedLayout.hidden.join(",") === "cache", agedLayout.hidden.join(","));

  const commitWorld = composerDoc("zh-Hans");
  const commitRun = run({
    doc: commitWorld.doc,
    electronAPI: { accountOverview: async () => ({ success: true, overview: OVERVIEW }) },
  });
  await commitRun.fire("timeout");
  await tick();
  const beforeCommit = commitRun.win.window.__ccqLayout().order.join(",");
  // A row holding week twice and no month: somebody else's write, not a request.
  // Every other metric is present, so the duplicate is the only thing that can
  // make this refusal happen - a shorter row would pass for the wrong reason.
  commitRun.win.window.__ccqLayout("commit",
    ["five", "week", "week", "ctx", "session", "chatcost", "burn", "cache", "rate", "requests", "tokens", "cost", "avg", "status"]);
  await tick();
  check("commit: a duplicated or missing metric in the row is never baked in",
    commitRun.win.window.__ccqLayout().order.join(",") === beforeCommit,
    commitRun.win.window.__ccqLayout().order.join(","));
  commitRun.win.window.__ccqLayout("commit",
    ["avg", "cost", "chatcost", "session", "tokens", "requests", "rate", "cache", "burn", "ctx", "month", "week", "five", "status"]);
  await tick();
  check("commit: a genuine full reorder is still accepted",
    commitRun.win.window.__ccqLayout().order.join(",") ===
      "avg,cost,chatcost,session,tokens,requests,rate,cache,burn,ctx,month,week,five,status",
    commitRun.win.window.__ccqLayout().order.join(","));

  // ---- the cache chip names the table its share came from ----
  // The billing buckets only fill from the browser-session leg, so on an api-key machine
  // the number is recomputed from the transcripts, and just after midnight that fallback
  // widens to a week. Same label, three different windows - so the window has to be said.
  const cacheWorld = composerDoc("zh-Hans");
  let cacheThread = "t-cache";
  const cacheRun = run({
    doc: cacheWorld.doc,
    electronAPI: {
      accountOverview: async () => ({ success: true, overview: OVERVIEW }),
      getAppState: async () => ({ success: true, state: { activeThreadId: cacheThread } }),
      sessionStats: async () => ({
        success: true,
        stats: {
          branches: 1, messages: 3, contextUsage: { current: 10, limit: 100 },
          tokens: { input: 200, output: 10, cacheRead: 800, cacheWrite: 0 },
        },
      }),
    },
  });
  const cacheChip = () => {
    const html = findById(cacheWorld.doc.documentElement, "command-code-quota-widget")
      .shadow.getElementById("row").innerHTML;
    const seg = /<span class="chip[^"]*"(?: title="([^"]*)")? data-metric="cache">[\s\S]*?<em>([^<]*)<\/em>/
      .exec(html);
    return seg ? { title: seg[1] || "", value: seg[2], html } : null;
  };
  const pushCache = (rates, conversations) => cacheRun.win.window.__ccqUpdate({
    version: VERSION, server_time: Date.now(), rates, projections: {},
    conversations: conversations || {},
  });
  const cachePoll = async () => { await cacheRun.fire("timeout"); await tick(); };
  await cachePoll();   // the first cycle only adopts the thread id
  await cachePoll();

  // ---- the share is computed over THIS conversation's own halves ----
  // Reported by the user as "切来切去都一样": the account share is one number for the whole
  // billing period, so on an api-key machine every chat showed it. The row now carries
  // cache_read and input per conversation, and the chip prefers them.
  pushCache({ hit_rate_pct: 49.2, cache_basis: "transcripts", cache_window: "7d" }, {
    "t-cache": { tokens: 5000, requests: 3, cache_read: 1800, input: 200 },
    "t-other": { tokens: 9000, requests: 7, cache_read: 100, input: 900 },
  });
  await tick();
  check("cache: this conversation's own share beats the account-wide one",
    cacheChip() && cacheChip().value === "90.0%" && /本对话转录/.test(cacheChip().title),
    JSON.stringify(cacheChip() && { v: cacheChip().value, t: cacheChip().title }));
  cacheThread = "t-other";
  await cachePoll();
  await cachePoll();
  await tick();
  check("cache: switching conversations switches the reading",
    cacheChip() && cacheChip().value === "10.0%",
    JSON.stringify(cacheChip() && cacheChip().value));

  // A row without both halves must not invent a share, and must not keep the previous
  // chat's either - it falls back to the account number, labelled as such.
  cacheThread = "t-third";
  await cachePoll();
  await cachePoll();
  pushCache({ hit_rate_pct: 49.2, cache_basis: "transcripts", cache_window: "today" }, {
    "t-cache": { tokens: 5000, requests: 3, cache_read: 1800, input: 200 },
  });
  await tick();
  check("cache: an unknown conversation falls back to the account share, and says so",
    cacheChip() && cacheChip().value === "49.2%" && /今日/.test(cacheChip().title),
    JSON.stringify(cacheChip() && { v: cacheChip().value, t: cacheChip().title }));
  cacheThread = "t-cache";
  await cachePoll();
  await cachePoll();
  await tick();

  pushCache({ hit_rate_pct: 49.2, cache_basis: "transcripts", cache_window: "7d" });
  await tick();
  check("cache: a recomputed share says so, and says which window it covers",
    cacheChip() && cacheChip().value === "49.2%" && /转录重算/.test(cacheChip().title)
      && /7 天/.test(cacheChip().title), JSON.stringify(cacheChip() && cacheChip().title));
  pushCache({ hit_rate_pct: 61.0, cache_basis: "buckets", cache_window: "today" });
  await tick();
  check("cache: the billing buckets are named as the buckets, not as a recomputation",
    cacheChip() && /计费桶/.test(cacheChip().title) && !/转录/.test(cacheChip().title),
    JSON.stringify(cacheChip() && cacheChip().title));

  // An unlabelled source must produce no tooltip rather than a guessed one, and the
  // payload's own strings must never become markup (D-3).
  pushCache({
    hit_rate_pct: "<img src=x onerror=alert(1)>",
    cache_basis: "<script>x</script>", cache_window: "<b>",
  });
  await tick();
  check("cache: an unnamed source falls back to this thread's own counters, with no injected text",
    cacheChip() && cacheChip().value === "80.0%" && /本对话/.test(cacheChip().title)
      && !/onerror|<script>/.test(cacheChip().html),
    JSON.stringify(cacheChip() && { v: cacheChip().value, t: cacheChip().title }));

  // ---- the output pace is sampled from this thread's moving counter ----
  // `usage.totalTokensOut` is a cached period aggregate and never moves (D-12), so
  // tok/s has to come from this thread's sessionStats counter, divided only by the
  // polls where that counter advanced (D-7).
  const rateWorld = composerDoc("zh-Hans");
  let generated = 1000;
  let rateThread = "t-rate";
  let statsBroken = false;
  const rateRun = run({
    doc: rateWorld.doc,
    electronAPI: {
      accountOverview: async () => ({ success: true, overview: OVERVIEW }),
      getAppState: async () => ({ success: true, state: { activeThreadId: rateThread } }),
      sessionStats: async () => (statsBroken ? { success: false, error: "no such session" } : {
        success: true,
        stats: {
          branches: 1, messages: 2, contextUsage: { current: 1000, limit: 32000 },
          tokens: { input: 100, output: generated, cacheRead: 0, cacheWrite: 0 },
        },
      }),
    },
  });
  const rateHtml = () => findById(rateWorld.doc.documentElement, "command-code-quota-widget")
    .shadow.getElementById("row").innerHTML;
  // Read the number back rather than matching a fixed string: the fixture's polls
  // still cost real milliseconds, so the pace carries a rounding-sized jitter.
  const rateValue = () => {
    const match = /data-metric="rate"><b>[^<]*<\/b><em>([\d.]+) tok\/s</.exec(rateHtml());
    return match ? Number(match[1]) : NaN;
  };
  // Every sample is stamped with the service clock the payload carries, so pushing a
  // server_time 2.5s ahead walks the poll cadence forward without waiting for a timer.
  let virtualMs = 0;
  const bump = (ms) => {
    virtualMs += ms;
    rateRun.win.window.__ccqUpdate({
      version: VERSION, server_time: Date.now() + virtualMs, rates: {}, projections: {},
    });
  };
  const poll = async () => { await rateRun.fire("timeout"); await tick(); };

  await poll();   // the first cycle only adopts the thread id
  bump(2500); await poll();
  bump(2500); await poll();
  check("sample: a counter that never moves shows no number, not a zero",
    !isFinite(rateValue()) && /data-metric="rate"><b>[^<]*<\/b><em>—/.test(rateHtml()),
    rateHtml().slice(0, 200));

  generated = 1800;
  bump(2500); await poll();
  check("sample: one 2.5s busy interval is not yet a pace", !isFinite(rateValue()),
    String(rateValue()));
  generated = 2600;
  bump(2500); await poll();
  check("sample: tok/s divides by the busy time only (1600 tok over 5s)",
    Math.abs(rateValue() - 320) <= 3, `${rateValue()} tok/s`);

  const held = rateValue();
  bump(2500); await poll();   // the model went quiet for one poll
  check("sample: an idle poll does not deflate the pace",
    Math.abs(rateValue() - held) <= 0.05, `${held} -> ${rateValue()}`);

  generated = 900;
  bump(2500); await poll();   // regenerated answer: the counter went backwards
  check("sample: a regressed counter voids the span it came from", !isFinite(rateValue()),
    String(rateValue()));

  generated = 2000;
  bump(2500); await poll();
  generated = 3100;
  bump(2500); await poll();
  check("sample: a rebuilt series reports the new pace", Math.abs(rateValue() - 440) <= 4,
    `${rateValue()} tok/s`);

  statsBroken = true;
  bump(2500); await poll();
  check("sample: a sessionStats that stops answering takes the pace down with it",
    !isFinite(rateValue()), `${rateValue()} tok/s`);
  statsBroken = false;
  generated = 4000;
  bump(2500); await poll();
  generated = 5200;
  bump(2500); await poll();
  generated = 6400;
  bump(2500); await poll();
  check("sample: the pace rebuilds when stats answer again", Math.abs(rateValue() - 480) <= 5,
    `${rateValue()} tok/s`);

  rateThread = "t-other";
  bump(2500); await poll();
  bump(2500); await poll();
  check("sample: switching thread starts a fresh counter series", !isFinite(rateValue()),
    String(rateValue()));

  // Coming back must not restart the measurement from nothing - the reading used to be
  // wiped on every switch, which is what "指标数据不再自动清空" is about.
  rateThread = "t-rate";
  bump(2500); await poll();
  bump(2500); await poll();
  check("sample: returning to a conversation restores its own pace",
    Math.abs(rateValue() - 480) <= 6, `${rateValue()} tok/s`);

  // ... and the memory is bounded: enough other conversations evict the oldest one.
  for (let index = 0; index < 12; index += 1) {
    rateThread = `t-fill-${index}`;
    bump(2500); await poll();
    bump(2500); await poll();
  }
  rateThread = "t-rate";
  bump(2500); await poll();
  bump(2500); await poll();
  check("sample: kept series are bounded to the most recent conversations",
    !isFinite(rateValue()), `${rateValue()} tok/s`);

  // A trickle is not a speed. Measured on the real board with the backend down: the counter
  // crept a few dozen tokens across a long window and the chip published "0.3 tok/s".
  const trickleWorld = composerDoc("zh-Hans");
  let trickled = 0;
  const trickleRun = run({
    doc: trickleWorld.doc,
    electronAPI: {
      accountOverview: async () => ({ success: true, overview: OVERVIEW }),
      getAppState: async () => ({ success: true, state: { activeThreadId: "t-trickle" } }),
      sessionStats: async () => ({
        success: true,
        stats: { branches: 1, messages: 1, contextUsage: { current: 10, limit: 100 },
          tokens: { input: 10, output: trickled, cacheRead: 0, cacheWrite: 0 } },
      }),
    },
  });
  let trickMs = 0;
  const trickBump = (ms) => {
    trickMs += ms;
    trickleRun.win.window.__ccqUpdate({
      version: VERSION, server_time: Date.now() + trickMs, rates: {}, projections: {},
    });
  };
  const trickPoll = async () => { await trickleRun.fire("timeout"); await tick(); };
  const trickRate = () => {
    const html = findById(trickleWorld.doc.documentElement, "command-code-quota-widget")
      .shadow.getElementById("row").innerHTML;
    const match = /data-metric="rate"><b>[^<]*<\/b><em>([\d.]+) tok\/s</.exec(html);
    return match ? Number(match[1]) : NaN;
  };
  await trickPoll();
  for (let index = 0; index < 8; index += 1) {
    trickled += 6; trickBump(2500); await trickPoll();
  }
  check("sample: a 48-token trickle over 20s is poll noise, not a published speed",
    !isFinite(trickRate()), `${trickRate()} tok/s`);
  for (let index = 0; index < 3; index += 1) {
    trickled += 900; trickBump(2500); await trickPoll();
  }
  check("sample: a real burst is published again", isFinite(trickRate()) && trickRate() > 50,
    `${trickRate()} tok/s`);

  // ---- the per-conversation total ----
  // Same `sessionStats` reply as `ctx`, summed input+output: the same pool the panel's
  // per-conversation rows add up. The failure this pins is a chip that outlives its
  // conversation - `state.stats` is dropped when the thread changes, so a leftover here
  // would print the previous chat's total under this chat's label.
  const sessWorld = composerDoc("zh-Hans");
  const SESS = {
    // A conversation mid-flight: the host has counted both directions.
    "t-a": { input: 1200, output: 3400, messages: 8 },
    // Nothing in this chat yet, so a zero is a reading rather than a gap.
    "t-b": { input: 0, output: 0, messages: 0 },
    // The host stopped reporting one direction: the total is unknown, not smaller.
    "t-c": { input: undefined, output: 700, messages: 4 },
    // Measured on the real host (2026-10-18): a conversation with 261 messages and 1326
    // logged calls came back as tokens 0 - the process counters were never seeded.
    "t-d": { input: 0, output: 0, messages: 261 },
  };
  let sessThread = "t-a";
  let sessBroken = false;
  const sessRun = run({
    doc: sessWorld.doc,
    electronAPI: {
      accountOverview: async () => ({ success: true, overview: OVERVIEW }),
      getAppState: async () => ({ success: true, state: { activeThreadId: sessThread } }),
      sessionStats: async () => (sessBroken ? { success: false, error: "no such session" } : {
        success: true,
        stats: {
          branches: 1, messages: SESS[sessThread].messages, contextUsage: { current: 10, limit: 100 },
          tokens: { input: SESS[sessThread].input, output: SESS[sessThread].output,
                    cacheRead: 5, cacheWrite: 6 },
        },
      }),
    },
  });
  const sessRow = () => findById(sessWorld.doc.documentElement, "command-code-quota-widget")
    .shadow.getElementById("row").innerHTML;
  const sessText = () => {
    const match = /data-metric="session"><b>([^<]*)<\/b><em>([^<]*)</.exec(sessRow());
    return match ? { label: match[1], value: match[2] } : null;
  };
  const sessPoll = async () => { await sessRun.fire("timeout"); await tick(); };
  // Null-safe reads: a board that has no such chip must fail these checks, not
  // abort the driver before the other metrics are tested.
  const sess = () => sessText() || { label: "(no chip)", value: "(no chip)" };
  await sessPoll();   // the first cycle only adopts the thread id
  await sessPoll();
  check("session: the chip prints this conversation's input+output, in compact form",
    sessText() && sessText().value === "4.6K", JSON.stringify(sess()));
  check("session: the label comes from the board's own locale",
    sessText() && sessText().label === "本对话", sess().label);
  const tokensText = () => {
    const match = /data-metric="tokens"><b>[^<]*<\/b><em>([^<]*)</.exec(sessRow());
    return match ? match[1] : null;
  };
  check("session: the two pools stay two pools - the period total is not the chat total",
    tokensText() === "351.47M" && Boolean(sessText()) && sessText().value !== tokensText(),
    `tokens=${tokensText()} session=${sess().value}`);

  sessThread = "t-b";
  await sessPoll();
  await sessPoll();
  check("session: a conversation with nothing in it reads a real zero, not the last one's total",
    sessText() && sessText().value === "0", JSON.stringify(sessText()));

  // A host that stops reporting one of the two counters is the reason this sums
  // strictly: `0 + output` would print a real-looking total for a chat whose
  // input is simply unknown (D-2).
  sessThread = "t-c";
  await sessPoll();
  await sessPoll();
  check("session: one missing counter is a dash, not a total padded with a zero",
    sessText() && sessText().value === "—", JSON.stringify(sessText()));

  // The measured reopen: 261 messages, 1326 logged calls on disk, and a host that answers
  // zero because its counters only cover what this process watched. That zero is a gap, so
  // the board says so instead of printing `0` where the panel prints 642M.
  sessThread = "t-d";
  await sessPoll();
  await sessPoll();
  check("session: a zero beside a non-empty transcript is a dash, not a fake total",
    sessText() && sessText().value === "—", JSON.stringify(sessText()));

  // ---- the transcript table inside the push is what answers that case ----
  // The page cannot fetch (the host's CSP pins `connect-src 'self'`), so the service puts the
  // per-conversation totals in the payload it already pushes, keyed by thread id.
  const pushTable = (table) => sessRun.win.window.__ccqUpdate({
    version: VERSION,
    server_time: Date.now(),
    monthly: { cap: 20, remaining: 7.2, reset_at: Date.now() + 18 * 86400e3 },
    rates: {}, projections: {},
    conversations: table,
  });
  await pushTable({ "t-d": { tokens: 642332836, requests: 1326 } });
  await tick();
  check("session: the resumed conversation reads the transcript total",
    sessText() && sessText().value === "642.33M", JSON.stringify(sess()));

  // Keyed lookup, not "some number arrived": a table that only knows other conversations must
  // never fill this one.
  await pushTable({ "t-other": { tokens: 999999999, requests: 500 } });
  await tick();
  check("session: another conversation's total is never borrowed",
    sessText() && sessText().value === "—", JSON.stringify(sess()));

  // Both sources count the same pool and neither count goes down, so the larger is the fresher.
  await pushTable({ "t-d": { tokens: 642332836, requests: 1326 } });
  await tick();
  sessThread = "t-a";
  await sessPoll();
  await sessPoll();
  await pushTable({ "t-a": { tokens: 900000, requests: 3 } });
  await tick();
  check("session: the table wins while the host counter is behind it",
    sessText() && sessText().value === "900.0K", JSON.stringify(sess()));
  await pushTable({ "t-a": { tokens: 1200, requests: 1 } });
  await tick();
  check("session: the live counter wins once it passes a stale table",
    sessText() && sessText().value === "4.6K", JSON.stringify(sess()));
  await pushTable({});
  await tick();
  check("session: with no table at all the reading is still the counters' own",
    sessText() && sessText().value === "4.6K", JSON.stringify(sess()));

  sessBroken = true;
  await sessPoll();
  check("session: a sessionStats that stops answering goes to a dash, not a stale total",
    sessText() && sessText().value === "—", JSON.stringify(sessText()));

  // ---- the conversation's own cost, and the pace the carrier actually timed ----
  const chipText = (id) => {
    const match = new RegExp(`data-metric="${id}"><b>[^<]*<\\/b><em>([^<]*)<`).exec(sessRow());
    return match ? match[1] : null;
  };
  const chipTitle = (id) => {
    const match = new RegExp(`title="([^"]*)" data-metric="${id}"`).exec(sessRow());
    return match ? match[1] : "";
  };
  const pushBoth = (rates, table) => sessRun.win.window.__ccqUpdate({
    version: VERSION, server_time: Date.now(), rates, projections: {}, conversations: table,
  });
  pushBoth({}, {
    "t-a": { tokens: 642332836, requests: 1326, cache_read: 320000000, input: 322332836,
             cost: 12.5, out: 1200, active_ms: 60000 },
  });
  await tick();
  check("chatcost: the conversation's own cost reaches the board",
    chipText("chatcost") === "$12.50", String(chipText("chatcost")));
  check("rate: timed calls make this conversation's own pace, labelled as measured",
    chipText("rate") === "20.0 tok/s" && /载体掐表/.test(chipTitle("rate")),
    `${chipText("rate")} | ${chipTitle("rate")}`);
  check("requests: the row's own call count is shown as this conversation's",
    chipText("requests") === "1.3K" && /只算当前这一个对话/.test(chipTitle("requests")),
    `${chipText("requests")} | ${chipTitle("requests")}`);

  // No measured row for this chat: the retained ledger answers, and says which one it is.
  pushBoth({ tokens_per_sec: 61 }, {});
  await tick();
  check("rate: with no measured row the ledger answers, and names itself",
    chipText("rate") === "61.0 tok/s" && /账户全部实测留存/.test(chipTitle("rate")),
    `${chipText("rate")} | ${chipTitle("rate")}`);
  check("requests: a conversation with no row never keeps the per-chat label",
    chipText("requests") !== "1.3K" && !/只算当前这一个对话/.test(chipTitle("requests")),
    `${chipText("requests")} | ${chipTitle("requests")}`);

  // And the cost of another conversation must never fill this one's chip.
  pushBoth({}, { "t-someone-else": { tokens: 10, requests: 1, cache_read: 0, input: 10,
                                      cost: 99.99, out: 10, active_ms: 1000 } });
  await tick();
  check("chatcost: another conversation's cost is never borrowed",
    chipText("chatcost") === null || chipText("chatcost") === "—",
    String(chipText("chatcost")));

  // ---- the monthly ceiling must survive the backend being down ----
  // Measured on the user's machine on 2026-10-18 with no service answering: the meter fell
  // back to "largest balance seen this period" (7.16) and drew it in the identical shape as
  // the real plan cap (10), then lost the bar entirely once the host's overview went partial.
  const planWorld = composerDoc("zh-Hans");
  const planStore = fakeStorage();
  const planWrites = { n: 0 };
  const baseSetItem = planStore.setItem;
  planStore.setItem = (key, value) => {
    if (key === "command-code-quota-plan-v1") planWrites.n += 1;
    return baseSetItem(key, value);
  };
  const planOverview = JSON.parse(JSON.stringify(OVERVIEW));
  planOverview.subscription = {
    planId: "individual-go-v1", status: "active",
    currentPeriodStart: "2026-10-01T00:00:00Z",
    currentPeriodEnd: new Date(Date.now() + 20 * 86400e3).toISOString(),
  };
  const planRun = run({
    doc: planWorld.doc,
    electronAPI: { accountOverview: async () => ({ success: true, overview: planOverview }) },
    storage: planStore,
  });
  await planRun.fire("timeout");
  await tick();
  const planRow = () => findById(planWorld.doc.documentElement, "command-code-quota-widget")
    .shadow.getElementById("row").innerHTML;
  const pushPlan = (monthly) => planRun.win.window.__ccqUpdate({
    version: VERSION, server_time: Date.now(), monthly, rates: {}, projections: {},
  });
  const planReset = Math.floor(Date.now() / 1000) * 1000 + 20 * 86400e3;
  pushPlan({ cap: 10, remaining: 4.25, reset_at: planReset });
  await tick();
  check("month: the plan cap the service reported draws the meter",
    /月<\/b><em>5\.75\/10/.test(planRow()), planRow().slice(0, 220));
  // The real payload carries a fixed period end; re-deriving it per push would make the
  // "unchanged ceiling is not rewritten" claim test nothing.
  pushPlan({ cap: 10, remaining: 4.25, reset_at: planReset });
  await tick();
  check("month: an unchanged ceiling is not rewritten to storage on every poll",
    planWrites.n === 1, `writes=${planWrites.n}`);
  pushPlan({});
  await tick();
  check("month: with no service the remembered ceiling keeps the bar rather than collapsing to text",
    /月<\/b><em>2\.80\/10/.test(planRow()) && !/cr 剩余/.test(planRow()), planRow().slice(0, 220));
  check("month: the fingerprint says which ceiling is in play",
    /mmem/.test(planRun.win.window.__ccqProbe().fingerprint), planRun.win.window.__ccqProbe().fingerprint);
  // The exact shape of the second screenshot: the host answered with credits but no
  // subscription block, and the meter collapsed to plain text.
  delete planOverview.subscription;
  pushPlan({});
  await tick();
  check("month: a host overview with no subscription keeps the meter rather than dropping the bar",
    /月<\/b><em>2\.80\/10/.test(planRow()) && !/cr 剩余/.test(planRow()), planRow().slice(0, 220));
  planOverview.subscription = {
    planId: "individual-go-v1", status: "active",
    currentPeriodStart: "2026-11-01T00:00:00Z",
    currentPeriodEnd: new Date(Date.now() + 20 * 86400e3).toISOString(),
  };
  pushPlan({});
  await tick();
  check("month: a new billing period retires the remembered ceiling",
    !/\/10</.test(planRow()) && /月<\/b><em>0\/7\.2/.test(planRow()), planRow().slice(0, 220));
  pushPlan({ cap: 30, remaining: 12 });
  await tick();
  check("month: a live plan cap still beats the memory", /月<\/b><em>18\/30/.test(planRow()),
    planRow().slice(0, 220));

  const failed = results.filter((r) => !r.ok);
  for (const r of results) {
    console.log(`${r.ok ? "PASS" : "FAIL"}  ${r.name}${r.detail ? `  -> ${r.detail}` : ""}`);
  }
  console.log(failed.length ? `${failed.length} FAILED` : "ALL PASSED");
  process.exitCode = failed.length ? 1 : 0;
})();
"""


LOCALE_DRIVER = r"""
const fs = require("fs");
const vm = require("vm");
const source = fs.readFileSync(process.argv[2], "utf8");
const marker = "const LOCALES = {";
const at = source.indexOf(marker);
if (at < 0) {
  console.log("FAIL could not locate LOCALES");
  process.exit(1);
}
const start = source.indexOf("{", at);
let depth = 0;
let quote = null;
let escape = false;
let end = -1;
for (let i = start; i < source.length; i += 1) {
  const ch = source[i];
  if (quote) {
    if (escape) { escape = false; continue; }
    if (ch === "\\") { escape = true; continue; }
    if (ch === quote) quote = null;
    continue;
  }
  if (ch === '"' || ch === "'" || ch === "`") { quote = ch; continue; }
  if (ch === "{") depth += 1;
  else if (ch === "}") {
    depth -= 1;
    if (depth === 0) { end = i; break; }
  }
}
if (end < 0) {
  console.log("FAIL could not parse LOCALES");
  process.exit(1);
}
const locales = vm.runInNewContext("(" + source.slice(start, end + 1) + ")");
const keys = Object.keys(locales.en).sort();
const params = (text) => [...String(text).matchAll(/\{(\w+)\}/g)].map((hit) => hit[1]).sort().join(",");
const issues = [];
for (const code of ["zh"]) {
  const other = Object.keys(locales[code]).sort();
  if (JSON.stringify(other) !== JSON.stringify(keys)) {
    issues.push(`${code}: keys ${other.join(",")} != ${keys.join(",")}`);
  }
  for (const key of keys) {
    if (!Object.prototype.hasOwnProperty.call(locales[code], key)) continue;
    if (params(locales[code][key]) !== params(locales.en[key])) {
      issues.push(`${code}.${key}: {${params(locales[code][key])}} != {${params(locales.en[key])}}`);
    }
  }
}
if (issues.length) {
  console.log(`FAIL\n${issues.join("\n")}`);
  process.exit(1);
}
console.log(`PASS ${keys.length} keys aligned`);
"""


def node_available() -> bool:
    return shutil.which("node") is not None


@unittest.skipUnless(node_available(), "node is not installed")
class WidgetLocaleParityTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.driver = Path(self._tmp.name) / "locale_driver.js"
        self.driver.write_text(LOCALE_DRIVER, encoding="utf-8")

    def run_driver(self, target: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["node", str(self.driver), str(target)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )

    def test_dictionaries_stay_aligned(self) -> None:
        result = self.run_driver(WIDGET)
        output = (result.stdout or "") + (result.stderr or "")
        self.assertEqual(result.returncode, 0, output)
        self.assertIn("PASS", output)

    def test_the_alignment_guard_fires_on_a_missing_key(self) -> None:
        source = WIDGET.read_text(encoding="utf-8")
        broken = source.replace('      week: "周",\n', "", 1)
        self.assertNotEqual(broken, source, "the sabotage anchor moved; update this test")
        target = Path(self._tmp.name) / "widget-broken.js"
        target.write_text(broken, encoding="utf-8")
        result = self.run_driver(target)
        self.assertNotEqual(result.returncode, 0, "a missing key must fail the parity guard")
        self.assertIn("FAIL", (result.stdout or "") + (result.stderr or ""))


@unittest.skipUnless(node_available(), "node is not installed")
class WidgetBehaviourTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.driver = Path(self._tmp.name) / "driver.js"
        self.driver.write_text(NODE_DRIVER, encoding="utf-8")

    def run_driver(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["node", str(self.driver), str(WIDGET)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )

    def test_widget_behaviour(self) -> None:
        result = self.run_driver()
        output = (result.stdout or "") + (result.stderr or "")
        self.assertEqual(result.returncode, 0, f"node driver failed:\n{output}")
        self.assertIn("ALL PASSED", output)

    def test_widget_declares_its_contract(self) -> None:
        source = WIDGET.read_text(encoding="utf-8")
        for name in ("__ccqUpdate", "__ccqProbe", "__ccqDispose", "__ccqWidgetVersion"):
            self.assertIn(name, source, name)

    def test_widget_anchors_on_stable_semantic_classes(self) -> None:
        # The app ships an en/zh catalog, so aria-label and placeholder text
        # differ by locale and must never be used as an anchor.
        source = WIDGET.read_text(encoding="utf-8")
        self.assertIn("cc-composer", source)
        self.assertNotIn("Message Command Code", source)


if __name__ == "__main__":
    unittest.main()
