#!/usr/bin/env node
/* Native-surface fixture for ccq-gauge.
 *
 * Loads the real mod source against a stub cmd/fetch/clock and answers the questions
 * that would otherwise only surface inside the user's running host: does the widget
 * keep three 80-column lines for every payload shape, do two chats share one poller,
 * does a second process take over the lock, does headless stay off the network, and
 * does the usage observer survive a session rebind.
 *
 * Prints one JSON line and exits non-zero if any check failed.
 */
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const work = fs.mkdtempSync(path.join(os.tmpdir(), "ccq-native-"));
const modDir = path.join(work, "ccq-gauge");
const localAppData = path.join(work, "localappdata");
const logPath = path.join(localAppData, "CommandCodeQuota", "mod.log");
const lockPath = path.join(localAppData, "CommandCodeQuota", "mod.lock");
fs.mkdirSync(modDir, { recursive: true });
fs.mkdirSync(path.join(localAppData, "CommandCodeQuota"), { recursive: true });
process.env.LOCALAPPDATA = localAppData;

const shipped = fs.readFileSync(path.join(repo, "mod", "index.ts"), "utf8");
fs.writeFileSync(path.join(modDir, "index.mts"), shipped);
fs.writeFileSync(path.join(modDir, "package.json"), fs.readFileSync(path.join(repo, "mod", "package.json")));
const fast = shipped
  .replace("const CLAIM_RETRY_MS = 10_000;", "const CLAIM_RETRY_MS = 40;")
  .replace("const POLLER_STALE_MS = 10_000;", "const POLLER_STALE_MS = 40;");
if (!fast.includes("CLAIM_RETRY_MS = 40") || !fast.includes("POLLER_STALE_MS = 40")) {
  process.stdout.write(`${JSON.stringify({ ok: false, total: 1, passed: 0 })}\nFAIL cannot shorten the clocks\n`);
  process.exit(1);
}
fs.writeFileSync(path.join(modDir, "index.fast.mts"), fast);

const checks = [];
const check = (name, pass, detail = "") => checks.push({ name, pass: Boolean(pass), detail: String(detail).slice(0, 240) });
const settle = (ms = 0) => new Promise((resolve) => setTimeout(resolve, ms));
const strip = (text) => String(text).replace(/\u001b\[[0-9;]*m/g, "");
const visible = (text) => [...strip(text)].reduce((sum, ch) => {
  const cp = ch.codePointAt(0) || 0;
  return sum + (cp >= 0x1100 && cp <= 0x115f || cp >= 0x2e80 && cp <= 0xa4cf ? 2 : 1);
}, 0);

const NOW = Date.now();
const windows = () => ({
  five_hour: { kind: "five_hour", label: "5 小时", used: 4.5, cap: 14, remaining: 9.5, remaining_pct: 67.9, reset_at: NOW + 2 * 3600_000, available: true, note: "" },
  weekly: { kind: "weekly", label: "本周", used: 5, cap: 30, remaining: 25, remaining_pct: 83.3, reset_at: NOW + 3 * 86400_000, available: true, note: "" },
  monthly: { kind: "monthly", label: "本月", used: 31.5, cap: 70, remaining: 38.5, remaining_pct: 55, reset_at: NOW + 12 * 86400_000, available: true, note: "" },
});
const payload = (patch = {}) => ({
  version: "22",
  mode: "live",
  server_time: NOW,
  windows: windows(),
  monthly: { cap: 70, remaining: 38.5, reset_at: NOW + 12 * 86400_000 },
  rates: { window_ms: 0, tokens_per_sec: 38.7, hit_rate_pct: 91.2, basis: "records" },
  projections: { five_hour: { remaining: 9.5, reset_at: NOW + 2 * 3600_000, burn_per_hour: 1.2, burn_span_ms: 3600_000, minutes_left: 475, exhaust_at: 0, verdict: "after_reset" } },
  conversations: {},
  fresh: { state: "live", configured: true, fetched_at: NOW - 2000, age_ms: 2000, refresh_seconds: 120, refreshing: false, last_error: "", usage_error: "" },
  host: { theme: "dark" },
  ...patch,
});

let served = payload();
let fetches = 0;
const usagePosts = [];
const focusPosts = [];
globalThis.fetch = async (url, init) => {
  const target = String(url || "");
  if (target.includes("/api/focus")) {
    const body = JSON.parse(String(init?.body || "{}"));
    focusPosts.push(body);
    return { ok: true, status: 200, json: async () => ({ ok: true }) };
  }
  if (target.includes("/api/usage/local")) {
    const records = JSON.parse(String(init?.body || "{}")).records || [];
    usagePosts.push(records);
    return { ok: true, status: 200, json: async () => ({ ok: true, inserted: records.length }) };
  }
  fetches += 1;
  return { ok: true, status: 200, json: async () => served };
};

const hostIds = [];
const startHost = async (options) => {
  const { pid, caps = { status: true, surface: true }, entry = "index.mts", fresh = false, bind = true } = options;
  Object.defineProperty(process, "pid", { value: pid, configurable: true, writable: true });
  if (fresh) {
    delete globalThis.__ccqGauge;
    delete globalThis.__ccqGaugeNative;
    delete globalThis.__ccqGaugeUsage;
  }
  const record = {
    widgets: [],
    panes: [],
    status: [],
    commands: [],
    state: [],
    handlers: new Map(),
    hooks: {},
    timers: [],
    opens: [],
    disposed: [],
  };
  const cmd = {
    name: "ccq-gauge",
    cwd: modDir,
    ui: {
      capabilities: {
        get status() { return caps.status; },
        get surface() { return caps.surface; },
      },
      widget: (params) => {
        record.widgets.push(params);
        return { dispose: () => record.disposed.push("widget") };
      },
      pane: (params) => {
        record.panes.push(params);
        return { dispose: () => record.disposed.push("pane") };
      },
      openPane: (id) => record.opens.push(id),
      setStatus: (text) => {
        record.status.push(text);
        return { dispose: () => {} };
      },
    },
    addCommand: (params) => record.commands.push(params),
    state: {
      set: (key, value) => record.state.push({ key, value }),
      get: () => undefined,
    },
    clock: {
      every: (ms, callback) => {
        const timer = { ms, callback, disposed: false };
        record.timers.push(timer);
        return { dispose: () => { timer.disposed = true; } };
      },
    },
    hooks: (hooks) => { Object.assign(record.hooks, hooks); },
    on: (event, handler) => {
      if (!record.handlers.has(event)) record.handlers.set(event, new Set());
      const set = record.handlers.get(event);
      set.add(handler);
      return { dispose: () => set.delete(handler) };
    },
    getContextUsage: () => ({ tokens: 68000, contextWindow: 200000, percent: 34 }),
    getModel: () => "deepseek/deepseek-v4.1-flash",
    fire: (event, data) => {
      for (const handler of [...(record.handlers.get(event) || [])]) handler(data);
    },
  };
  const mod = await import(pathToFileURL(path.join(modDir, entry)).href + `?host=${hostIds.length}`);
  hostIds.push(pid);
  await mod.default(cmd);
  if (bind && record.hooks.onSessionStart) {
    record.hooks.onSessionStart({ source: "startup", sessionId: "sess-1" });
  }
  const timer = (ms) => record.timers.filter((item) => item.ms === ms && !item.disposed).pop();
  return { record, cmd, caps, timer };
};

const readLock = () => {
  try {
    return JSON.parse(fs.readFileSync(lockPath, "utf8"));
  } catch {
    return null;
  }
};
const logLines = () => {
  try {
    return fs.readFileSync(logPath, "utf8").split(/\r?\n/).filter(Boolean);
  } catch {
    return [];
  }
};

// ---- Phase A: one host, every payload shape ---------------------------------------
const first = await startHost({ pid: 11111 });
await settle(30);
check("the host registers one widget, one pane, one /ccq command", first.record.widgets.length === 1 && first.record.panes.length === 1 && first.record.commands.some((item) => item.name === "ccq"), JSON.stringify({ widgets: first.record.widgets.length, panes: first.record.panes.length, commands: first.record.commands.map((item) => item.name) }));
check("the widget asks to draw edge to edge above the editor", first.record.widgets[0]?.placement === "above-editor" && first.record.widgets[0]?.isFullWidth === true, JSON.stringify({ placement: first.record.widgets[0]?.placement, full: first.record.widgets[0]?.isFullWidth }));

const render = () => first.record.widgets[0].render({ width: 80 });
const three = render();
check("the widget is exactly three lines", three.length === 3, JSON.stringify(three.map(strip)));
check("every line fits 80 columns", three.every((line) => visible(line) <= 80), three.map((line) => `${visible(line)}:${strip(line)}`).join(" | "));
check("the first line draws all three windows", ["5h", "wk", "mo", "68%", "83%", "55%"].every((needle) => strip(three[0]).includes(needle)), strip(three[0]));
check("the second line falls back to the account rate with a ~ marker", strip(three[1]).includes("~38.7") && strip(three[1]).includes("ctx 34% 68k/200k"), strip(three[1]));
check("the third line says the service is up", strip(three[2]).includes("svc ok"), strip(three[2]));
check(
  "the chat claims focus and reports the host's context",
  focusPosts.some((body) => body.session_id === "sess-1" && body.context?.percent === 34 && body.context?.tokens === 68000 && body.context?.window === 200000),
  JSON.stringify(focusPosts.slice(-2)),
);

served = payload({ version: "999" });
first.cmd.fire("run_start", { sessionId: "sess-1" });
first.timer(2500)?.callback();
await settle(30);
check("a foreign payload version is still drawn", strip(first.record.widgets[0].render({ width: 80 })[0]).includes("68%"), strip(first.record.widgets[0].render({ width: 80 })[0]));

served = payload({ conversations: { "sess-1": { tokens: 128000, requests: 12, cache_read: 96000, input: 118000, cost: 0.42, out: 10000, active_ms: 237500 } } });
first.timer(2500)?.callback();
await settle(30);
const local = first.record.widgets[0].render({ width: 80 });
check("a timed conversation replaces the account rate without ~", strip(local[1]).includes("42.1") && !strip(local[1]).includes("~42.1"), strip(local[1]));
check("the chat line carries cost, tokens and requests", strip(local[2]).includes("chat $0.42") && strip(local[2]).includes("128k tok") && strip(local[2]).includes("12 req"), strip(local[2]));

served = { version: "22", mode: "live", monthly: { cap: 70, remaining: 38.5, reset_at: NOW + 12 * 86400_000 }, rates: {}, conversations: {}, fresh: { state: "live" } };
first.timer(2500)?.callback();
await settle(30);
const old = first.record.widgets[0].render({ width: 80 });
check("a service without windows degrades to dashes and keeps the monthly fallback", strip(old[0]).includes("5h ") && strip(old[0]).includes("—") && strip(old[0]).includes("55%"), strip(old[0]));

served = payload();
first.timer(2500)?.callback();
await settle(30);
const pane = first.record.panes[0].render({ width: 80 });
const paneText = JSON.stringify(pane);
check("the pane names all four sections", ["额度窗口", "吞吐与缓存", "本对话", "服务"].every((needle) => paneText.includes(needle)), paneText.slice(0, 240));
check("the pane draws the reset countdown", paneText.includes("重置"), paneText.slice(0, 240));

const lock = readLock();
check("the poller claims the lock as a native surface", lock?.native === true && lock?.surface === "native" && lock?.carrier === true && lock?.version === "0.2.0" && lock?.injected === true, JSON.stringify(lock));

// Opening a chat is not a run: the factory must draw the widget before onSessionStart.
const opened = await startHost({ pid: 11111, bind: false });
await settle(30);
const openedLines = opened.record.widgets[0]?.render({ width: 80 }) ?? [];
check("an opened chat draws before any run", opened.record.widgets.length === 1 && opened.record.panes.length === 1 && opened.record.status.length > 0, JSON.stringify({ widgets: opened.record.widgets.length, panes: opened.record.panes.length, status: opened.record.status.length }));
check("the pre-run widget keeps three 80-column rows", openedLines.length === 3 && openedLines.every((line) => visible(line) <= 80), openedLines.map((line) => `${visible(line)}:${strip(line)}`).join(" | "));
check("opening a second chat still starts no second poller", opened.record.timers.filter((item) => item.ms === 2500).length === 0, JSON.stringify(opened.record.timers.map((item) => item.ms)));

// ---- Phase B: two chats in one process share one poller ---------------------------
const beforeFetches = fetches;
const second = await startHost({ pid: 11111 });
await settle(30);
check("a second chat starts no second poller", second.record.timers.filter((item) => item.ms === 2500).length === 0, JSON.stringify(second.record.timers.map((item) => item.ms)));
check("the second chat still draws the shared snapshot", strip(second.record.widgets[0].render({ width: 80 })[0]).includes("68%"), strip(second.record.widgets[0].render({ width: 80 })[0]));
check("loading a second chat costs no extra fetch", fetches === beforeFetches, `before=${beforeFetches} after=${fetches}`);

// The poller's host goes away without handing anything back. The other chat must take
// over on its own tick instead of showing a frozen snapshot for the life of the process.
const pollerTimer = first.timer(2500);
if (pollerTimer) pollerTimer.disposed = true;
globalThis.__ccqGaugeNative.polledAt = Date.now() - 20_000;
second.timer(1000)?.callback();
await settle(30);
check("a dead poller is replaced by the next chat's tick", second.record.timers.some((item) => item.ms === 2500 && !item.disposed), JSON.stringify(second.record.timers.map((item) => `${item.ms}:${item.disposed}`)));
check("the takeover is logged", logLines().some((line) => line.includes("POLLER-STALE")), logLines().filter((line) => line.includes("POLLER")).slice(-2).join(" / "));

// ---- Phase C: the cross-process claim ---------------------------------------------
fs.rmSync(lockPath, { force: true });
const fastFirst = await startHost({ pid: 22222, entry: "index.fast.mts", fresh: true });
await settle(30);
const claimA = readLock();
check("the first process takes a fresh claim", claimA?.token === "22222#1" && claimA?.carrier === true, JSON.stringify(claimA));

const fastSecond = await startHost({ pid: 33333, entry: "index.fast.mts", fresh: true });
await settle(30);
check("a second process polls but does not steal a fresh claim", readLock()?.token === "22222#1" && fastSecond.record.timers.some((item) => item.ms === 2500), JSON.stringify({ lock: readLock()?.token, timers: fastSecond.record.timers.map((item) => item.ms) }));
check("a busy claim is logged, not treated as death", logLines().some((line) => line.includes("carrier=busy")), logLines().filter((line) => line.includes("POLLER")).slice(-1).join(""));

const held = readLock();
fs.writeFileSync(lockPath, JSON.stringify({ ...held, at: Date.now() - 60_000 }));
fastSecond.timer(40)?.callback();
await settle(30);
check("an aged-out claim is promoted", readLock()?.token === "33333#1" && readLock()?.carrier === true && logLines().some((line) => line.includes("CLAIM-LATE")), JSON.stringify(readLock()));

fastSecond.record.hooks.onSessionEnd?.({ reason: "shutdown" });
await settle(30);
check("a shutdown hands the claim back", readLock() === null || readLock()?.token !== "33333#1", JSON.stringify(readLock()));

// ---- Phase D: status survives a rebind --------------------------------------------
const beforeStatus = second.record.status.length;
second.record.status.length = 0;
second.record.hooks.onSessionStart?.({ source: "reload", sessionId: "sess-2" });
check("a rebind rewrites the status row", second.record.status.length > 0 && second.record.status[0] === second.record.status[second.record.status.length - 1], `writes=${second.record.status.length} text=${second.record.status[0]}`);

// ---- Phase E: M-4 survives the same rebind ----------------------------------------
const beforePosts = usagePosts.length;
second.cmd.fire("model_request_start", {});
second.cmd.fire("model_request_end", { usage: { inputTokens: 1000, outputTokens: 200, costUsd: 0.01 }, model: "deepseek/deepseek-v4.1-flash" });
await settle(30);
check("the rebind keeps exactly one request observer", usagePosts.length === beforePosts + 1, `posts=${usagePosts.length - beforePosts} rows=${JSON.stringify(usagePosts.at(-1))}`);
check("the usage row carries the session and a measured duration", usagePosts.at(-1)?.[0]?.session === "sess-2" && usagePosts.at(-1)?.[0]?.duration_ms >= 0, JSON.stringify(usagePosts.at(-1)));

// ---- Phase F: headless stays off the network and off the surface -------------------
const headlessFetches = fetches;
const headless = await startHost({ pid: 44444, caps: { status: false, surface: false }, fresh: true });
await settle(60);
check("headless registers no widget or pane", headless.record.widgets.length === 0 && headless.record.panes.length === 0, JSON.stringify({ widgets: headless.record.widgets.length, panes: headless.record.panes.length }));
check("headless writes no status segment", headless.record.status.length === 0, JSON.stringify(headless.record.status));
check("headless starts no poller or UI clock", !headless.record.timers.some((item) => item.ms === 2500 || item.ms === 1000), JSON.stringify(headless.record.timers.map((item) => item.ms)));
check("headless waits for a surface on a bounded clock", headless.record.timers.some((item) => item.ms === 500 && !item.disposed), JSON.stringify(headless.record.timers.map((item) => `${item.ms}:${item.disposed}`)));
check("headless does not poll the service", fetches === headlessFetches, `before=${headlessFetches} after=${fetches}`);
check("headless does not write a lock", readLock() === null, JSON.stringify(readLock()));
check("headless still observes model requests", (headless.record.handlers.get("model_request_end") || new Set()).size === 1, JSON.stringify([...headless.record.handlers.keys()]));

// ---- Phase G: a surface that arrives after the factory ----------------------------
const lateFetches = fetches;
const late = await startHost({ pid: 55555, caps: { status: false, surface: false }, bind: false, fresh: true });
await settle(30);
check("a host with no surface yet registers no widget", late.record.widgets.length === 0 && late.record.status.length === 0 && late.record.timers.some((item) => item.ms === 500 && !item.disposed), JSON.stringify({ widgets: late.record.widgets.length, status: late.record.status.length, timers: late.record.timers.map((item) => item.ms) }));
check("a host with no surface yet does not fetch", fetches === lateFetches, `before=${lateFetches} after=${fetches}`);

late.caps.status = true;
late.caps.surface = true;
late.timer(500)?.callback();
await settle(30);
check("a late surface registers the widget without a session start", late.record.widgets.length === 1 && late.record.panes.length === 1 && late.record.status.length > 0, JSON.stringify({ widgets: late.record.widgets.length, panes: late.record.panes.length, status: late.record.status.length }));
check("a late surface starts the poller and UI clock", late.record.timers.some((item) => item.ms === 2500 && !item.disposed) && late.record.timers.some((item) => item.ms === 1000 && !item.disposed), JSON.stringify(late.record.timers.map((item) => `${item.ms}:${item.disposed}`)));
check("a late surface starts fetching", fetches > lateFetches, `before=${lateFetches} after=${fetches}`);

const passed = checks.filter((item) => item.pass).length;
process.stdout.write(`${JSON.stringify({ ok: passed === checks.length, total: checks.length, passed })}\n`);
for (const item of checks.filter((entry) => !entry.pass)) {
  process.stdout.write(`FAIL ${item.name} :: ${item.detail}\n`);
}
fs.rmSync(work, { recursive: true, force: true });
process.exit(passed === checks.length ? 0 : 1);