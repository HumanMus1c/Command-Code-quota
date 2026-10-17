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

const counted = { intervals: 0, cleared: 0, evaluates: [], status: [], fetches: 0, navHooks: 0, quits: [], rejections: [] };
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
globalThis.fetch = async () => {
  counted.fetches += 1;
  return { ok: true, status: 200, json: async () => ({ version: "19", mode: "live", rates: {} }) };
};

const newCmd = () => ({
  name: "ccq-gauge",
  cwd: modDir,
  ui: { setStatus: (text) => counted.status.push({ pid: process.pid, text }) },
});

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
  await mod.default(newCmd());
  const delta = () => ({
    intervals: counted.intervals - before.intervals,
    evaluates: counted.evaluates.length - before.evaluates,
    status: counted.status.length - before.status,
    fetches: counted.fetches - before.fetches,
    navHooks: counted.navHooks - before.navHooks,
  });
  // Which timers this particular "process" owns, so a later step can kill just that one.
  delta.handles = [...liveTimers].filter((handle) => !startedBefore.includes(handle));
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

const sessions = 19; // 5 in phase A, plus the 14 mod hosts opened one by one in phase B
const stalls = stallLines().length;
/* One stall costs the line it always cost plus at most two explaining lines: the profile it
 * captured (or the loud note that it could not) and the ring it read back. Naming them here
 * is what keeps "the log is bounded" a claim anybody can check. */
check(
  "the log stays proportional to sessions opened and stalls explained",
  logLines().length <= sessions * 3 + stalls * 3,
  `lines=${logLines().length} sessions=${sessions} stalls=${stalls}`,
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
