// Command Code Quota 载体 mod（M-2 注入与推送 + M-3 选主与资源纪律）。
// 由宿主自己从 ~/.commandcode/mods/ccq-gauge/ 加载，跑在 Electron 主进程里。
//
// 两条腿共用同一串字节（payload.js 是 app/web/widget.js 的逐字节副本）：
// 这一腿失效时外部 CDP 注入器照常工作，前提是它只在真的推上数据后才在 mod.lock 里
// 声明 push=true —— 否则让 CDP 腿让位就是把读数条降级。
import type { ModApi } from "@commandcode/harness";

declare const process: any;
declare const globalThis: any;

const LABEL = "CCQ";
const PUSH_INTERVAL_MS = 2500; // 与 DevTools 腿同频，切换时屏上节奏不该变
const FETCH_TIMEOUT_MS = 3000;
const SERVICE_PORT = 18927; // entry.py --port 的默认值，--status 探的也是它
const LOG_LIMIT_BYTES = 256 * 1024;
const WIDGET_ID = "command-code-quota-widget";
// Freshness window for another host process's claim on mod.lock. It has to equal
// watchdog.MOD_STALE_MS: the DevTools leg decides whether to stand down with the same
// stamp, and a drift makes one leg yield while the other already thinks the carrier
// died. tests/test_mod_carrier.py pins the two together.
const CARRIER_STALE_MS = 30_000;
// A standing-down process retries the claim on this clock. Without the retry a carrier
// that died without handing the claim back would leave every later process standing
// down for the rest of its life, i.e. the board never coming back.
const CLAIM_RETRY_MS = 10_000;
// Fingerprints for the report "the app freezes for seconds when a chat opens". Only the
// slow cases write a line, so the log stays bounded while the number comes from the
// user's machine rather than from a lab.
const TICK_SLOW_MS = 400;
// A page write is only answered by the renderer's own main thread. Timing it from here gives
// "how long the window could not answer" without injecting gauge code into the widget (which
// would cost a version bump and freeze the board in the window that is already open).
const PAGE_SLOW_MS = 1500;
const STAMP_SLOW_MS = 150;
// The carrier's own timer is the cheapest possible main-thread stall gauge: setInterval
// in the main process fires late when that thread was busy, so a gap of roughly two
// intervals means something else held the host - and the number lands in the same log as
// the chat events, which is what makes "opening a chat freezes it for seconds" measurable
// instead of anecdotal.
const LOOP_STALL_MS = PUSH_INTERVAL_MS * 2 + 500;
// Past a minute the host was suspended, not blocked; the two must not share a name.
const LOOP_IDLE_MS = 60_000;
/* "ms=7219" alone cannot be argued with. Three legs turn a stall into an answer about who
 * held the thread: the witness counters say whether anybody was working at all, the ring
 * is the host's own 20ms probe read after the fact, and the profiler names the function.
 * None of them adds a timer, spawns a process, or writes a page unless a stall happened. */
const PERF_SWITCH = "COMMANDCODE_DESKTOP_PERF";
const RING_TIMEOUT_MS = 3000;
const RING_SAMPLES_MAX = 1500; // 30s of the host's ring at its own 20ms cadence
/* The sampler is always on, because the thing it is hunting is not. On 2026-10-17 13:18 the
 * freeze arrived 12.6 minutes into a session with one view and no gesture in front of it,
 * after two rounds of arming that followed mounts (30 s) and then sightings (5 min) had each
 * missed the first freeze of every process. 10ms sampling costs what the last runs measured
 * for the inspector leg: under half a percent. */
const PROFILE_ROTATE_MS = 60_000;
// 10ms, not 2ms: a six second wait is still 600 samples, and the cost is charged to the host.
const PROFILE_SAMPLING_US = 10_000;
// The freezes come in bursts (three inside 16 seconds on 2026-10-17), so three captures were
// spent before the burst was over and the fourth stall got nothing.
const PROFILE_CAPTURES_MAX = 5;
const PROFILE_FRAMES_MAX = 5;
/* M-4: the per-request streaming time the board's tok/s needs. Nothing else on this
 * machine can say how long one model call took: the host's account counters are cached
 * aggregates (D-12), its bridge returns no durations at all, and the upstream
 * per-request records need a browser cookie this account does not have - which is why
 * `/api/live` answers `rates.basis:"none"` and every per-second figure is a dash.
 * The event stream brackets the call, so the measurement happens here. */
const USAGE_PATH = "/api/usage/local";
// One localhost request carries at most this many rows; the queue only ever grows while
// the service is down.
const USAGE_QUEUE_MAX = 120;
const USAGE_POST_TIMEOUT_MS = 2000;
// A pairing longer than this is a lost stamp, not an hour-long answer, and it would sit in
// the denominator as if it were real.
const USAGE_REQUEST_MAX_MS = 600_000;
// The rollback switch the plan promised: flip this to false and no observer is registered.
const USAGE_REPORTING = true;

const inspectorPost = (session: any, method: string, params?: any): Promise<any> =>
  new Promise((resolve, reject) => {
    session.post(method, params ?? {}, (error: any, reply: any) => (error ? reject(error) : resolve(reply)));
  });

/* Self time is timeDeltas[i] microseconds against samples[i]. "(idle)" and "(program)"
 * are kept on purpose: an idle frame on top of a seven second window is itself the
 * finding - it means the thread waited instead of worked. The ancestor chain matters just
 * as much, because a block inside native code lands in an "(anon)" node with no url at
 * all, and only its callers say which JS put the thread there. */
const frameLabel = (frame: any): string =>
  `${frame?.functionName || "(anon)"}@${String(frame?.url || "?").split(/[\\/]/).pop()}:${frame?.lineNumber}`;

const describeProfile = (profile: any): string => {
  const nodes = new Map((profile?.nodes || []).map((node: any) => [node.id, node]));
  const parents = new Map<number, number>();
  for (const node of profile?.nodes || []) {
    for (const child of node.children || []) parents.set(Number(child), Number(node.id));
  }
  const ancestors = (id: number): string => {
    const chain: string[] = [];
    let current = parents.get(id);
    while (current !== undefined && chain.length < PROFILE_FRAMES_MAX) {
      const frame = nodes.get(current)?.callFrame;
      // A frame with a real url is JS the host actually ran; the nameless synthetic nodes
      // would flood the chain without saying anything.
      if (frame?.url) chain.push(frameLabel(frame));
      current = parents.get(current);
    }
    return chain.join(" < ") || "root";
  };
  const self = new Map<number, number>();
  const samples = profile?.samples || [];
  for (let index = 0; index < samples.length; index += 1) {
    const id = Number(samples[index]);
    self.set(id, (self.get(id) || 0) + (Number(profile?.timeDeltas?.[index]) || 0));
  }
  const rows = [...self.entries()]
    .map(([id, us]) => ({ id, us, frame: nodes.get(id)?.callFrame }))
    .filter((row: any) => row.frame)
    .sort((a: any, b: any) => b.us - a.us)
    .slice(0, PROFILE_FRAMES_MAX)
    .map((row: any) => `${frameLabel(row.frame)} ${Math.round(row.us / 1000)}ms<=[${ancestors(row.id)}]`);
  return `frames=${self.size} top=[${rows.join(" | ") || "none"}]`;
};

/* The host keeps its own 20ms event-loop ring (6000 samples = two minutes) but only starts
 * it under the diagnostics switch, and the only reader is the renderer-facing IPC bridge
 * (`electronAPI.getPerformanceSnapshot()` - the bare `performanceSnapshot` name does not
 * exist, and a wrong method name reads back as a healthy "no-bridge" if we do not report
 * what the page actually has). The same round trip also asks the host which project root it
 * is on: the 2026-10-17 profiles put the wait inside `startProjectWatch`'s native
 * `subscribe`, and neither accumulated subscriptions nor an event backlog reproduced it in a
 * plain node process - so the directory is now the variable, and it has to be named. */
const STALL_CONTEXT_EXPRESSION = `(async () => {
  try {
    const api = window.electronAPI;
    if (!api) return { ccq: "no-bridge", hasApi: false };
    const out = { ccq: "ok", enabled: false, ring: null, project: null, projectName: null, threads: -1, projects: -1 };
    if (typeof api.getAppState === "function") {
      const reply = await api.getAppState();
      const state = reply && reply.state ? reply.state : null;
      if (state) {
        out.project = state.projectPath || null;
        out.projectName = state.projectName || null;
        out.threads = Array.isArray(state.threads) ? state.threads.length : -1;
        out.projects = Array.isArray(state.projects) ? state.projects.length : -1;
      }
    }
    if (typeof api.getPerformanceSnapshot === "function") {
      const snap = await api.getPerformanceSnapshot();
      out.enabled = Boolean(snap && snap.enabled);
      if (snap && snap.enabled && snap.eventLoopLag) {
        out.ring = {
          intervalMs: snap.eventLoopLag.intervalMs || 0,
          samples: (snap.eventLoopLag.samples || []).slice(-${RING_SAMPLES_MAX}),
          procs: (snap.processes || []).length,
          events: (snap.events || []).length,
        };
      }
    }
    return out;
  } catch (error) {
    return { ccq: "error", message: String((error && error.message) || error).slice(0, 80) };
  }
})()`;

export default async function (cmd: ModApi): Promise<void> {
  const openedAt = Date.now();
  const fs = await import("node:fs");
  const path = await import("node:path");
  const os = await import("node:os");
  const { fileURLToPath } = await import("node:url");

  const here = path.dirname(fileURLToPath(import.meta.url));
  const runtime = path.join(
    process.env.LOCALAPPDATA || path.join(os.homedir(), ".local", "share"),
    "CommandCodeQuota",
  );
  const logPath = path.join(runtime, "mod.log");
  const lockPath = path.join(runtime, "mod.lock");

  const writeLog = (line: string): void => {
    try {
      // Bounded on purpose: this runs inside the user's own host process, so an
      // unbounded log is a leak charged to them.
      const size = fs.existsSync(logPath) ? fs.statSync(logPath).size : 0;
      const body = size > LOG_LIMIT_BYTES ? `--- truncated ${new Date().toISOString()} ---\n` : "";
      fs.mkdirSync(runtime, { recursive: true });
      fs.appendFileSync(logPath, `${body}[${new Date().toISOString()}] ${line}\n`);
    } catch {
      // A log we cannot write must never take the host down with it.
    }
  };

  const registry = (globalThis.__ccqGauge ??= {
    instances: 0,
    leaderToken: null,
    state: null,
  });
  /* Sampler bookkeeping is per *process*, not per mod host, and it is deliberately kept in
   * its own global: one V8 session per host process is the whole budget, and every mount
   * re-arms the window because the trigger we are chasing is "a view is being created". */
  const profiler = (globalThis.__ccqGaugeProfiler ??= {
    profiling: null,
    armed: false,
    captures: 0,
    unavailable: false,
  });
  registry.instances += 1;
  const token = `${process.pid}#${registry.instances}`;

  let version = "?";
  try {
    version = String(JSON.parse(fs.readFileSync(path.join(here, "manifest.json"), "utf8")).widget_version || "?");
  } catch {
    writeLog(`MANIFEST-UNREADABLE inst=${token}`);
  }

  /* The switches this host process started with, written once per mount. Nobody outside can read
   * them back - a mod only runs after the process exists - and an A/B where nobody can prove the
   * flag arrived is worth nothing (docs/MODS-INJECTION.md §13.3 cost a whole round to learn that). */
  const switchNames = [
    "DISABLE_FILE_WATCHER",
    "DISABLE_FILE_INDEX",
    "DISABLE_AUTO_UPDATE",
    "DISABLE_REALPATH_CACHE",
    "DISABLE_GIT_FSMONITOR",
  ];
  const flagsOn = switchNames.filter((name) => process.env[`CMD_${name}`] === "1").join(",") || "none";
  /* The diagnostics switch is reported with the same one-line-per-process discipline as the
   * other five, because the host's 20ms event-loop ring only exists when it was set, and a
   * stall log with no ring line must be readable as "the ring was never there" rather than
   * "the ring found nothing". */
  const perfOn = process.env[PERF_SWITCH] === "1" || (process.argv || []).includes("--desktop-perf");
  // Once per process, not once per window: the switches are a property of the process, and the
  // log has a line budget precisely because it lives inside the user's host.
  if (registry.instances === 1) {
    writeLog(`FLAGS inst=${token} pid=${process.pid} on=${flagsOn} perf=${perfOn ? "on" : "off"}`);
  }

  /* Shared, in-process, and read by every instance: the renderer only ever shows the
   * segments of the *active* mod host, and a new host becomes active on every fresh
   * chat. So the leader alone cannot keep that row alive - each instance has to write
   * it, and only the leader owns the timers, the injection and the push. */
  const state = (registry.state ??= { version, push: false, mounted: false, standby: false });
  const statusText = (): string =>
    `${LABEL} v${state.version} · ${
      state.standby ? "另一宿主实例在承载" : state.push ? "服务在推" : state.mounted ? "仅宿主数据" : "未挂载"
    }`;

  const setStatus = (text: string): void => {
    try {
      cmd.ui.setStatus(text);
    } catch (error: any) {
      // Swallowing this silently once made a dead write look like a live row.
      writeLog(`STATUS_FAILED inst=${token} ${String(error?.message ?? error).slice(0, 120)}`);
    }
  };
  setStatus(statusText());

  /* M-4: per-request telemetry, and the only writer this machine has for `duration_ms`.
   *
   * `cmd.on` is the observer seam - `cmd.hooks` mutates the AgentState, telemetry must not -
   * and it registers BEFORE both leader gates below on purpose. There is one mod host per
   * chat: a leader-only listener would report the first session's calls and go silent for
   * every other chat in the process, which is the same shape as the status-row mistake
   * already recorded in docs/MODS-INJECTION.md.
   *
   * The queue is per instance because it holds one session's calls. The totals are per
   * process because that is what one log line and the lock heartbeat report. */
  const usage = (globalThis.__ccqGaugeUsage ??= {
    rows: 0,
    posts: 0,
    failures: 0,
    drops: 0,
    refused: "",
    shape: "",
    bound: false,
  });
  const usageQueue: any[] = [];
  let usagePendingStart = 0;
  let usageSeq = 0;
  let usagePosting = false;
  /* Which conversation these calls belong to. The harness fires `run_start` with the
   * sessionId, and one mod host is one conversation, so this instance's rows all carry the
   * same id - without it a measured duration can only ever be summed across the whole
   * account, and "how fast did this chat run" has no answer anywhere on the machine. */
  let usageSession = "";

  const requeueUsage = (batch: any[]): void => {
    for (const row of batch) usageQueue.push(row);
    usage.failures += 1;
    // A service that is not running is a state of the user's machine, not news every
    // request: the first failure and then every twentieth says it started and stopped.
    if (usage.failures === 1 || usage.failures % 20 === 0) {
      writeLog(`USAGE_POST_FAILED inst=${token} failures=${usage.failures} queued=${usageQueue.length}`);
    }
    if (usageQueue.length > USAGE_QUEUE_MAX) {
      // Keep the newest rows: an hour-old call is not what "how fast is it writing now"
      // means, and an unbounded queue is a leak charged to the host process.
      usage.drops += usageQueue.splice(0, usageQueue.length - USAGE_QUEUE_MAX).length;
    }
  };

  const flushUsage = async (): Promise<void> => {
    if (usagePosting || !usageQueue.length) return;
    usagePosting = true;
    const batch = usageQueue.splice(0, USAGE_QUEUE_MAX);
    try {
      const reply = await fetch(`http://127.0.0.1:${SERVICE_PORT}${USAGE_PATH}`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ records: batch }),
        signal: AbortSignal.timeout(USAGE_POST_TIMEOUT_MS),
      });
      // The body is read for one thing only: the service's reason for declining. A refusal
      // by policy is not a blip, and re-queueing it would retry for the life of the session.
      let reason = "";
      if (reply.ok && typeof reply.json === "function") {
        const body = await reply.json().catch(() => null);
        if (body && body.ok === false) reason = String(body.error || "refused");
      }
      if (reason) {
        if (usage.refused !== reason) {
          usage.refused = reason;
          writeLog(`USAGE_REFUSED inst=${token} reason=${reason} rows=${batch.length}`);
        }
      } else if (!reply.ok) {
        requeueUsage(batch);
      } else {
        usage.posts += 1;
        usage.rows += batch.length;
        if (usage.posts === 1 || usage.posts % 25 === 0) {
          writeLog(`USAGE_POSTED inst=${token} posts=${usage.posts} rows=${usage.rows} drops=${usage.drops}`);
        }
      }
    } catch {
      requeueUsage(batch);
    } finally {
      usagePosting = false;
    }
  };

  const recordUsage = (event: any): void => {
    const used = (event && event.usage) || {};
    const input = Number(used.inputTokens) || 0;
    const output = Number(used.outputTokens) || 0;
    const cost = Number(used.costUsd);
    const at = Date.now();
    // An unpaired end - a nested subagent overwrote our stamp, or the mod host mounted while
    // a call was already in flight - reports no duration rather than somebody else's. Absence
    // leaves `tokens_per_sec` unpublished; a wrong denominator would publish a wrong speed
    // with a confident face.
    const gap =
      usagePendingStart && at >= usagePendingStart && at - usagePendingStart <= USAGE_REQUEST_MAX_MS
        ? at - usagePendingStart
        : 0;
    usagePendingStart = 0;
    if (!usage.shape) {
      // Key names and types only, never values (D-5). This single line is the difference
      // between "the harness fields we read are right" and a silent zero forever.
      usage.shape = Object.keys(used).map((key: string) => `${key}:${typeof used[key]}`).join(",") || "none";
      writeLog(`USAGE_SHAPE inst=${token} keys=${usage.shape}`);
    }
    if (input + output <= 0) return; // a call that moved no tokens measures nothing
    usageSeq += 1;
    usageQueue.push({
      // Stable per mount: the store deduplicates on id, so a retried POST cannot count the
      // same call twice.
      id: `${token}-${usageSeq}`,
      model: String((event && event.model) || (typeof cmd.getModel === "function" ? cmd.getModel() : "") || ""),
      tokens_in: input,
      tokens_out: output,
      cost_total: Number.isFinite(cost) && cost > 0 ? cost : 0,
      duration_ms: gap,
      created_ms: at,
      session: usageSession,
    });
    void flushUsage().catch(() => {});
  };

  if (USAGE_REPORTING && typeof cmd.on === "function") {
    try {
      cmd.on("run_start", (event: any) => {
        // One line the first time this instance learns which conversation it is in, so the
        // log can answer "is per-conversation attribution alive?" without a screenshot.
        const id = String((event && event.sessionId) || "");
        if (id && id !== usageSession) {
          usageSession = id;
          if (!usage.bound) {
            usage.bound = true;
            writeLog(`USAGE_BOUND inst=${token} session=set`);
          }
        }
      });
      cmd.on("model_request_start", () => {
        usagePendingStart = Date.now();
      });
      cmd.on("model_request_end", recordUsage);
    } catch (error: any) {
      writeLog(`USAGE_HOOK_FAILED inst=${token} ${String(error?.message ?? error).slice(0, 120)}`);
    }
  } else if (USAGE_REPORTING) {
    writeLog(`USAGE_UNAVAILABLE inst=${token} reason=cmd.on-missing`);
  }

  /* `carrier` is what separates a claim from a corpse in the same file: a record left by
   * a mod that never got electron, or by one that stopped, must not make another process
   * stand down. */
  let holding = false;

  const stampBody = (patch: Record<string, unknown>): string =>
    // `rows` rides every heartbeat so `entry.py --status` can answer "is M-4 reporting?"
    // without a screenshot: it is the process total, and the leader writes the stamp.
    JSON.stringify(
      { pid: process.pid, token, at: Date.now(), version, carrier: holding, rows: usage.rows, ...patch },
      null,
      2,
    );

  const heartbeat = (patch: Record<string, unknown>): void => {
    const started = Date.now();
    try {
      fs.mkdirSync(runtime, { recursive: true });
      const temp = `${lockPath}.${process.pid}.tmp`;
      fs.writeFileSync(temp, stampBody(patch));
      fs.renameSync(temp, lockPath);
    } catch (error: any) {
      writeLog(`LOCK-FAILED ${String(error?.message ?? error)}`);
    }
    // Sync file writes on the host's main thread are a freeze candidate in their own
    // right, so the slow ones have to be visible in the same log as everything else.
    const ms = Date.now() - started;
    if (ms > STAMP_SLOW_MS) {
      writeLog(`STAMP_SLOW ms=${ms} inst=${token}`);
    }
  };

  /* The per-tick stamp goes through the async path: it measured 1.8 s once on the user's
   * machine (STAMP_SLOW), and that is 1.8 s the host's main thread spent inside our
   * writeFileSync. Only the writes that must be durable before something else acts -
   * the claim, the hand-back, the final word on stop() - stay synchronous.
   *
   * One write in flight, and a newer state replaces the pending one rather than queueing:
   * an unbounded promise chain here is exactly the leak this project's discipline is
   * about, since it runs inside the user's own process. */
  let pending: Record<string, unknown> | null = null;
  let stamping = false;

  const stamp = (patch: Record<string, unknown>): void => {
    pending = patch;
    void drain();
  };

  const drain = async (): Promise<void> => {
    if (stamping) {
      return;
    }
    stamping = true;
    try {
      while (pending) {
        const patch = pending;
        pending = null;
        const started = Date.now();
        const temp = `${lockPath}.${process.pid}.${started}.tmp`;
        try {
          await fs.promises.mkdir(runtime, { recursive: true });
          await fs.promises.writeFile(temp, stampBody(patch));
          await fs.promises.rename(temp, lockPath);
        } catch (error: any) {
          writeLog(`LOCK-FAILED ${String(error?.message ?? error)}`);
          // A temp left behind by a failed rename would outlive every later tick.
          try {
            await fs.promises.rm(temp, { force: true });
          } catch {
            // Nothing further to do: the next stamp writes its own file.
          }
        }
        const ms = Date.now() - started;
        if (ms > STAMP_SLOW_MS) {
          writeLog(`STAMP_SLOW ms=${ms} inst=${token} async=1`);
        }
      }
    } finally {
      stamping = false;
    }
  };

  /* Liveness is judged by the stamp alone. A pid probe would need process.kill(pid, 0),
   * and on Windows that terminates the target instead of merely asking whether it
   * exists - the same trap os.kill(pid, 0) is on the Python side. */
  const heldBy = (): { pid: number; token: string; at: number; carrier: boolean } | null => {
    try {
      const record = JSON.parse(fs.readFileSync(lockPath, "utf8"));
      return {
        pid: Number(record?.pid) || -1,
        token: String(record?.token || ""),
        at: Number(record?.at) || -1,
        carrier: Boolean(record?.carrier),
      };
    } catch {
      return null; // absent or garbage: nothing is carrying, so this process may
    }
  };
  const fresh = (at: number): boolean => {
    // A stamp in the future is not freshness: it is a clock we cannot reason about,
    // and treating it as live is how a guard silently turns into "always true".
    const age = Date.now() - at;
    return age >= 0 && age <= CARRIER_STALE_MS;
  };

  const claimCarrier = (): string => {
    const held = heldBy();
    // Identity is the token, not the pid: the pid only says which machine process wrote
    // the record, and a claim written by *this* process in an earlier life must not be
    // mistaken for somebody else's, nor a foreign one be waved through because the pid
    // field happens to line up.
    if (held?.carrier && held.token !== token && fresh(held.at)) {
      return `pid ${held.pid} 的认领仍新鲜（${Math.round((Date.now() - held.at) / 1000)}s 前）`;
    }
    holding = true;
    heartbeat({ push: false, injected: false });
    const back = heldBy();
    if (!back || back.token !== token) {
      // Two processes that start in the same instant can both pass the gate above; the
      // one whose stamp did not survive the rename has to notice before it puts a
      // second painter on the board.
      holding = false;
      return back ? `认领被 pid ${back.pid} 抢先` : "认领后读不回自己的锁";
    }
    return "";
  };

  const releaseClaim = (): void => {
    if (!holding) {
      return;
    }
    holding = false;
    try {
      if (heldBy()?.token === token) {
        fs.rmSync(lockPath, { force: true }); // 只删自己那一把，别人的认领原样留着
      }
      writeLog(`RELEASE inst=${token} 退出前交还认领`);
    } catch (error: any) {
      writeLog(`RELEASE_FAILED ${String(error?.message ?? error).slice(0, 120)}`);
    }
  };

  if (registry.leaderToken) {
    // The incumbent keeps serving for the life of the process, so a newer build only
    // takes over after the host restarts - the same rule the DevTools leg already
    // lives by. Logging both versions is what makes "why is the old text still up"
    // answerable from the log alone.
    writeLog(`SLAVE inst=${token} leader=${registry.leaderToken} mine=${version} leader_version=${registry.leaderVersion || "?"} factory_ms=${Date.now() - openedAt}`);
    return; // 只有 leader 持有定时器与注入权，其余实例零资源占用
  }
  registry.leaderToken = token;
  registry.leaderVersion = version;

  const loadElectron = async (): Promise<any> => {
    // require() first: it is the route that has been measured to work inside the packaged
    // host, while `await import("electron")` resolves against the loader's base URL,
    // walks up from whatever directory that happens to be, and only then fails - on the
    // user's machine it was climbing into an unrelated repo (`…\Make-GitHub-Great-Again\
    // electron`) before falling through to the working path.
    const { createRequire } = await import("node:module");
    try {
      return createRequire(import.meta.url)("electron");
    } catch (error: any) {
      writeLog(`REQUIRE_ELECTRON_FAILED ${String(error?.message ?? error).slice(0, 140)}`);
    }
    try {
      return await import("electron");
    } catch (directError: any) {
      writeLog(`IMPORT_ELECTRON_FAILED ${String(directError?.message ?? directError).slice(0, 140)}`);
    }
    return null;
  };

  const guarded = (source: string): string => {
    // The payload guards itself (same version + live node = no-op, otherwise it
    // disposes the previous owner), so this wrapper only keeps a throwing build from
    // taking the evaluation down with it.
    return `(()=>{try{${source}}catch(error){console.error("[ccq] payload",error)}})()`;
  };

  const updateExpression = (payload: unknown): string =>
    `window.__ccqUpdate && window.__ccqUpdate(${JSON.stringify(payload).replace(/</g, "\\u003c")})`;

  /* The only leg that can name a function. V8's sampling profiler is started from inside the
   * host's own main process, so it needs no debugging port and works on the double-click
   * path - the only path that has ever frozen. It stays open from the first tick and rotates
   * every minute, and it retires only after the capture bound is spent. */
  const loadInspector = async (): Promise<any> => {
    const { createRequire } = await import("node:module");
    try {
      return createRequire(import.meta.url)("node:inspector");
    } catch (error: any) {
      writeLog(`INSPECTOR_REQUIRE_FAILED ${String(error?.message ?? error).slice(0, 120)}`);
    }
    try {
      return await import("node:inspector");
    } catch (directError: any) {
      writeLog(`INSPECTOR_IMPORT_FAILED ${String(directError?.message ?? directError).slice(0, 120)}`);
    }
    return null;
  };

  const armProfiler = async (): Promise<void> => {
    if (profiler.profiling || profiler.armed || profiler.captures >= PROFILE_CAPTURES_MAX || profiler.unavailable) {
      return;
    }
    // Off whenever nobody has opened a view for a whole window: the sampler's cost is
    // charged to the user's process, and the freeze lives next to view creation.
    profiler.armed = true;
    try {
      await openProfiler();
    } finally {
      profiler.armed = false;
    }
  };

  const openProfiler = async (): Promise<void> => {
    const inspector = await loadInspector();
    if (!inspector?.Session) {
      profiler.unavailable = true;
      writeLog(`PROFILE_UNAVAILABLE inst=${token} no inspector.Session`);
      return;
    }
    let session: any = null;
    try {
      session = new inspector.Session();
      session.connect();
      await inspectorPost(session, "Profiler.enable");
      await inspectorPost(session, "Profiler.setSamplingInterval", { interval: PROFILE_SAMPLING_US });
      await inspectorPost(session, "Profiler.start");
    } catch (error: any) {
      if (session) {
        try {
          session.disconnect();
        } catch {
          /* it never connected */
        }
      }
      profiler.unavailable = true;
      writeLog(`PROFILE_FAILED arm inst=${token} ${String(error?.message ?? error).slice(0, 120)}`);
      return;
    }
    profiler.profiling = { session, startedAt: Date.now() };
  };

  const stopProfiler = async (reason: string): Promise<void> => {
    const active = profiler.profiling;
    profiler.profiling = null;
    if (!active?.session) {
      // Loud absence: a stall log with no dump must read as "the sampler was not armed",
      // never as "the sampler saw nothing".
      if (reason === "captured") {
        writeLog(
          `PROFILE none inst=${token} captures=${profiler.captures}` +
            ` unavailable=${profiler.unavailable ? 1 : 0}` +
            ` armed=${profiler.armed ? 1 : 0}`,
        );
      }
      return;
    }
    try {
      const reply = await inspectorPost(active.session, "Profiler.stop");
      if (reason === "captured") {
        writeLog(
          `PROFILE stop=captured inst=${token} ran_ms=${Date.now() - active.startedAt} ${describeProfile(reply?.profile)}`,
        );
        profiler.captures += 1;
      }
      // An expiry that found nothing is the normal ending, and this log has a line budget:
      // the stall-time "PROFILE none" line is what reports a window that ran out.
    } catch (error: any) {
      writeLog(`PROFILE_FAILED stop=${reason} inst=${token} ${String(error?.message ?? error).slice(0, 120)}`);
    } finally {
      // Opened here, closed here: a session left connected is a handle in their process.
      try {
        active.session.disconnect();
      } catch {
        /* already detached */
      }
    }
  };

  let timer: any = undefined;
  let mounted = false;
  let pushFailures = 0;
  let pageFailures = 0;
  let tickFailures = 0;
  let lastTickAt = 0;
  let lastStatus = "";

  const stop = (reason: string): void => {
    if (timer !== undefined) {
      clearInterval(timer);
      timer = undefined;
    }
    // Giving up the board must also give up the sampler: an armed profiler with no tick
    // left to stop it would sit in the user's process until the app closes.
    void stopProfiler("stopped");
    writeLog(`STOP ${reason} inst=${token}`);
    // The record stays so --status can still answer "was a mod ever here", but with
    // carrier=false neither the DevTools leg nor another process should stand down.
    holding = false;
    heartbeat({ push: false, injected: false, stopped: reason });
  };

  const startCarrier = async (): Promise<void> => {
    state.standby = false;
    const electron = await loadElectron();
    if (!electron?.BrowserWindow) {
      writeLog(`NO_ELECTRON inst=${token} -> CDP 腿保持可用（不声明 push、不占认领）`);
      setStatus(`${LABEL} v${version} · 取不到 electron，走调试端口注入`);
      holding = false;
      heartbeat({ push: false, injected: false, reason: "no-electron" });
      return;
    }

    // A clean quit hands the claim back, so the next start is not held off by a stamp
    // nobody is updating any more; a crash is covered by the retry plus the staleness
    // window.
    try {
      electron.app?.once?.("will-quit", releaseClaim);
    } catch (error: any) {
      writeLog(`QUIT_HOOK_FAILED ${String(error?.message ?? error).slice(0, 120)}`);
    }

    const pickWindow = (): any =>
      (electron.BrowserWindow.getAllWindows() || []).find(
        (win: any) => !win?.isDestroyed?.() && String(win?.webContents?.getType?.()) === "window",
      );

    const payloadPath = path.join(here, "payload.js");

    /* Cumulative counters, read once per tick and diffed only when a stall needs explaining.
     * Nothing here spawns a process, hits the network or touches a page. The diff is what
     * separates the three stories: this process burning CPU, the machine saturated, or
     * nobody busy at all - which is a synchronous wait inside the host, not contention. */
    let witness: any = null;

    const sampleWitness = (): any => {
      const cpu = process.cpuUsage();
      let busyMs = 0;
      let idleMs = 0;
      try {
        for (const core of os.cpus()) {
          busyMs += core.times.user + core.times.nice + core.times.sys + core.times.irq;
          idleMs += core.times.idle;
        }
      } catch {
        /* a machine whose cores cannot be counted still gets its process numbers */
      }
      return {
        at: Date.now(),
        cpuMs: Math.round((cpu.user + cpu.system) / 1000),
        busyMs,
        idleMs,
        freeMb: Math.round(os.freemem() / 1048576),
        rssMb: Math.round(process.memoryUsage().rss / 1048576),
      };
    };

    const electronMemory = (): string => {
      try {
        // Every Electron process of this app, so "the renderer was the busy one" becomes a
        // reading instead of a guess.
        const rows = (electron.app?.getAppMetrics?.() || [])
          .slice(0, 6)
          .map((metric: any) => `${String(metric?.type || "?").toLowerCase()}:${Math.round((metric?.memory?.workingSetSize || 0) / 1024)}MB`);
        return rows.join("+") || "none";
      } catch (error: any) {
        return `unreadable:${String(error?.message ?? error).slice(0, 30)}`;
      }
    };

    const describeWitness = (before: any, now: any): string => {
      if (!before) {
        return " witness=first-tick";
      }
      const wallMs = Math.max(1, now.at - before.at);
      const coreMs = Math.max(0, now.busyMs + now.idleMs - before.busyMs - before.idleMs);
      const share = coreMs ? Math.round(((now.busyMs - before.busyMs) / coreMs) * 100) : -1;
      return (
        ` witness main_cpu_ms=${Math.max(0, now.cpuMs - before.cpuMs)} of_wall_ms=${wallMs}` +
        ` machine_busy=${share < 0 ? "?" : share}% free_mb=${before.freeMb}->${now.freeMb}` +
        ` rss_mb=${before.rssMb}->${now.rssMb} electron_ws=${electronMemory()} views=${registry.instances}`
      );
    };

    const reportStall = async (win: any, fromMs: number, toMs: number): Promise<void> => {
      let lapse: any = null;
      try {
        const settled = win.webContents.executeJavaScript(STALL_CONTEXT_EXPRESSION, true).catch(() => null);
        lapse = new Promise((resolve) => {
          const handle = setTimeout(() => resolve(null), RING_TIMEOUT_MS);
          handle.unref?.(); // a witness must never be what keeps the loop awake
        });
        const reply: any = await Promise.race([settled, lapse]);
        if (!reply || reply.ccq !== "ok") {
          writeLog(`STALL_CONTEXT unusable inst=${token} ${JSON.stringify(reply ?? "timeout").slice(0, 200)}`);
          return;
        }
        // Which root the host was on while the thread was held. The wait sits inside
        // startProjectWatch's native subscribe, and the directory is the one variable that
        // has never been measured - 65 ms outside the host, 5.8 s inside it.
        writeLog(
          `STALL_ROOT inst=${token} project=${String(reply.project ?? "none")} name=${String(reply.projectName ?? "?")}` +
            ` threads=${reply.threads} projects=${reply.projects}`,
        );
        if (!reply.ring) {
          return; // FLAGS already says perf=off: without the switch the ring does not exist
        }
        const samples = Array.isArray(reply.ring.samples) ? reply.ring.samples : [];
        const inside = samples.filter(
          (item: any) => Number(item?.atEpochMs) >= fromMs && Number(item?.atEpochMs) <= toMs + RING_TIMEOUT_MS,
        );
        const lags = inside.map((item: any) => Number(item?.lagMs) || 0).sort((a: number, b: number) => b - a);
        // The probe records the *late* sample when it finally fires, so its atEpochMs is the
        // moment the thread came back - which is the one timestamp worth aligning other
        // evidence against.
        const worst = inside.reduce(
          (best: any, item: any) => ((Number(item?.lagMs) || 0) >= (Number(best?.lagMs) || 0) ? item : best),
          inside[0] || {},
        );
        const blockedMs = Number(worst?.lagMs) || 0;
        writeLog(
          `STALL_RING inst=${token} window_ms=${toMs - fromMs} interval_ms=${reply.ring.intervalMs}` +
            ` samples=${inside.length} max_lag_ms=${lags[0] ?? 0}` +
            ` over_200ms=${lags.filter((value: number) => value > 200).length}` +
            ` host_block=[${Math.round(Number(worst?.atEpochMs) - blockedMs)}->${Math.round(Number(worst?.atEpochMs))}]` +
            ` procs=${reply.ring.procs} events=${reply.ring.events}`,
        );
      } catch (error: any) {
        writeLog(`STALL_CONTEXT failed inst=${token} ${String(error?.message ?? error).slice(0, 100)}`);
      }
    };

    const inject = async (win: any): Promise<boolean> => {
      const source = fs.readFileSync(payloadPath, "utf8");
      await win.webContents.executeJavaScript(guarded(source), true);
      const check = await win.webContents.executeJavaScript(
        `Boolean(document.getElementById(${JSON.stringify(WIDGET_ID)}))`,
        true,
      );
      return Boolean(check);
    };

    const tick = async (): Promise<void> => {
      const started = Date.now();
      const sample = sampleWitness();
      let stalled: { from: number; to: number } | null = null;
      if (lastTickAt) {
        // Late arrival of our own timer = the host's main thread was busy elsewhere.
        const gap = started - lastTickAt;
        if (gap > LOOP_STALL_MS) {
          // A laptop that slept for hours also arrives "late", and writing it up as a
          // 29565002 ms stall would poison every count of real freezes taken from this
          // log. Suspended is not blocked, so it gets a name that says so.
          const kind = gap > LOOP_IDLE_MS ? "LOOP_IDLE" : "LOOP_STALL";
          // A suspend also spans hours of counters, so its witness diff would be a lie:
          // only a real block gets to be explained.
          const tail = kind === "LOOP_STALL" ? describeWitness(witness, sample) : " sleep=suspended";
          writeLog(`${kind} ms=${gap} expected=${PUSH_INTERVAL_MS} inst=${token}${tail}`);
          if (kind === "LOOP_STALL") {
            stalled = { from: started - gap, to: started };
            // The block is already over by the time the late timer runs, so whatever the
            // sampler holds is the answer: stop and dump straight away.
            void stopProfiler("captured");
          }
        }
      }
      witness = sample;
      lastTickAt = started;
      let win: any;
      try {
        // Both of these talk to Electron outside any other guard, and a rejection that
        // escapes here becomes a modal crash dialog in the user's session
        // (out/main/index.js:32487 -> showCrashDialog), which is exactly the
        // "a small window flashes and the app stops responding" report.
        win = pickWindow();
        if (!win) {
          stop("window destroyed");
          return;
        }
        attachNavigationHook(win);
      } catch (error: any) {
        tickFailures += 1;
        writeLog(`TICK_FAILED ${String(error?.message ?? error).slice(0, 160)} fails=${tickFailures}`);
        if (tickFailures > 4) {
          stop(`tick failing ${tickFailures}x`);
        }
        return;
      }
      tickFailures = 0;

      if (stalled) {
        // Fire-and-forget: a witness never gets to delay the push it is watching.
        void reportStall(win, stalled.from, stalled.to);
      }

      try {
        if (!mounted) {
          mounted = await inject(win);
          writeLog(`INJECT ${mounted ? "ok" : "no-node"} inst=${token} v=${version}`);
        }
        pageFailures = 0;
      } catch (error: any) {
        // A page we cannot evaluate into is the one failure mode worth giving up on.
        pageFailures += 1;
        writeLog(`PAGE_ERROR ${String(error?.message ?? error).slice(0, 160)} fails=${pageFailures}`);
        if (pageFailures > 4) {
          stop(`page failing ${pageFailures}x`);
          return;
        }
      }

      let body: unknown = null;
      try {
        const reply = await fetch(`http://127.0.0.1:${SERVICE_PORT}/api/payload`, {
          signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
          cache: "no-store",
        });
        if (reply.ok) {
          body = await reply.json();
        } else {
          pushFailures += 1;
          writeLog(`PUSH_HTTP_${reply.status} inst=${token} fails=${pushFailures}`);
        }
      } catch (error: any) {
        // No service running is the normal state, not a fault: the board keeps showing
        // what the host itself serves. So this never stops the carrier.
        pushFailures += 1;
        if (pushFailures === 1 || pushFailures % 120 === 0) {
          writeLog(`PUSH_UNREACHABLE ${String(error?.message ?? error).slice(0, 120)} fails=${pushFailures}`);
        }
      }

      let push = false;
      if (body) {
        const wroteAt = Date.now();
        try {
          await win.webContents.executeJavaScript(updateExpression(body), true);
          push = true;
          pushFailures = 0;
          const pageMs = Date.now() - wroteAt;
          if (pageMs > PAGE_SLOW_MS) {
            writeLog(`PAGE_SLOW ms=${pageMs} inst=${token} win=${win?.id ?? "?"}`);
          }
        } catch (error: any) {
          pageFailures += 1;
          writeLog(`UPDATE_ERROR ${String(error?.message ?? error).slice(0, 160)} fails=${pageFailures}`);
        }
      }

      stamp({ push, injected: mounted });
      state.push = push;
      state.mounted = mounted;
      // Only re-write when this host's text actually changed: every write pushes an IPC
      // frame that repaints the host's status row.
      const text = statusText();
      if (text !== lastStatus) {
        lastStatus = text;
        setStatus(text);
      }
      /* The sampler follows the mounts, not the clock: armed while views are being opened,
       * stopped once the window the newest mount opened has expired. Its cost belongs to the
       * user's process, so it must never be the thing still running an hour later. */
      if (profiler.profiling) {
        if (Date.now() - profiler.profiling.startedAt > PROFILE_ROTATE_MS) {
          // Rotate, do not retire: the in-memory sample buffer must stay one minute deep even
          // though the hunt is always on. The discarded window says nothing on purpose - a
          // rotation is the normal case, and only a capture is news.
          void stopProfiler("rotated");
        }
      } else if (!profiler.armed && profiler.captures < PROFILE_CAPTURES_MAX && !profiler.unavailable) {
        void armProfiler();
      }
      const ms = Date.now() - started;
      if (ms > TICK_SLOW_MS) {
        writeLog(`TICK_SLOW ms=${ms} inst=${token} mounted=${mounted} push=${push}`);
      }
    };

    // 宿主内刷新（Ctrl+R）后页面是全新的，必须重新注入；监听器按 webContents 只挂一次。
    const watched = (globalThis.__ccqGaugeWatched ??= new WeakSet());
    const attachNavigationHook = (win: any): void => {
      if (watched.has(win)) {
        return;
      }
      win.webContents.on("did-finish-load", () => {
        mounted = false;
        lastStatus = ""; // 页面是全新的，本 host 的状态行要重发一次
        writeLog(`NAVIGATION inst=${token} -> 下个 tick 重新注入并重发状态`);
      });
      // Only after the listener is on: marking first made one throwing registration
      // (a webContents that is dying) permanently skip this window, so the board would
      // never come back after a refresh in it - and the failure counter never grew.
      watched.add(win);
    };

    writeLog(`LOAD mod=${cmd.name} v=${version} inst=${token} leader=true carrier=claimed payload=${fs.statSync(payloadPath).size}B factory_ms=${Date.now() - openedAt} cwd=${cmd.cwd}`);
    void tick();
    timer = setInterval(() => void tick(), PUSH_INTERVAL_MS);
  };

  /* Every entry into the carrier goes through here. A throw from the retry timer would
   * be an unhandled error inside the user's own host, and a throw from the factory would
   * show up as one info row in their chat; both also have to hand the claim back, or the
   * DevTools leg keeps standing down for a carrier that is not running. */
  const startSafely = async (): Promise<void> => {
    try {
      await startCarrier();
    } catch (error: any) {
      writeLog(`CARRIER_FAILED inst=${token} ${String(error?.message ?? error).slice(0, 160)}`);
      stop("carrier failed");
    }
  };

  const yielded = claimCarrier();
  if (!yielded) {
    await startSafely();
    return;
  }

  // Another host process carries the board: no injection, no polling, no page writes,
  // and its stamp is left exactly as it was. The single timer is the claim retry.
  state.standby = true;
  writeLog(`STAND-DOWN inst=${token} v=${version} 原因=${yielded} -> 本进程不注入、不推送、不写锁，只留 ${CLAIM_RETRY_MS / 1000}s 认领重试`);
  setStatus(statusText());
  let retry: any = setInterval(() => {
    if (claimCarrier()) {
      return;
    }
    clearInterval(retry);
    writeLog(`PROMOTE inst=${token} -> 前任的戳已失效，本进程接手承载`);
    void startSafely();
  }, CLAIM_RETRY_MS);
}
