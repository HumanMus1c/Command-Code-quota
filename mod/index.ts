// Command Code Quota 载体 mod（M-2：宿主内注入 + 服务推送）。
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

export default async function (cmd: ModApi): Promise<void> {
  const fs = await import("node:fs");
  const path = await import("node:path");
  const os = await import("node:os");
  const crypto = await import("node:crypto");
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

  /* Shared, in-process, and read by every instance: the renderer only ever shows the
   * segments of the *active* mod host, and a new host becomes active on every fresh
   * chat. So the leader alone cannot keep that row alive - each instance has to write
   * it, and only the leader owns the timers, the injection and the push. */
  const state = (registry.state ??= { version, push: false, mounted: false });
  const statusText = (): string =>
    `${LABEL} v${state.version} · ${state.push ? "服务在推" : state.mounted ? "仅宿主数据" : "未挂载"}`;

  const setStatus = (text: string): void => {
    try {
      cmd.ui.setStatus(text);
    } catch (error: any) {
      // Swallowing this silently once made a dead write look like a live row.
      writeLog(`STATUS_FAILED inst=${token} ${String(error?.message ?? error).slice(0, 120)}`);
    }
  };
  setStatus(statusText());

  if (registry.leaderToken) {
    // The incumbent keeps serving for the life of the process, so a newer build only
    // takes over after the host restarts - the same rule the DevTools leg already
    // lives by. Logging both versions is what makes "why is the old text still up"
    // answerable from the log alone.
    writeLog(`SLAVE inst=${token} leader=${registry.leaderToken} mine=${version} leader_version=${registry.leaderVersion || "?"}`);
    return; // 只有 leader 持有定时器与注入权，其余实例零资源占用
  }
  registry.leaderToken = token;
  registry.leaderVersion = version;

  const heartbeat = (state: Record<string, unknown>): void => {
    try {
      fs.mkdirSync(runtime, { recursive: true });
      const temp = `${lockPath}.${process.pid}.tmp`;
      fs.writeFileSync(temp, JSON.stringify({ pid: process.pid, token, at: Date.now(), version, ...state }, null, 2));
      fs.renameSync(temp, lockPath);
    } catch (error: any) {
      writeLog(`LOCK-FAILED ${String(error?.message ?? error)}`);
    }
  };

  const loadElectron = async (): Promise<any> => {
    const { createRequire } = await import("node:module");
    try {
      return await import("electron");
    } catch (directError: any) {
      writeLog(`IMPORT_ELECTRON_FAILED ${String(directError?.message ?? directError).slice(0, 140)}`);
    }
    try {
      return createRequire(import.meta.url)("electron");
    } catch (error: any) {
      writeLog(`REQUIRE_ELECTRON_FAILED ${String(error?.message ?? error).slice(0, 140)}`);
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
  let lastStatus = "";

  const stop = (reason: string): void => {
    if (timer !== undefined) {
      clearInterval(timer);
      timer = undefined;
    }
    writeLog(`STOP ${reason} inst=${token}`);
    heartbeat({ push: false, injected: false, stopped: reason });
  };

  const electron = await loadElectron();
  if (!electron?.BrowserWindow) {
    writeLog(`NO_ELECTRON inst=${token} -> CDP 腿保持可用（不声明 push）`);
    setStatus(`${LABEL} v${version} · 取不到 electron，走调试端口注入`);
    heartbeat({ push: false, injected: false, reason: "no-electron" });
    return;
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
    const win = pickWindow();
    if (!win) {
      stop("window destroyed");
      return;
    }
    attachNavigationHook(win);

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
      try {
        await win.webContents.executeJavaScript(updateExpression(body), true);
        push = true;
        pushFailures = 0;
      } catch (error: any) {
        pageFailures += 1;
        writeLog(`UPDATE_ERROR ${String(error?.message ?? error).slice(0, 160)} fails=${pageFailures}`);
      }
    }

    heartbeat({ push, injected: mounted });
    state.push = push;
    state.mounted = mounted;
    // Only re-write when this host's text actually changed: every write pushes an IPC
    // frame that repaints the host's status row.
    const text = statusText();
    if (text !== lastStatus) {
      lastStatus = text;
      setStatus(text);
    }
  };

  // 宿主内刷新（Ctrl+R）后页面是全新的，必须重新注入；监听器按 webContents 只挂一次。
  const watched = (globalThis.__ccqGaugeWatched ??= new WeakSet());
  const attachNavigationHook = (win: any): void => {
    if (watched.has(win)) {
      return;
    }
    watched.add(win);
    win.webContents.on("did-finish-load", () => {
      mounted = false;
      lastStatus = ""; // 页面是全新的，本 host 的状态行要重发一次
      writeLog(`NAVIGATION inst=${token} -> 下个 tick 重新注入并重发状态`);
    });
  };

  writeLog(`LOAD mod=${cmd.name} v=${version} inst=${token} leader=true payload=${fs.statSync(payloadPath).size}B cwd=${cmd.cwd}`);
  void tick();
  timer = setInterval(() => void tick(), PUSH_INTERVAL_MS);
}
