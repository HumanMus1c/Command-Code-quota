import type { ModApi } from "@commandcode/harness";

// Command Code Quota - mods 注入面探针（只读 + 自我清理）
// 装到 ~/.commandcode/mods/ccq-probe.ts，下一次会话启动即加载；结论写 %TEMP%/ccq-mod-probe.log

declare const process: any;
declare const globalThis: any;

const LOG_NAME = "ccq-mod-probe.log";

function safeJson(value: unknown): string {
  try {
    return JSON.stringify(value) ?? "undefined";
  } catch {
    return `<unserializable:${String(value)}>`;
  }
}

export default async function (cmd: ModApi): Promise<void> {
  const fs = await import("node:fs");
  const path = await import("node:path");
  const os = await import("node:os");
  const logPath = path.join(os.tmpdir(), LOG_NAME);

  globalThis.__ccqProbeSeq = (globalThis.__ccqProbeSeq ?? 0) + 1;
  const inst = globalThis.__ccqProbeSeq as number;
  const startedAt = Date.now();

  const write = (message: string): void => {
    try {
      fs.appendFileSync(logPath, `${new Date().toISOString()} pid=${process.pid} inst=${inst} ${message}\n`);
    } catch {
      // 日志写不出去时静默，绝不让探针把宿主带崩
    }
  };

  const timers: any[] = [];
  const ui = cmd.ui as any;

  write(`ENTER name=${cmd.name} cwd=${cmd.cwd} capabilities=${safeJson(ui?.capabilities)}`);
  ui.setStatus(`CCQ inst=${inst} t=${Math.round(startedAt / 1000)}`);

  const loadElectron = async (): Promise<{ mod: any; route: string; detail: string }> => {
    const routes: { name: string; fn: () => Promise<any> }[] = [
      {
        name: 'import("electron")',
        fn: async () => await import("electron"),
      },
      {
        name: 'createRequire(import.meta.url)',
        fn: async () => {
          const { createRequire } = await import("node:module");
          return createRequire(import.meta.url)("electron");
        },
      },
      {
        name: 'createRequire(process.execPath)',
        fn: async () => {
          const { createRequire } = await import("node:module");
          return createRequire(process.execPath as string)("electron");
        },
      },
      {
        name: 'process.electronBinding-free require("app")',
        fn: async () => {
          const { createRequire } = await import("node:module");
          return createRequire(import.meta.url)("electron/app");
        },
      },
    ];
    const failures: string[] = [];
    for (const route of routes) {
      try {
        const mod = await route.fn();
        if (mod && typeof mod === "object") return { mod, route: route.name, detail: failures.join("; ") };
        failures.push(`${route.name}: 返回非对象 ${String(mod)}`);
      } catch (error: any) {
        failures.push(`${route.name}: ${String(error?.message ?? error).slice(0, 160)}`);
      }
    }
    return { mod: null, route: "NONE", detail: failures.join(" || ") };
  };

  const runJs = async (target: any, body: string, label: string): Promise<void> => {
    try {
      const result = await target.webContents.executeJavaScript(`(async()=>{${body}})()`, true);
      write(`${label} => ${safeJson(result)}`);
    } catch (error: any) {
      write(`${label} THREW ${String(error?.message ?? error)}`);
    }
  };

  try {
    const got = await loadElectron();
    write(`ELECTRON_ROUTE=${got.route} attempts=${got.detail || "n/a"}`);
    const electron: any = got.mod;
    if (!electron) {
      write("ELECTRON_UNAVAILABLE -> 所有取 electron 的路子都失败，DOM 注入面判否");
      write(`SURFACE keys exec=${typeof (cmd as any).exec} setStatus=${typeof ui?.setStatus} notify=${typeof ui?.notify} widget=${typeof ui?.widget} getContextUsage=${typeof (cmd as any).getContextUsage}`);
      ui.setStatus(`CCQ inst=${inst} NO-ELECTRON`);
      return;
    }
    write(`ELECTRON keys=${Object.keys(electron).sort().join(",")}`);
    write(`PROCESS versions.electron=${process.versions?.electron} node=${process.versions?.node} type=${process.type}`);
    write(`SURFACE keys exec=${typeof (cmd as any).exec} setStatus=${typeof ui?.setStatus} notify=${typeof ui?.notify} widget=${typeof ui?.widget} getContextUsage=${typeof (cmd as any).getContextUsage}`);

    const windows = electron?.BrowserWindow?.getAllWindows?.() ?? [];
    write(
      `WINDOWS count=${windows.length} ` +
        windows
          .map((w: any, i: number) => `#${i} type=${w?.webContents?.getType?.()} destroyed=${w?.isDestroyed?.()} title=${JSON.stringify(String(w?.title ?? ""))}`)
          .join(" | "),
    );

    const target = windows.find((w: any) => !w?.isDestroyed?.() && String(w?.webContents?.getType?.()) === "window") ?? windows.find((w: any) => !w?.isDestroyed?.());
    if (!target) {
      write("NO_TARGET_WINDOW -> electron 可用但拿不到窗口，DOM 面判否");
      return;
    }
    write(`TARGET ok id=${target.webContents?.id}`);

    const readEnv = `
      const api = window.electronAPI;
      return {
        protocol: location.protocol,
        title: document.title,
        composer: document.querySelectorAll('.cc-composer').length,
        surface: document.querySelectorAll('.cc-composer-surface').length,
        statusRow: document.querySelectorAll('[data-mod-status]').length,
        statusSpans: [...document.querySelectorAll('[data-mod-status] span[data-mod]')].map(s => ({
          mod: s.getAttribute('data-mod'), text: s.textContent, w: Math.round(s.getBoundingClientRect().width),
        })),
        apiType: typeof api,
        apiMethods: api ? Object.keys(api).length : 0,
        hasAccountOverview: typeof api?.accountOverview,
      };`;

    const injectDom = `
      const host = document.querySelector('.cc-composer');
      if (!host || !host.parentElement) return {skipped: 'no .cc-composer yet'};
      const parent = host.parentElement;
      const probe = document.createElement('div');
      probe.id = '__ccq_probe_node';
      probe.textContent = 'CCQ PROBE';
      probe.setAttribute('style', 'height:24px;line-height:24px;font-size:12px;background:#22c55e;color:#000');
      const before = host.getBoundingClientRect();
      parent.insertBefore(probe, host);
      const r = probe.getBoundingClientRect();
      probe.style.display = 'none';
      const hiddenHeight = probe.getBoundingClientRect().height;
      probe.style.display = '';
      probe.remove();
      const after = host.getBoundingClientRect();
      return {
        probe: {x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height)},
        composerBefore: {y: Math.round(before.y), h: Math.round(before.height)},
        composerAfter: {y: Math.round(after.y), h: Math.round(after.height)},
        hiddenHeight,
        parentDisplay: getComputedStyle(parent).display,
        remaining: document.querySelectorAll('#__ccq_probe_node').length,
      };`;

    // 只取额度数值与字段名，绝不落身份字段（账号名/邮箱/头像一律不读）
    const readQuota = `
      const env = await window.electronAPI.accountOverview();
      const ov = (env && env.overview) || {};
      const wl = ov.windowLimits || {};
      return {
        envelopeKeys: Object.keys(env || {}),
        success: env && env.success,
        overviewKeys: Object.keys(ov),
        fiveHour: wl.fiveHour ? {cap: wl.fiveHour.cap, used: wl.fiveHour.used, resetAt: typeof wl.fiveHour.resetAt} : null,
        weekly: wl.weekly ? {cap: wl.weekly.cap, used: wl.weekly.used, resetAt: typeof wl.weekly.resetAt} : null,
        creditsKeys: ov.credits ? Object.keys(ov.credits) : null,
        planId: ov.subscription ? ov.subscription.planId : null,
      };`;

    await runJs(target, readEnv, "READ_ENV@0");
    await runJs(target, injectDom, "INJECT_DOM@0");
    await runJs(target, readQuota, "READ_QUOTA@0");

    timers.push(
      setTimeout(() => {
        void runJs(target, readEnv, "READ_ENV@1500");
        void runJs(target, injectDom, "INJECT_DOM@1500");
      }, 1500),
    );
    timers.push(
      setTimeout(() => {
        void runJs(target, readEnv, "READ_ENV@4000");
        write(`EXIT inst=${inst} elapsedMs=${Date.now() - startedAt} (status 故意保留，用于数状态段)`);
      }, 4000),
    );
  } catch (error: any) {
    write(`FATAL ${String(error?.message ?? error)}`);
  }
}
