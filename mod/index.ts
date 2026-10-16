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

  const registry = (globalThis.__ccqGauge ??= { instances: 0, leaderToken: null, state: null });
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
  // Once per process, not once per window: the switches are a property of the process, and the
  // log has a line budget precisely because it lives inside the user's host.
  if (registry.instances === 1) {
    writeLog(`FLAGS inst=${token} pid=${process.pid} on=${flagsOn}`);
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

  /* `carrier` is what separates a claim from a corpse in the same file: a record left by
   * a mod that never got electron, or by one that stopped, must not make another process
   * stand down. */
  let holding = false;

  const stampBody = (patch: Record<string, unknown>): string =>
    JSON.stringify({ pid: process.pid, token, at: Date.now(), version, carrier: holding, ...patch }, null, 2);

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
      if (lastTickAt) {
        // Late arrival of our own timer = the host's main thread was busy elsewhere.
        const gap = started - lastTickAt;
        if (gap > LOOP_STALL_MS) {
          // A laptop that slept for hours also arrives "late", and writing it up as a
          // 29565002 ms stall would poison every count of real freezes taken from this
          // log. Suspended is not blocked, so it gets a name that says so.
          const kind = gap > LOOP_IDLE_MS ? "LOOP_IDLE" : "LOOP_STALL";
          writeLog(`${kind} ms=${gap} expected=${PUSH_INTERVAL_MS} inst=${token}`);
        }
      }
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
