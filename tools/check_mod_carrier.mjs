#!/usr/bin/env node
/* M-3 resource-discipline fixture.
 *
 * Loads the real mod source (mod/index.ts, copied to .mts so Node strips the types)
 * against a stub electron, a stub fetch and a stub cmd, and counts what the carrier
 * charges the user's host process for: intervals, page evaluations, status writes,
 * lock writes, temp files. LOCALAPPDATA points into a temp directory, so the real
 * %LOCALAPPDATA%\CommandCodeQuota\mod.log is never touched.
 *
 * Phase A runs the shipped clocks and answers "five chats, how many timers".
 * Phase B runs a copy whose CLAIM_RETRY_MS is shrunk, and answers the cross-process
 * questions that need to see a claim age out: stand-down, clean-quit handback, quick
 * restart, and a carrier that died without handing back.
 *
 * Prints one JSON line and exits non-zero if any check failed.
 */
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const work = fs.mkdtempSync(path.join(os.tmpdir(), "ccq-carrier-"));
const modDir = path.join(work, "ccq-gauge");
const localAppData = path.join(work, "localappdata");
const logPath = path.join(localAppData, "CommandCodeQuota", "mod.log");
const lockPath = path.join(localAppData, "CommandCodeQuota", "mod.lock");

const counted = {
  intervals: 0,
  cleared: 0,
  evaluates: [],
  status: [],
  fetches: 0,
  navHooks: 0,
  quits: [],
  rejections: [],
  usagePosts: [],
};
// What the usage POST answers, so one phase can be a transport failure and another a
// policy refusal without touching the payload poll.
let usageOutcome = "ok";
const USAGE_HINT = "/api/usage/local";
const liveTimers = new Set();
// The whole point for the host: nothing the carrier does may surface as an unhandled
// rejection, because the desktop app turns one into a modal crash dialog
// (out/main/index.js:32487 -> showCrashDialog).
process.on("unhandledRejection", (reason) => counted.rejections.push(String(reason).slice(0, 120)));
let hostile = false;

const realSetInterval = globalThis.setInterval;
const realClearInterval = globalThis.clearInterval;
const realSetTimeout = globalThis.setTimeout;
globalThis.setInterval = (...args) => {
  counted.intervals += 1;
  const handle = realSetInterval(...args);
  liveTimers.add(handle);
  return handle;
};
globalThis.clearInterval = (handle) => {
  if (liveTimers.delete(handle)) counted.cleared += 1;
  return realClearInterval(handle);
};
const stopAll = () => {
  for (const handle of [...liveTimers]) {
    realClearInterval(handle);
    counted.cleared += 1;
  }
  liveTimers.clear();
};

const panelWindow = {
  isDestroyed: () => false,
  webContents: {
    getType: () => "window",
    on: () => {
      if (hostile) {
        throw new Error("webContents is gone");
      }
      counted.navHooks += 1;
      return { dispose: () => {} };
    },
    executeJavaScript: (source) => {
      counted.evaluates.push(source);
      if (source.includes("getPerformanceSnapshot")) {
        // Evaluate the carrier's real page expression against the fake bridge rather than
        // handing it a canned object: a typo *inside* the expression has to go red too, and a
        // stub that answers whatever the expression asked for would paper over exactly that.
        return eval(source);
      }
      return Promise.resolve(source.startsWith("Boolean(") ? true : undefined);
    },
  },
};
globalThis.__ccqTestWindows = [panelWindow];
/* What the host's renderer would answer: `getAppState` always, and the 20ms ring only when
 * the diagnostics switch was on. Sample timestamps are built per call, because the carrier
 * keeps only the ones that fall inside the stall window. */
const bridgeState = {
  projectPath: "D:/sandbox/projA",
  projectName: "projA",
  threads: 3,
  projects: 4,
  perfEnabled: false,
};
globalThis.window = {
  electronAPI: {
    getAppState: async () => ({
      success: true,
      state: {
        projectPath: bridgeState.projectPath,
        projectName: bridgeState.projectName,
        threads: new Array(bridgeState.threads),
        projects: new Array(bridgeState.projects),
      },
    }),
    getPerformanceSnapshot: async () =>
      bridgeState.perfEnabled
        ? {
            enabled: true,
            eventLoopLag: {
              intervalMs: 20,
              samples: [
                { atEpochMs: Date.now() - 500, lagMs: 6980 },
                { atEpochMs: Date.now() - 60, lagMs: 2 },
                { atEpochMs: Date.now() - 20, lagMs: 1 },
              ],
            },
            processes: new Array(2),
            events: new Array(5),
          }
        : { enabled: false, events: [], processes: [] },
  },
};
// Working set is in kilobytes on this API, which is what the carrier turns into MB.
globalThis.__ccqTestMetrics = [
  { pid: 4242, type: "Tab", cpu: { percentCPUUsage: 12.5, idleWakeupsPerSecond: 300 }, memory: { workingSetSize: 220000 } },
  { pid: 4343, type: "GPU", cpu: { percentCPUUsage: 3, idleWakeupsPerSecond: 90 }, memory: { workingSetSize: 92160 } },
];

fs.mkdirSync(path.join(modDir, "node_modules", "electron"), { recursive: true });
fs.writeFileSync(
  path.join(modDir, "node_modules", "electron", "package.json"),
  JSON.stringify({ name: "electron", version: "0.0.0", type: "module", main: "index.js" }),
);
fs.writeFileSync(
  path.join(modDir, "node_modules", "electron", "index.js"),
  [
    "export const BrowserWindow = { getAllWindows: () => globalThis.__ccqTestWindows || [] };",
    "export const app = { once: (event, handler) => {",
    "  (globalThis.__ccqQuit ??= []).push({ pid: process.pid, event, handler });",
    "  return { dispose: () => {} };",
    "}, getAppMetrics: () => globalThis.__ccqTestMetrics || [] };",
    "",
  ].join("\n"),
);
fs.copyFileSync(path.join(repo, "app", "web", "widget.js"), path.join(modDir, "payload.js"));
fs.writeFileSync(
  path.join(modDir, "manifest.json"),
  JSON.stringify({ name: "ccq-gauge", widget_version: "19", payload_sha256: "fixture" }),
);
const shipped = fs.readFileSync(path.join(repo, "mod", "index.ts"), "utf8");
fs.writeFileSync(path.join(modDir, "index.mts"), shipped);
// The only difference is the clock the retry runs on, so one run can watch a claim age
// out without waiting out the shipped 30s window.
fs.writeFileSync(path.join(modDir, "index.fast.mts"), shipped.replace("const CLAIM_RETRY_MS = 10_000;", "const CLAIM_RETRY_MS = 400;"));
// A third copy with a fast push clock, so "gives up after five failing ticks" is a
// quarter-second of wall time instead of a dozen.
fs.writeFileSync(
  path.join(modDir, "index.tiny.mts"),
  shipped
    .replace("const CLAIM_RETRY_MS = 10_000;", "const CLAIM_RETRY_MS = 400;")
    .replace("const PUSH_INTERVAL_MS = 2500;", "const PUSH_INTERVAL_MS = 60;"),
);
// A fourth copy whose sampler rotates every 300 ms, so "a window that found nothing stays
// silent" is a claim about a real rotation instead of about a clock the fixture never reaches.
fs.writeFileSync(
  path.join(modDir, "index.rot.mts"),
  shipped
    .replace("const CLAIM_RETRY_MS = 10_000;", "const CLAIM_RETRY_MS = 400;")
    .replace("const PUSH_INTERVAL_MS = 2500;", "const PUSH_INTERVAL_MS = 60;")
    .replace("const PROFILE_ROTATE_MS = 60_000;", "const PROFILE_ROTATE_MS = 300;"),
);
if (!fs.readFileSync(path.join(modDir, "index.rot.mts"), "utf8").includes("PROFILE_ROTATE_MS = 300")) {
  process.stdout.write(`${JSON.stringify({ ok: false, total: 1, passed: 0 })}\nFAIL the fixture cannot shorten PROFILE_ROTATE_MS\n`);
  process.exitCode = 1;
  fs.rmSync(work, { recursive: true, force: true });
  process.exit(1);
}
if (!fs.readFileSync(path.join(modDir, "index.fast.mts"), "utf8").includes("CLAIM_RETRY_MS = 400")) {
  process.stdout.write(`${JSON.stringify({ ok: false, total: 1, passed: 0 })}\nFAIL the fixture cannot shorten CLAIM_RETRY_MS\n`);
  process.exitCode = 1;
  fs.rmSync(work, { recursive: true, force: true });
  process.exit(1);
}

process.env.LOCALAPPDATA = localAppData;
globalThis.fetch = async (url, init) => {
  const target = String(url || "");
  if (target.includes(USAGE_HINT)) {
    // The M-4 write path. The body is kept verbatim: the assertions are about what the
    // carrier actually serialised, not about what a fixture hoped it would send.
    let records = null;
    try {
      records = JSON.parse(String(init?.body || "{}")).records;
    } catch {
      records = "unparseable-body";
    }
    counted.usagePosts.push({ records, timeout: Boolean(init?.signal) });
    if (usageOutcome === "down") throw new Error("connection refused");
    if (usageOutcome === "refused") {
      return { ok: true, status: 200, json: async () => ({ ok: false, error: "upstream-sync-active", inserted: 0 }) };
    }
    if (usageOutcome === "flaky") return { ok: false, status: 500, json: async () => ({}) };
    const inserted = Array.isArray(records) ? records.length : 0;
    return { ok: true, status: 200, json: async () => ({ ok: true, received: inserted, accepted: inserted, inserted, mode: "live" }) };
  }
  counted.fetches += 1;
  return { ok: true, status: 200, json: async () => ({ version: "19", mode: "live", rates: {} }) };
};

/* The harness seam the carrier observes (reference/api.md: `cmd.on` returns a Disposable and
 * a throwing handler becomes a mod_error, never a crash). The fixture keeps the handlers so
 * a phase can fire a real request bracket instead of trusting the carrier's own wording. */
const newCmd = () => {
  const handlers = new Map();
  return {
    name: "ccq-gauge",
    cwd: modDir,
    ui: { setStatus: (text) => counted.status.push({ pid: process.pid, text }) },
    getModel: () => "deepseek/deepseek-v4.1-flash",
    on: (event, handler) => {
      if (!handlers.has(event)) handlers.set(event, []);
      handlers.get(event).push(handler);
      return { dispose: () => handlers.set(event, []) };
    },
    fire: (event, payload) => {
      for (const handler of handlers.get(event) || []) handler(payload);
    },
    observed: () => [...handlers.keys()],
  };
};

/* One call = one mod host, which is what the desktop app creates per chat. Keeping the
 * pid and globalThis means "same process"; a new pid plus a dropped registry means "a
 * second host process", which is the case the in-process election cannot see and the
 * claim on mod.lock exists for. */
const openSession = async (pid, entry) => {
  const before = {
    intervals: counted.intervals,
    evaluates: counted.evaluates.length,
    status: counted.status.length,
    fetches: counted.fetches,
    navHooks: counted.navHooks,
  };
  if (pid !== undefined) {
    Object.defineProperty(process, "pid", { value: pid, configurable: true, writable: true });
    delete globalThis.__ccqGauge;
    delete globalThis.__ccqGaugeWatched;
  }
  const mod = await import(pathToFileURL(path.join(modDir, entry)).href);
  const startedBefore = [...liveTimers];
  const cmd = newCmd();
  await mod.default(cmd);
  const delta = () => ({
    intervals: counted.intervals - before.intervals,
    evaluates: counted.evaluates.length - before.evaluates,
    status: counted.status.length - before.status,
    fetches: counted.fetches - before.fetches,
    navHooks: counted.navHooks - before.navHooks,
  });
  // Which timers this particular "process" owns, so a later step can kill just that one.
  delta.handles = [...liveTimers].filter((handle) => !startedBefore.includes(handle));
  // The host's own seam, kept so a phase can fire the events the carrier observes.
  delta.cmd = cmd;
  return delta;
};

/* Stopping every timer would also stop a standing-down process's claim retry, which is
 * the very thing the crash test waits for. */
const stopOnly = (session) => {
  for (const handle of session.handles || []) {
    if (liveTimers.delete(handle)) {
      realClearInterval(handle);
      counted.cleared += 1;
    }
  }
};

const readLock = () => {
  try {
    return JSON.parse(fs.readFileSync(lockPath, "utf8"));
  } catch {
    return null;
  }
};
const writeLock = (record) => fs.writeFileSync(lockPath, JSON.stringify(record));
const tokenOf = (pid) => `${pid}#1`;
/* The incumbent stops ticking so the next measurement is the standby's own, while its
 * claim stays fresh - the state another host is really in between two of its own ticks. */
const incumbentPauses = async () => {
  stopAll();
  await settle(80);
  writeLock({ ...readLock(), at: Date.now() });
};
const firedQuit = (pid) => {
  for (const entry of (globalThis.__ccqQuit || []).filter((item) => item.pid === pid)) entry.handler();
};
const logLines = () => {
  try {
    return fs.readFileSync(logPath, "utf8").split(/\r?\n/).filter(Boolean);
  } catch {
    return [];
  }
};
const tempFiles = () => fs.readdirSync(path.dirname(lockPath)).filter((name) => name.startsWith("mod.lock."));

const checks = [];
const check = (name, pass, detail = "") => checks.push({ name, pass: Boolean(pass), detail: String(detail).slice(0, 200) });
const settle = (ms) => new Promise((resolve) => realSetTimeout(resolve, ms));

const leaderPid = 11111;

// ---- Phase A: five chats inside one host process -----------------------------------
const leader = await openSession(leaderPid, "index.mts");
const followers = [];
for (let index = 0; index < 4; index += 1) followers.push(await openSession(undefined, "index.mts"));

check("five sessions in one process start exactly one interval", leader().intervals === 1, `intervals=${leader().intervals}`);
check(
  "four further sessions start zero intervals",
  followers.reduce((sum, delta) => sum + delta().intervals, 0) === 0,
  followers.map((delta) => delta().intervals).join(","),
);
check(
  "every session writes the status row itself",
  counted.status.length >= 5,
  `writes=${counted.status.length}`,
);

await settle(600);
const tickStart = { fetches: counted.fetches, evaluates: counted.evaluates.length };
await settle(5600);
const tickFetches = counted.fetches - tickStart.fetches;
const tickWrites = counted.evaluates.length - tickStart.evaluates;
check("ticking adds no intervals", counted.intervals === 1, `intervals=${counted.intervals}`);
check(
  "one tick costs one fetch and one page write, not five",
  tickFetches >= 2 && tickWrites === tickFetches,
  `fetches=${tickFetches} writes=${tickWrites}`,
);
check("the navigation hook is attached once per window", counted.navHooks === 1, `hooks=${counted.navHooks}`);

stopAll();
await settle(100);
fs.rmSync(lockPath, { recursive: true, force: true });

// ---- Phase B: the claim across host processes ---------------------------------------
const firstPid = 33333;
const secondPid = 44444;
const carrier = await openSession(firstPid, "index.fast.mts");
const claimed = readLock();
check(
  "a free claim is taken and carried",
  carrier().intervals === 1 && claimed?.token === tokenOf(firstPid) && claimed?.carrier === true,
  JSON.stringify(claimed),
);
check(
  "the carrier bound the quit hook",
  (globalThis.__ccqQuit || []).some((item) => item.pid === firstPid && item.event === "will-quit"),
  JSON.stringify((globalThis.__ccqQuit || []).map((item) => `${item.pid}:${item.event}`)),
);

await incumbentPauses();
const standby = await openSession(secondPid, "index.fast.mts");
const standbyDelta = standby();
check(
  "a second host process stands down: one retry timer, nothing else",
  standbyDelta.intervals === 1 && standbyDelta.evaluates === 0 && standbyDelta.fetches === 0,
  JSON.stringify(standbyDelta),
);
check(
  "the stand-down leaves the incumbent's stamp untouched",
  readLock()?.token === tokenOf(firstPid),
  JSON.stringify(readLock()),
);
const standbyRow = counted.status.filter((write) => write.pid === secondPid).pop();
check(
  "the stand-down says so on screen",
  Boolean(standbyRow && standbyRow.text.includes("承载")),
  standbyRow?.text || "no status write",
);
check(
  "the stand-down is logged with the incumbent's pid",
  logLines().some((line) => line.includes("STAND-DOWN") && line.includes(String(firstPid))),
  logLines().filter((line) => line.includes("STAND-DOWN")).length,
);

// The standby from the step above would keep retrying against everything below, so it
// is taken out before the quit/restart sequence starts.
stopOnly(standby);

// A clean quit must hand the claim back, or every quick restart of the host would be
// held off by a stamp nobody is updating any more.
firedQuit(firstPid);
check(
  "will-quit hands the claim back",
  readLock() === null && logLines().some((line) => line.includes("RELEASE")),
  JSON.stringify(readLock()),
);

const restartPid = 44445;
const restarted = await openSession(restartPid, "index.fast.mts");
check(
  "a restart right after a clean quit is not blocked",
  restarted().intervals === 1 && readLock()?.token === tokenOf(restartPid),
  JSON.stringify({ delta: restarted(), lock: readLock()?.token }),
);

// Now the crash case: the incumbent goes away without handing back.
const watcherPid = 66666;
const watcher = await openSession(watcherPid, "index.fast.mts");
stopOnly(restarted);
await settle(100);
writeLock({ ...readLock(), at: Date.now() - 60_000 });
await settle(1400);
check(
  "a carrier that died without handing back is replaced",
  logLines().some((line) => line.includes("PROMOTE")) && readLock()?.token === tokenOf(watcherPid),
  JSON.stringify({ delta: watcher(), lock: readLock()?.token }),
);

// A record left by a mod that is not carrying must never make anyone stand down.
stopAll();
await settle(100);
writeLock({ pid: 99999, token: tokenOf(99999), at: Date.now(), carrier: false, push: false, injected: false });
const deadRecordPid = 77777;
const aroundDead = await openSession(deadRecordPid, "index.fast.mts");
check(
  "a fresh but carrier-less record is not a claim",
  aroundDead().intervals === 1 && readLock()?.token === tokenOf(deadRecordPid),
  JSON.stringify({ delta: aroundDead(), lock: readLock()?.token }),
);

// Stale, future and unreadable stamps are all "nobody is carrying".
for (const [name, stamp, pid] of [
  ["a stale stamp", Date.now() - 60_000, 51111],
  ["a future stamp", Date.now() + 60_000, 52222],
]) {
  stopAll();
  await settle(100);
  writeLock({ pid: 88888, token: "ghost", at: stamp, carrier: true, push: true });
  const taken = await openSession(pid, "index.mts");
  check(
    `${name} is taken over`,
    taken().intervals === 1 && readLock()?.token === tokenOf(pid),
    JSON.stringify({ delta: taken(), lock: readLock()?.token }),
  );
}
stopAll();
await settle(100);
fs.rmSync(lockPath, { force: true });
writeLock("{ this is not json");
const garbagePid = 53333;
const fromGarbage = await openSession(garbagePid, "index.mts");
check(
  "a lock file we cannot parse is treated as nobody carrying",
  fromGarbage().intervals === 1 && readLock()?.token === tokenOf(garbagePid),
  JSON.stringify({ delta: fromGarbage(), lock: readLock()?.token }),
);

// A carrier that cannot even read its own payload must fail loudly in the log and hand
// the claim back, instead of throwing out of the retry timer inside the user's host.
stopAll();
await settle(100);
fs.rmSync(lockPath, { force: true });
const payloadFile = path.join(modDir, "payload.js");
fs.renameSync(payloadFile, `${payloadFile}.held`);
const broken = await openSession(23232, "index.fast.mts");
const brokenLock = readLock();
check(
  "a carrier that throws is caught, logged and hands the claim back",
  broken().evaluates === 0 &&
    logLines().some((line) => line.includes("CARRIER_FAILED") && line.includes("23232")) &&
    brokenLock?.carrier === false,
  JSON.stringify({ added: broken(), lock: { carrier: brokenLock?.carrier } }),
);
fs.renameSync(`${payloadFile}.held`, payloadFile);

// A window that throws when we ask it to be watched must not become a rejection escaping
// into the user's host: the carrier logs it and hands the claim back, like any other
// page it cannot serve.
stopAll();
await settle(100);
fs.rmSync(lockPath, { force: true });
hostile = true;
const hostilePid = 31313;
await openSession(hostilePid, "index.tiny.mts");
await settle(700);
hostile = false;
const hostileLock = readLock();
check(
  "a window that throws is logged, not leaked as a rejection",
  logLines().some((line) => line.includes("TICK_FAILED") && line.includes("webContents is gone")) &&
    counted.rejections.length === 0,
  JSON.stringify({ rejections: counted.rejections.slice(0, 2), tickFailed: logLines().filter((l) => l.includes("TICK_FAILED")).length }),
);
check(
  "after five failing ticks the carrier gives the board back",
  logLines().some((line) => line.includes("STOP tick failing")) && hostileLock?.carrier === false,
  JSON.stringify({ stop: logLines().filter((l) => l.includes("STOP")).slice(-1)[0], carrier: hostileLock?.carrier }),
);

// A claim that cannot be stamped is not a claim, and it must not pile up temp files
// behind a rename that can never land.
stopAll();
await settle(100);
fs.rmSync(lockPath, { recursive: true, force: true });
fs.mkdirSync(lockPath);
const blockedPid = 54444;
const blocked = await openSession(blockedPid, "index.mts");
const blockedDelta = blocked();
check(
  "an unstorable claim starts only the retry timer, with no page writes",
  blockedDelta.intervals === 1 && blockedDelta.evaluates === 0 && blockedDelta.fetches === 0,
  JSON.stringify(blockedDelta),
);
check(
  "an unstorable claim says on screen that it is standing down",
  Boolean(counted.status[counted.status.length - 1]?.text.includes("承载")),
  counted.status[counted.status.length - 1]?.text || "no status write",
);
check(
  "an unstorable claim is logged",
  logLines().some((line) => line.includes("STAND-DOWN") && line.includes("读不回")),
  logLines().filter((line) => line.includes("LOCK-FAILED")).length,
);
check("an unstorable claim leaves at most one temp file", tempFiles().length <= 1, `temps=${tempFiles().length}`);
fs.rmSync(lockPath, { recursive: true, force: true });

// The stall gauge: our timer is the only thing in the host we can use to measure the
// main thread being held elsewhere - a late tick is the stall. Blocking this loop for
// ~900 ms with the tiny clock (interval 60 ms, threshold 60*2+500) must produce a line.
stopAll();
await settle(100);
fs.rmSync(lockPath, { force: true });
for (const name of tempFiles()) {
  fs.rmSync(path.join(path.dirname(lockPath), name), { force: true });
}
await openSession(41414, "index.tiny.mts");
await settle(200);
const blockedUntil = Date.now() + 900;
while (Date.now() < blockedUntil) { /* hold the event loop, like a blocking host task */ }
await settle(200);
const rotateMatch = shipped.match(/const PROFILE_ROTATE_MS = ([\d_]+);/);
const captureMatch = shipped.match(/const PROFILE_CAPTURES_MAX = ([\d_]+);/);
const intervalMatch = shipped.match(/const PROFILE_SAMPLING_US = ([\d_]+);/);
const ROTATE_MS = rotateMatch ? Number(rotateMatch[1].replace(/_/g, "")) : 0;
const CAPTURE_BOUND = captureMatch ? Number(captureMatch[1].replace(/_/g, "")) : 0;
const SAMPLING_US = intervalMatch ? Number(intervalMatch[1].replace(/_/g, "")) : 0;
const ROTATE_OK = ROTATE_MS >= 10_000 && ROTATE_MS <= 180_000;
const CAPTURE_BOUND_OK = CAPTURE_BOUND >= 1 && CAPTURE_BOUND <= 5;
/* 10ms is what keeps an always-on sampler affordable inside somebody else's app; below 5ms the
 * cost stops being negligible, above 50ms a short freeze would be sampled too thinly to name. */
const SAMPLING_OK = SAMPLING_US >= 5_000 && SAMPLING_US <= 50_000;
const stallLines = () => logLines().filter((line) => line.includes("LOOP_STALL ms="));
check(
  "a blocked main thread is reported as LOOP_STALL",
  stallLines().length > 0,
  stallLines().slice(-1)[0] || "no stall line",
);
/* The witness has to say who was busy, from counters the carrier can read without spawning
 * anything: its own process CPU, the machine's cores, free memory, and every Electron
 * process's working set from the host's own metrics call. */
check(
  "the stall line carries the witness numbers",
  stallLines().some(
    (line) => line.includes("witness main_cpu_ms=") && line.includes("of_wall_ms=") && line.includes("machine_busy="),
  ),
  stallLines().slice(-1)[0] || "no stall line",
);
check(
  "the witness names the other Electron processes",
  stallLines().some((line) => line.includes("electron_ws=tab:215MB+gpu:90MB")),
  stallLines().slice(-1)[0] || "no stall line",
);
check(
  "a stall with the switch off says so instead of writing a silent ring line",
  !logLines().some((line) => line.includes("STALL_RING")) &&
    logLines().some((line) => line.includes("FLAGS inst=") && line.includes("perf=off")),
  logLines().filter((line) => line.includes("FLAGS")).slice(-1)[0] || "no FLAGS line",
);
/* The one leg that can name a function runs for real here: the fixture blocks this very
 * loop, so a top frame with about the block's length is the green case, and the bound is
 * what keeps the sampler from running forever. */
check(
  "the stall captures a CPU profile with a named top frame",
  logLines().some((line) => line.includes("PROFILE stop=captured") && line.includes("top=[")),
  logLines().filter((line) => line.includes("PROFILE")).slice(-1)[0] || "no profile line",
);
/* A block inside native code lands in an "(anon)" node with no url, so the caller chain is
 * the only part of the line that says who put the thread there. */
check(
  "the profile names the callers behind each hot frame",
  logLines().some((line) => line.includes("PROFILE stop=captured") && line.includes("<=[")),
  logLines().filter((line) => line.includes("PROFILE")).slice(-1)[0] || "no profile line",
);
check(
  "the always-on sampler rotates on a bounded window at a bounded rate",
  ROTATE_OK && CAPTURE_BOUND_OK && SAMPLING_OK,
  `rotate=${ROTATE_MS} captures=${CAPTURE_BOUND} sampling=${SAMPLING_US}`,
);
check(
  "a window that ends without news stays silent",
  !logLines().some((line) => line.includes("PROFILE stop=rotated")) && !logLines().some((line) => line.includes("window_left_ms")),
  logLines().filter((line) => line.includes("PROFILE")).slice(-1)[0] || "no profile line",
);
// The per-tick stamp is the async one: it has to keep the claim fresh over many ticks
// without queueing writes or leaving a temp file behind for each of them.
await settle(600);
const asyncStamp = readLock();
check(
  "the async stamp keeps the claim current and leaves no temp files",
  asyncStamp?.pid === 41414 && Date.now() - Number(asyncStamp?.at || 0) < 1000 && tempFiles().length === 0,
  JSON.stringify({ pid: asyncStamp?.pid, age: Date.now() - Number(asyncStamp?.at || 0), temps: tempFiles().length }),
);

// With the host's diagnostics switch on, the same stall must also read the 20ms ring back
// out of the page - the ring is the only witness at the resolution the carrier's own timer
// (2.5s) cannot reach.
stopAll();
await settle(100);
fs.rmSync(lockPath, { force: true });
process.env.COMMANDCODE_DESKTOP_PERF = "1";
bridgeState.perfEnabled = true;
bridgeState.projectPath = "D:/Documents/GitHub/WinWin";
bridgeState.projectName = "WinWin";
bridgeState.threads = 12;
const ringPid = 42424;
await openSession(ringPid, "index.tiny.mts");
await settle(200);
const ringBlock = Date.now() + 900;
while (Date.now() < ringBlock) { /* hold the loop again, now with the switch on */ }
await settle(300);
const ringLines = () => logLines().filter((line) => line.includes("STALL_RING"));
check(
  "the host's 20ms ring is read back after a stall",
  ringLines().some(
    (line) => line.includes("max_lag_ms=6980") && line.includes("interval_ms=20") && line.includes("samples=3") && line.includes("host_block=["),
  ),
  ringLines().slice(-1)[0] || "no ring line",
);
check(
  "a stall names the project root the host was on",
  logLines().some((line) => line.includes("STALL_ROOT") && line.includes("project=D:/Documents/GitHub/WinWin") && line.includes("threads=12")),
  logLines().filter((line) => line.includes("STALL_ROOT")).slice(-1)[0] || "no root line",
);
check(
  "the ring switch is reported once per process so an absent ring is never silent",
  logLines().some((line) => line.includes("perf=on")),
  logLines().filter((line) => line.includes("FLAGS")).slice(-1)[0] || "no FLAGS line",
);
delete process.env.COMMANDCODE_DESKTOP_PERF;
bridgeState.perfEnabled = false;

/* Two freezes in the same host process must both get a dump: a one-shot sampler would have
 * described the burst and gone blind for the rest of the session. */
check(
  "a burst of freezes keeps getting captured",
  logLines().filter((line) => line.includes("PROFILE stop=captured")).length >= 2,
  `captured=${logLines().filter((line) => line.includes("PROFILE stop=captured")).length}`,
);

/* Rotation is the normal ending of a sampling window, and a normal ending must not cost a log
 * line. This copy rolls the window every 300 ms, so 1.5 s is five real rotations - without it
 * the silence claim would be about a clock the fixture never reaches. */
stopAll();
await settle(100);
fs.rmSync(lockPath, { force: true });
const rotBefore = logLines().length;
await openSession(43434, "index.rot.mts");
await settle(1500);
const rotIdle = logLines().slice(rotBefore);
const blockedAgain = Date.now() + 900;
while (Date.now() < blockedAgain) { /* freeze the loop, after several windows have rolled by */ }
await settle(500);
const rotNew = logLines().slice(rotBefore);
const rotCapture = rotNew.filter((line) => line.includes("PROFILE stop=captured")).slice(-1)[0] || "";
const rotRanMs = Number((rotCapture.match(/ran_ms=(\d+)/) || [0, "0"])[1]);
check(
  "a rotated window writes no PROFILE line",
  !rotIdle.some((line) => line.includes("PROFILE")),
  `lines=${rotIdle.length} :: ${rotIdle.slice(-1)[0] || "silent"}`,
);
check(
  "a freeze that arrives after rotations is still captured",
  Boolean(rotCapture),
  rotNew.filter((line) => line.includes("PROFILE")).slice(-1)[0] || "no profile line",
);
check(
  "the capture reads a rolled window, not one that grew without bound",
  rotRanMs > 0 && rotRanMs <= 1_500,
  `ran_ms=${rotRanMs}`,
);

// ---- M-4: the per-request rows the board's tok/s is built from -----------------------
// There is one mod host per chat, so these observers cannot sit behind the leader gates: a
// leader-only listener would report the first session's calls and go silent for every other
// chat in the process. One leader, one passenger in the same process, one standing-down
// second process - then a real request bracket fired on each.
stopAll();
await settle(100);
fs.rmSync(lockPath, { force: true });
for (const name of tempFiles()) {
  fs.rmSync(path.join(path.dirname(lockPath), name), { force: true });
}
usageOutcome = "ok";
const m4Leader = await openSession(61610, "index.mts");
const m4LeaderIntervals = m4Leader().intervals;
const m4Passenger = await openSession(undefined, "index.mts");
const m4PassengerIntervals = m4Passenger().intervals;
const m4Standby = await openSession(61620, "index.fast.mts");
const m4StandbyIntervals = m4Standby().intervals;
const seen = (session) => session.cmd.observed();
check(
  "every chat observes the request bracket, leader or not",
  ["model_request_start", "model_request_end"].every(
    (name) => seen(m4Leader).includes(name) && seen(m4Passenger).includes(name) && seen(m4Standby).includes(name),
  ),
  [m4Leader, m4Passenger, m4Standby].map((session) => seen(session).join("+")).join(" | "),
);
// Read at open time: the delta is measured against a counter that later sessions in this
// very process keep moving.
check(
  "observing requests costs no extra timer",
  m4LeaderIntervals === 1 && m4PassengerIntervals === 0 && m4StandbyIntervals === 1,
  `leader=${m4LeaderIntervals} passenger=${m4PassengerIntervals} standby=${m4StandbyIntervals}`,
);

const posts = () => counted.usagePosts;
const postsBefore = posts().length;
m4Passenger.cmd.fire("model_request_start", { model: "minimax/MiniMax-M2.7" });
await settle(40);
m4Passenger.cmd.fire("model_request_end", {
  model: "minimax/MiniMax-M2.7",
  usage: { inputTokens: 40000, outputTokens: 620, cacheReadTokens: 1200, cacheWriteTokens: 0, costUsd: 0.04 },
  stopReason: "end_turn",
});
await settle(150);
const first = (posts()[postsBefore]?.records || [])[0] || {};
check(
  "a passenger session's call is reported with the duration it actually took",
  first.tokens_in === 40000 && first.tokens_out === 620 && first.model === "minimax/MiniMax-M2.7" &&
    first.duration_ms >= 30 && first.duration_ms < 5000,
  JSON.stringify(first),
);
check(
  "the carrier sends numbers and never the service's own vocabulary",
  !("status" in first) && !("entry_type" in first) && !("mode" in first) && !("provider" in first),
  Object.keys(first).join(","),
);
check(
  "the report is a timed request, not an unbounded wait",
  posts()[postsBefore]?.timeout === true,
  JSON.stringify({ timeout: posts()[postsBefore]?.timeout }),
);
const shapeLine = logLines().filter((line) => line.includes("USAGE_SHAPE")).slice(-1)[0] || "";
const shapeKeys = (shapeLine.match(/keys=([^ ]+)/) || [, ""])[1];
check(
  "the mount states which usage fields it read, as key names and types only",
  shapeKeys.includes("inputTokens:number") && shapeKeys.includes("outputTokens:number") && !/[0-9]/.test(shapeKeys),
  shapeLine || "no USAGE_SHAPE line",
);

// Per-conversation attribution. A measured duration that names no conversation can only ever
// answer "how fast is the account", which is the difference between a rate for this chat and
// a number nobody can point at.
const boundBefore = posts().length;
m4Passenger.cmd.fire("run_start", { sessionId: "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee" });
m4Passenger.cmd.fire("run_start", { sessionId: "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee" });
await settle(40);
m4Passenger.cmd.fire("model_request_start", { model: "x/y" });
await settle(20);
m4Passenger.cmd.fire("model_request_end", { model: "x/y", usage: { inputTokens: 100, outputTokens: 20 } });
await settle(150);
const bound = (posts()[boundBefore]?.records || [])[0] || {};
check(
  "a call is reported against the conversation that made it",
  bound.session === "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee" && bound.tokens_out === 20,
  JSON.stringify(bound),
);
const boundLines = () => logLines().filter((line) => line.includes("USAGE_BOUND"));
check(
  "the binding is stated once however many runs start",
  boundLines().length === 1,
  boundLines().join(" / ").slice(0, 160) || "no USAGE_BOUND line",
);
check(
  "a row reported before any run started carries no invented conversation",
  first.session === "",
  JSON.stringify({ session: first.session }),
);

const orphanBefore = posts().length;m4Passenger.cmd.fire("model_request_end", { model: "minimax/MiniMax-M2.7", usage: { inputTokens: 10, outputTokens: 5 } });
await settle(150);
const orphan = (posts()[orphanBefore]?.records || [])[0] || {};
check(
  "an end with no start reports no duration rather than borrowing somebody else's",
  posts().length === orphanBefore + 1 && orphan.duration_ms === 0 && orphan.tokens_out === 5,
  JSON.stringify(orphan),
);

const quietBefore = posts().length;
m4Passenger.cmd.fire("model_request_end", { model: "x/y", usage: { inputTokens: 0, outputTokens: 0 } });
await settle(150);
check(
  "a call that moved no tokens is not a row",
  posts().length === quietBefore,
  `extra posts=${posts().length - quietBefore}`,
);

usageOutcome = "down";
m4Passenger.cmd.fire("model_request_start", { model: "x/y" });
await settle(20);
m4Passenger.cmd.fire("model_request_end", { model: "x/y", usage: { inputTokens: 1, outputTokens: 2 } });
await settle(150);
usageOutcome = "ok";
const retryBefore = posts().length;
m4Passenger.cmd.fire("model_request_start", { model: "x/y" });
await settle(20);
m4Passenger.cmd.fire("model_request_end", { model: "x/y", usage: { inputTokens: 3, outputTokens: 4 } });
await settle(150);
const retried = posts()[retryBefore]?.records || [];
check(
  "an undelivered row is kept for the next call instead of vanishing",
  retried.length === 2 && counted.rejections.length === 0,
  JSON.stringify({ rows: retried.length, rejections: counted.rejections.length }),
);
check(
  "a retry carries the same ids rather than a second count of the same call",
  new Set(retried.map((row) => row.id)).size === retried.length,
  retried.map((row) => row.id).join(","),
);

usageOutcome = "refused";
const refuseBefore = posts().length;
m4Passenger.cmd.fire("model_request_end", { model: "x/y", usage: { inputTokens: 5, outputTokens: 6 } });
await settle(150);
m4Passenger.cmd.fire("model_request_end", { model: "x/y", usage: { inputTokens: 7, outputTokens: 8 } });
await settle(150);
const refuseLines = logLines().filter((line) => line.includes("USAGE_REFUSED"));
usageOutcome = "ok";
const afterRefuse = posts().length;
m4Passenger.cmd.fire("model_request_end", { model: "x/y", usage: { inputTokens: 9, outputTokens: 10 } });
await settle(150);
check(
  "a refusal by policy is said once and not retried for the life of the session",
  refuseBefore + 2 === afterRefuse && refuseLines.length === 1 &&
    refuseLines[0].includes("upstream-sync-active") &&
    (posts()[afterRefuse]?.records || []).length === 1,
  JSON.stringify({
    refusedPosts: afterRefuse - refuseBefore,
    lines: refuseLines.length,
    nextRows: (posts()[afterRefuse]?.records || []).length,
  }),
);

// A long outage: 200 calls while the service is unreachable. The queue must stop at its
// cap (newest kept, oldest dropped) and the log must not gain a line per request.
usageOutcome = "down";
const outageBefore = posts().length;
for (let index = 0; index < 200; index += 1) {
  m4Passenger.cmd.fire("model_request_end", { model: "x/y", usage: { inputTokens: 1, outputTokens: 1 } });
}
await settle(250);
const outagePosts = posts().slice(outageBefore);
const failLines = logLines().filter((line) => line.includes("USAGE_POST_FAILED"));
usageOutcome = "ok";
const drainBefore = posts().length;
m4Passenger.cmd.fire("model_request_end", { model: "x/y", usage: { inputTokens: 1, outputTokens: 1 } });
await settle(250);
const drained = (posts()[drainBefore]?.records || []).length;
check(
  "an outage holds the queue to its cap and drains on the next call",
  outagePosts.length === 1 && drained === 120,
  JSON.stringify({ outagePosts: outagePosts.length, drained }),
);
check(
  "two hundred undeliverable calls cost one log line",
  failLines.length <= 4,
  `failLines=${failLines.length}`,
);
// The claim --status reads back: the leader stamps how many rows this process handed to the
// service. A heartbeat is one push interval apart, so wait for one to land.
await settle(2800);
const usageStamp = readLock();
check(
  "the heartbeat carries the row count so entry.py --status can read M-4 back",
  Number(usageStamp?.rows) >= 120 && usageStamp?.token === "61610#1",
  JSON.stringify({ rows: usageStamp?.rows, token: usageStamp?.token }),
);

const sessions = 22; // 5 in phase A, the 14 opened one by one in phase B, and the three M-4 hosts
const stalls = stallLines().length;
/* Telemetry gets its own bound rather than being folded into the per-session budget: the
 * whole point is that hundreds of watched calls may not become hundreds of log lines. */
const telemetryLines = logLines().filter((line) => line.includes("USAGE_"));
check(
  "the telemetry lines are per process, not per request",
  telemetryLines.length <= 8,
  `lines=${telemetryLines.length} :: ${telemetryLines.join(" | ").slice(0, 180)}`,
);
/* One stall costs the line it always cost plus at most two explaining lines: the profile it
 * captured (or the loud note that it could not) and the ring it read back. Naming them here
 * is what keeps "the log is bounded" a claim anybody can check. */
check(
  "the log stays proportional to sessions opened, stalls explained and telemetry written",
  logLines().length <= sessions * 3 + stalls * 3 + telemetryLines.length,
  `lines=${logLines().length} sessions=${sessions} stalls=${stalls} telemetry=${telemetryLines.length}`,
);

stopAll();
await settle(100);
check("every interval started was cleared again", counted.intervals === counted.cleared, `started=${counted.intervals} cleared=${counted.cleared}`);

/* Read the stall legs back before the temp directory goes away: the checks assert substrings,
 * and "did the profiler name a real frame, or only (idle)" is a thing a person has to see. */
const witness = logLines().filter((line) => /LOOP_STALL ms=|STALL_RING|PROFILE/.test(line));
process.stderr.write(`${witness.slice(-20).join("\n")}\n`);

fs.rmSync(work, { recursive: true, force: true });

const failed = checks.filter((entry) => !entry.pass);
process.stdout.write(`${JSON.stringify({ ok: failed.length === 0, total: checks.length, passed: checks.length - failed.length })}\n`);
for (const entry of failed) process.stdout.write(`FAIL ${entry.name} :: ${entry.detail}\n`);
process.exitCode = failed.length ? 1 : 0;
