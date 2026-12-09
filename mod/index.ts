// Command Code Quota native gauge: the readout as a host surface, not an injection.
//
// Command Code 0.2.0 runs mods in the engine utility process, where there is no
// BrowserWindow to evaluate into. The board is therefore built from cmd.ui.widget,
// cmd.ui.pane and cmd.ui.setStatus, and the only outside data it reads is the same
// loopback payload the carrier always fetched. Electron, the DevTools port and
// payload.js are gone from this file on purpose; app/web/widget.js stays as the
// browser preview and is never installed for the host.
import type { ModApi } from "@commandcode/harness";

declare const process: any;
declare const globalThis: any;

const LABEL = "CCQ";
const SERVICE_PORT = 18927; // entry.py --port 的默认值，--status 探的也是它
const POLL_MS = 2_500;
const UI_MS = 1_000;
// A host can hand a mod its factory before the renderer subscribes to the surface.
// The capability getter is the only signal, and it answers false until that lands;
// retry briefly so opening an existing chat does not have to wait for a run.
const SURFACE_RETRY_MS = 500;
const SURFACE_RETRY_LIMIT = 60; // 30 s, then this host is treated as headless
const FETCH_TIMEOUT_MS = 3_000;
const LOG_LIMIT_BYTES = 256 * 1024;
// Freshness window for another host process's claim on mod.lock. It has to equal
// watchdog.MOD_STALE_MS; tests/test_mod_carrier.py pins the two together.
const CARRIER_STALE_MS = 30_000;
// A process that lost the claim retries it on this clock.
const CLAIM_RETRY_MS = 10_000;
// The poller is per engine process, not per machine: globalThis is the only shared
// thing two sessions in one process have, and it does not cross processes. A host
// takes over from a dead poller once its stamp ages past this.
const POLLER_STALE_MS = 10_000;

/* M-4: the per-request streaming time the board's tok/s needs. Nothing else on this
 * machine can say how long one model call took: the host's account counters are cached
 * aggregates (D-12), its bridge returns no durations at all, and the upstream
 * per-request records need a browser cookie this account does not have - which is why
 * /api/live answers rates.basis:"none" and every per-second figure is a dash.
 * The event stream brackets the call, so the measurement happens here. */
const USAGE_PATH = "/api/usage/local";
const USAGE_QUEUE_MAX = 120;
const USAGE_POST_TIMEOUT_MS = 2_000;
// A pairing longer than this is a lost stamp, not an hour-long answer, and it would sit
// in the denominator as if it were real.
const USAGE_REQUEST_MAX_MS = 600_000;
// The rollback switch the plan promised: flip this to false and no observer is registered.
const USAGE_REPORTING = true;

/* The HUD's route to "which chat is on screen". A session start claims the focus in the
 * shared process snapshot; only the claimant heartbeats, so two open chats cannot overwrite
 * each other every second. The HUD reads the cost from the payload it already polls. */
const FOCUS_PATH = "/api/focus";
const FOCUS_HEARTBEAT_MS = 20_000;
const FOCUS_POST_TIMEOUT_MS = 1_500;

type Seg = { text: string; color?: string; dim?: boolean; bold?: boolean };
type NativeSnap = {
  rev: number;
  at: number;
  polledAt: number;
  body: any | null;
  error: string;
  hosts: number;
  focusToken: string | null;
};

const COLOR_CODES: Record<string, number> = {
  red: 31,
  green: 32,
  yellow: 33,
  blue: 34,
  magenta: 35,
  cyan: 36,
  white: 37,
  gray: 90,
};

const isObject = (value: any): boolean => !!value && typeof value === "object" && !Array.isArray(value);

const num = (value: any): number | null => {
  if (typeof value === "number") {
    return Number.isFinite(value) ? value : null;
  }
  if (typeof value === "string" && value.trim()) {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
};

const clamp = (value: number, low: number, high: number): number => Math.min(high, Math.max(low, value));

/* The widgets draw into a fixed 80 columns on desktop and an arbitrary width in the
 * TUI. Every line is assembled from plain segments and measured before ANSI is added,
 * so a stale terminal font or a CJK label cannot make a line wrap mid-meter. */
const charWidth = (ch: string): number => {
  const cp = ch.codePointAt(0) || 0;
  const wide =
    (cp >= 0x1100 && cp <= 0x115f) ||
    (cp >= 0x2e80 && cp <= 0xa4cf) ||
    (cp >= 0xac00 && cp <= 0xd7a3) ||
    (cp >= 0xf900 && cp <= 0xfaff) ||
    (cp >= 0xfe10 && cp <= 0xfe6f) ||
    (cp >= 0xff00 && cp <= 0xff60) ||
    (cp >= 0xffe0 && cp <= 0xffe6) ||
    (cp >= 0x1f300 && cp <= 0x1faff) ||
    (cp >= 0x20000 && cp <= 0x3fffd);
  return wide ? 2 : 1;
};

const textWidth = (text: string): number => {
  let width = 0;
  for (const ch of text) {
    width += charWidth(ch);
  }
  return width;
};

const paint = (seg: Seg): string => {
  let open = "";
  if (seg.bold) open += "\u001b[1m";
  if (seg.dim) open += "\u001b[2m";
  const code = seg.color ? COLOR_CODES[seg.color] : undefined;
  if (code) open += `\u001b[${code}m`;
  return open ? `${open}${seg.text}\u001b[0m` : seg.text;
};

const fit = (segs: Seg[], width: number): string => {
  const total = segs.reduce((sum, seg) => sum + textWidth(seg.text), 0);
  if (total <= width) {
    return segs.map(paint).join("");
  }
  const out: Seg[] = [];
  const budget = Math.max(0, width - 1);
  let used = 0;
  for (const seg of segs) {
    if (used >= budget) break;
    let text = "";
    let added = 0;
    for (const ch of seg.text) {
      const step = charWidth(ch);
      if (used + added + step > budget) break;
      text += ch;
      added += step;
    }
    if (text) out.push({ ...seg, text });
    used += added;
    if (added < textWidth(seg.text)) break;
  }
  out.push({ text: "…", color: "gray" });
  return out.map(paint).join("");
};

const clip = (text: string, width: number): string => fit([{ text }], Math.max(1, width));

const meter = (pct: number | null, cells: number): Seg => {
  if (pct === null) {
    return { text: "░".repeat(cells), color: "gray", dim: true };
  }
  const filled = clamp(Math.round((pct / 100) * cells), 0, cells);
  return {
    text: `${"█".repeat(filled)}${"░".repeat(cells - filled)}`,
    color: pct >= 50 ? "green" : pct >= 20 ? "yellow" : "red",
  };
};

const pctColor = (pct: number | null): string =>
  pct === null ? "gray" : pct >= 50 ? "green" : pct >= 20 ? "yellow" : "red";

const shortLeft = (resetAt: any): string => {
  const at = num(resetAt);
  if (!at || at <= 0) return "";
  const remaining = at - Date.now();
  if (remaining <= 0) return "0m";
  const minutes = Math.floor(remaining / 60_000);
  if (minutes < 60) return `${Math.max(1, minutes)}m`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours}h`;
  return `${Math.floor(hours / 24)}d`;
};

const resetLabel = (resetAt: any): string => {
  const at = num(resetAt);
  if (!at || at <= 0) return "";
  const when = new Date(at);
  const clock = `${String(when.getHours()).padStart(2, "0")}:${String(when.getMinutes()).padStart(2, "0")}`;
  if (at - Date.now() <= 24 * 3_600_000) {
    return `${clock}（${shortLeft(at)}）`;
  }
  const month = String(when.getMonth() + 1).padStart(2, "0");
  const day = String(when.getDate()).padStart(2, "0");
  return `${month}-${day}（${shortLeft(at)}）`;
};

const fmtRate = (value: number | null): string =>
  value === null ? "—" : value >= 100 ? value.toFixed(0) : value.toFixed(1);

const fmtTokens = (value: number | null): string => {
  if (value === null) return "—";
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(1)}M`;
  if (value >= 1_000) return `${Math.round(value / 1_000)}k`;
  return String(Math.round(value));
};

const fmtCredits = (value: number | null): string => {
  if (value === null) return "—";
  return value >= 100 ? value.toFixed(0) : value.toFixed(1);
};

const fmtUsd = (value: number | null): string => {
  if (value === null) return "—";
  if (value >= 100) return `$${value.toFixed(0)}`;
  if (value >= 10) return `$${value.toFixed(1)}`;
  return `$${value.toFixed(2)}`;
};

const fmtMinutes = (minutes: number | null): string => {
  if (minutes === null) return "—";
  if (minutes >= 120) return `${(minutes / 60).toFixed(1)}h`;
  return `${Math.round(minutes)}m`;
};

const padLabel = (label: string, width: number): string => {
  const pad = Math.max(1, width - textWidth(label));
  return `${label}${" ".repeat(pad)}`;
};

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
    pollerToken: null as string | null,
    state: null,
  });
  registry.instances += 1;
  const token = `${process.pid}#${registry.instances}`;

  /* The one thing sessions in this process share. cmd.events is a per-host bus, so it
   * cannot wake another chat; this object can, because it belongs to the utility
   * process both hosts live in. */
  const native: NativeSnap = (globalThis.__ccqGaugeNative ??= {
    rev: 0,
    at: 0,
    polledAt: 0,
    body: null,
    error: "",
    hosts: 0,
    focusToken: null,
  });
  native.hosts += 1;
  // A snapshot left by an older build has no claimant yet; default it instead of
  // comparing an undefined value against every token.
  native.focusToken = native.focusToken ?? null;

  let version = "?";
  for (const name of ["package.json", "manifest.json"]) {
    try {
      const data = JSON.parse(fs.readFileSync(path.join(here, name), "utf8"));
      const found = String(data.version || data.widget_version || "");
      if (found) {
        version = found;
        break;
      }
    } catch {
      // A mod installed without its package.json is still worth reading; the version
      // is a label, not a gate.
    }
  }

  let sessionId = "";
  let surfaceOk = false;
  let lastStatus = "";
  let lastFrame = "";
  let surfacesRegistered = false;
  let ticker: any = null;
  let pollTimer: any = null;
  let claimTimer: any = null;
  let surfaceTimer: any = null;
  let surfaceTries = 0;
  let surfaceFailAt = 0;
  let inFlight = false;
  let holding = false;

  /* Capabilities are getters, not constants: a host that has not subscribed its surface
   * yet answers false, and the same host answers true a moment later. Ask at the point
   * of registration, never once at import. */
  const capabilities = (): { status: boolean; surface: boolean } => {
    try {
      const caps = (cmd.ui as any).capabilities;
      return {
        status: caps?.status !== false,
        surface: caps?.surface !== false,
      };
    } catch {
      return { status: true, surface: true };
    }
  };
  const interactive = (): boolean => {
    const caps = capabilities();
    return caps.status || caps.surface;
  };

  const every = (ms: number, callback: () => void): any => {
    if (cmd.clock && typeof cmd.clock.every === "function") {
      return cmd.clock.every(ms, callback);
    }
    const timer = setInterval(callback, ms);
    timer?.unref?.();
    return { dispose: () => clearInterval(timer) };
  };

  const readCtx = (): any => {
    try {
      return cmd.getContextUsage?.();
    } catch {
      return undefined;
    }
  };

  const focusUrl = `http://127.0.0.1:${SERVICE_PORT}${FOCUS_PATH}`;
  let lastFocusAt = 0;
  let lastFocusSig = "";

  const postFocus = (body: Record<string, unknown>): void => {
    void fetch(focusUrl, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(FOCUS_POST_TIMEOUT_MS),
    }).catch(() => {
      // Fire-and-forget: the next heartbeat retries, and a stopped service must not
      // become an error inside the user's host.
    });
  };

  const maybePostFocus = (force = false): void => {
    if (!sessionId || native.focusToken !== token) return;
    const ctx = readCtx();
    const tokens = num(ctx?.tokens);
    const window = num(ctx?.contextWindow);
    const percent = num(ctx?.percent);
    const body = {
      session_id: sessionId,
      context: { tokens, window, percent },
    };
    const sig = JSON.stringify(body);
    const now = Date.now();
    if (!force && sig === lastFocusSig && now - lastFocusAt < FOCUS_HEARTBEAT_MS) return;
    const changed = sig !== lastFocusSig;
    lastFocusSig = sig;
    lastFocusAt = now;
    if (changed) {
      writeLog(`FOCUS inst=${token} session=set pct=${percent === null ? "-" : Math.round(percent)}`);
    }
    postFocus(body);
  };

  const claimFocus = (): void => {
    if (!sessionId) return;
    native.focusToken = token;
    maybePostFocus(true);
  };

  const releaseFocus = (): void => {
    if (native.focusToken !== token) return;
    native.focusToken = null;
    lastFocusSig = "";
    lastFocusAt = 0;
    postFocus({ clear: true });
  };

  const windowOf = (kind: string): any => {
    const all = (native.body as any)?.windows;
    const raw = isObject(all) ? all[kind] : null;
    if (isObject(raw)) return raw;
    // An older service predates `windows`. Its `monthly` survives, and losing the
    // monthly meter too would punish the one field the old payload already had.
    if (kind === "monthly") {
      const monthly = (native.body as any)?.monthly;
      if (isObject(monthly)) return { ...monthly, available: true };
    }
    return null;
  };

  const windowPct = (win: any): number | null => {
    if (!win || win.available === false) return null;
    const pct = num(win.remaining_pct);
    if (pct !== null) return clamp(pct, 0, 100);
    const remaining = num(win.remaining);
    const cap = num(win.cap);
    if (remaining !== null && cap !== null && cap > 0) {
      return clamp((remaining / cap) * 100, 0, 100);
    }
    return null;
  };

  const chat = (): any => {
    if (!sessionId) return null;
    const rows = (native.body as any)?.conversations;
    const row = isObject(rows) ? rows[sessionId] : null;
    return isObject(row) ? row : null;
  };

  const rateOf = (): { value: number; local: boolean } | null => {
    const row = chat();
    const out = num(row?.out);
    const active = num(row?.active_ms);
    if (out !== null && active !== null && active >= 1_000 && out > 0) {
      return { value: out / (active / 1_000), local: true };
    }
    // The account-wide fallback is a retention-window number, not this chat's pace;
    // the widget marks it with `~` so the two cannot be read as the same measurement.
    const account = num((native.body as any)?.rates?.tokens_per_sec);
    return account !== null && account > 0 ? { value: account, local: false } : null;
  };

  const cacheOf = (): { value: number; local: boolean } | null => {
    const row = chat();
    const cacheRead = num(row?.cache_read);
    const input = num(row?.input);
    if (cacheRead !== null && input !== null && cacheRead + input > 0) {
      return { value: (cacheRead / (cacheRead + input)) * 100, local: true };
    }
    const account = num((native.body as any)?.rates?.hit_rate_pct);
    return account !== null ? { value: account, local: false } : null;
  };

  const freshWord = (state: any): Seg => {
    switch (String(state || "")) {
      case "live":
        return { text: "正常", color: "green" };
      case "refreshing":
        return { text: "刷新中", color: "cyan" };
      case "stale":
        return { text: "陈旧", color: "yellow" };
      case "empty":
        return { text: "无快照", color: "yellow" };
      case "error":
        return { text: "异常", color: "red" };
      case "unconfigured":
        return { text: "未连接", color: "yellow" };
      default:
        return { text: "未知", color: "gray" };
    }
  };

  const statusText = (): string => {
    const data = native.body;
    if (!data) {
      return native.error
        ? paint({ text: `${LABEL} 离线`, color: "red" })
        : paint({ text: `${LABEL} 等待本机服务`, color: "yellow" });
    }
    const bits: string[] = [LABEL];
    if (data.mode === "demo") {
      bits.push(paint({ text: "演示", color: "magenta" }));
    }
    const pct = (kind: string): string => {
      const value = windowPct(windowOf(kind));
      return value === null ? "—" : String(Math.round(value));
    };
    // No separators inside the three pairs: the built-ins own most of the row, and
    // this segment is cut at the terminal edge before it is ever widened.
    bits.push(`5h ${pct("five_hour")}`, `wk ${pct("weekly")}`, `mo ${pct("monthly")}`);
    const rate = rateOf();
    if (rate) bits.push(`${fmtRate(rate.value)} t/s`);
    return `${bits.join(" ")} · ${paint(freshWord(data.fresh?.state))}`;
  };

  const lineOne = (width: number): string => {
    const cells = width >= 72 ? 10 : width >= 56 ? 6 : 3;
    const showLeft = width >= 56;
    const kinds: Array<[string, string]> =
      width >= 40
        ? [
            ["5h", "five_hour"],
            ["wk", "weekly"],
            ["mo", "monthly"],
          ]
        : [
            ["5h", "five_hour"],
            ["wk", "weekly"],
          ];
    const segs: Seg[] = [];
    kinds.forEach(([label, kind], index) => {
      if (index) segs.push({ text: "  " });
      const win = windowOf(kind);
      const pct = windowPct(win);
      segs.push({ text: `${label} `, dim: true });
      segs.push(meter(pct, cells));
      segs.push({
        text: ` ${pct === null ? "   —" : `${Math.round(pct)}%`.padStart(4)}`,
        color: pctColor(pct),
      });
      const left = showLeft ? shortLeft(win?.reset_at) : "";
      if (left) segs.push({ text: ` ${left}`, dim: true });
    });
    return fit(segs, width);
  };

  const lineTwo = (width: number): string => {
    const rate = rateOf();
    const cache = cacheOf();
    const ctx = readCtx();
    const segs: Seg[] = [
      { text: "tok/s ", dim: true },
      { text: rate ? `${rate.local ? "" : "~"}${fmtRate(rate.value)}` : "—" },
      { text: "  cache ", dim: true },
      { text: cache ? `${cache.local ? "" : "~"}${Math.round(cache.value)}%` : "—" },
      { text: "  ctx ", dim: true },
    ];
    const percent = num(ctx?.percent);
    if (percent !== null) {
      const detail =
        width >= 52 ? ` ${fmtTokens(num(ctx?.tokens))}/${fmtTokens(num(ctx?.contextWindow))}` : "";
      segs.push({ text: `${Math.round(percent)}%${detail}` });
    } else {
      segs.push({ text: "—" });
    }
    if (width >= 72) {
      const burn = num((native.body as any)?.projections?.five_hour?.burn_per_hour);
      if (burn !== null) {
        segs.push({ text: "  5h burn ", dim: true }, { text: `${fmtRate(burn)}/h` });
      }
    }
    return fit(segs, width);
  };

  const lineThree = (width: number): string => {
    const segs: Seg[] = [];
    const data = native.body;
    if (data?.mode === "demo") {
      segs.push({ text: "demo  ", color: "magenta" });
    }
    const row = chat();
    if (row) {
      segs.push({ text: "chat ", dim: true }, { text: fmtUsd(num(row.cost)) });
      if (width >= 56) {
        const tokens = num(row.tokens);
        if (tokens !== null) segs.push({ text: "  " }, { text: `${fmtTokens(tokens)} tok` });
        const requests = num(row.requests);
        if (requests !== null) segs.push({ text: "  " }, { text: `${Math.round(requests)} req` });
      }
      segs.push({ text: "  " });
    }
    const state: Seg = native.error
      ? { text: "down", color: "red" }
      : data
        ? { text: "ok", color: "green" }
        : { text: "wait", color: "yellow" };
    segs.push({ text: "svc ", dim: true }, state);
    return fit(segs, width);
  };

  const renderWidget = (info?: { width?: number }): any[] => {
    const width = Math.max(20, Math.min(120, Math.round(Number(info?.width) || 80)));
    return [lineOne(width), lineTwo(width), lineThree(width)];
  };

  const renderPane = (info?: { width?: number }): any[] => {
    const width = Math.max(24, Math.round(Number(info?.width) || 80));
    const limit = Math.max(20, width - 2);
    const line = (text: string): string => clip(text, limit);
    const nodes: any[] = [];

    const quota: string[] = [];
    for (const [kind, fallback] of [
      ["five_hour", "5 小时"],
      ["weekly", "本周"],
      ["monthly", "本月"],
    ]) {
      const win = windowOf(kind);
      const label = padLabel(String(win?.label || fallback), 8);
      if (!win || win.available === false) {
        const note = win?.note ? ` · ${win.note}` : "";
        quota.push(line(`${label}—${note}`));
        continue;
      }
      const pct = windowPct(win);
      const remaining = num(win.remaining);
      const cap = num(win.cap);
      let detail = "—";
      if (remaining !== null && cap !== null) detail = `${fmtCredits(remaining)} / ${fmtCredits(cap)} cr`;
      else if (remaining !== null) detail = `${fmtCredits(remaining)} cr`;
      const reset = resetLabel(win.reset_at);
      quota.push(
        line(
          `${label}剩余 ${detail}${pct === null ? "" : ` · ${Math.round(pct)}%`}${reset ? ` · ${reset} 重置` : ""}`,
        ),
      );
    }
    const burn = (native.body as any)?.projections?.five_hour;
    if (isObject(burn)) {
      const parts: string[] = [];
      const perHour = num(burn.burn_per_hour);
      if (perHour !== null) parts.push(`5h 燃烧 ${perHour.toFixed(1)} cr/h`);
      const verdict = String(burn.verdict || "");
      const minutes = num(burn.minutes_left);
      if (verdict === "before_reset") parts.push(`按此速度 ${fmtMinutes(minutes)} 后耗尽（重置前）`);
      else if (verdict === "after_reset") parts.push("重置前不会耗尽");
      else if (verdict === "exhausted") parts.push("本窗口已耗尽");
      else if (verdict === "idle") parts.push("当前无消耗");
      else if (verdict === "open") parts.push(`按此速度 ${fmtMinutes(minutes)} 后耗尽`);
      if (parts.length) quota.push(line(parts.join(" · ")));
    }
    nodes.push({ type: "box", title: "额度窗口", children: quota });

    const rates: string[] = [];
    const rate = rateOf();
    const row = chat();
    if (rate && rate.local && row) {
      const active = num(row.active_ms) || 0;
      rates.push(
        line(
          `本对话   ${fmtRate(rate.value)} tok/s（${fmtTokens(num(row.out))} out / ${Math.round(active / 1000)}s 流式）`,
        ),
      );
    } else if (rate) {
      rates.push(line("本对话   —（还没有计时样本）"));
    } else {
      rates.push(line("本对话   —"));
    }
    const account = num((native.body as any)?.rates?.tokens_per_sec);
    const windowMs = num((native.body as any)?.rates?.window_ms) || 0;
    if (account !== null) {
      const scope = windowMs > 0 ? `最近 ${Math.round(windowMs / 60_000)} 分钟` : "留存区间，含空闲";
      rates.push(line(`账户     ${fmtRate(account)} tok/s（${scope}）`));
    } else {
      rates.push(line("账户     —"));
    }
    const cache = cacheOf();
    if (cache) {
      const basis = cache.local ? "本对话 cache_read / (input + cache_read)" : "账户缓存桶";
      rates.push(line(`缓存     ${Math.round(cache.value)}%（${basis}）`));
    } else {
      rates.push(line("缓存     —"));
    }
    const ctx = readCtx();
    const ctxPct = num(ctx?.percent);
    if (ctxPct !== null) {
      rates.push(
        line(
          `上下文   ${fmtTokens(num(ctx?.tokens))} / ${fmtTokens(num(ctx?.contextWindow))}（${Math.round(ctxPct)}%）`,
        ),
      );
    } else {
      rates.push(line("上下文   —（首次模型调用后出现）"));
    }
    nodes.push({ type: "box", title: "吞吐与缓存", children: rates });

    nodes.push("");
    const chatLines: string[] = [];
    const current = chat();
    if (!current) {
      chatLines.push(line("尚未进入本地转录；发出下一条消息后出现。"));
    } else {
      chatLines.push(line(`id       ${sessionId.slice(0, 8)}…`));
      chatLines.push(line(`费用     ${fmtUsd(num(current.cost))}（USD）`));
      chatLines.push(
        line(
          `tokens   ${fmtTokens(num(current.tokens))}（in ${fmtTokens(num(current.input))} / out ${fmtTokens(num(current.out))}）`,
        ),
      );
      chatLines.push(line(`缓存读   ${fmtTokens(num(current.cache_read))}`));
      chatLines.push(line(`请求     ${fmtTokens(num(current.requests))}`));
    }
    nodes.push({ type: "box", title: "本对话", children: chatLines });

    nodes.push("");
    const service: string[] = [];
    if (!native.body) {
      service.push(line(`状态     ${native.error ? "down" : "waiting"} · 127.0.0.1:${SERVICE_PORT}`));
      if (native.error) service.push(line(`原因     ${native.error}`));
      service.push(line("等待本机服务；每 2.5 秒重试。"));
    } else {
      const age = native.at ? `${Math.max(0, Math.round((Date.now() - native.at) / 1000))}s 前` : "从未";
      const upstream = freshWord(native.body.fresh?.state).text;
      service.push(
        line(
          `状态     ${native.error ? `down（${native.error}）` : `${upstream} · ${age}`} · 127.0.0.1:${SERVICE_PORT}`,
        ),
      );
      service.push(line(`模式     ${native.body.mode || "?"} · 载荷 v${native.body.version || "?"}`));
      service.push(line(`插件     native ${version}${surfaceOk ? "" : " · 表面未注册"}`));
    }
    nodes.push({ type: "box", title: "服务", children: service });

    return nodes;
  };

  const setStatus = (text: string): boolean => {
    if (!capabilities().status) return false;
    try {
      cmd.ui.setStatus(text);
      return true;
    } catch (error: any) {
      // Swallowing this silently once made a dead write look like a live row.
      writeLog(`STATUS_FAILED inst=${token} ${String(error?.message ?? error).slice(0, 120)}`);
      return false;
    }
  };

  /* Registration is deliberately independent of a session start. The host creates a
   * mod host when a chat is opened, not when its first run begins, so an existing chat
   * must get its widget at factory time. A surface that is not subscribed yet answers
   * false; watchSurface() retries until it lands instead of waiting for onSessionStart. */
  const registerSurfaces = (): boolean => {
    if (surfacesRegistered) return true;
    if (!capabilities().surface) return false;
    try {
      cmd.ui.widget({
        placement: "above-editor",
        isFullWidth: true,
        render: renderWidget,
      });
      cmd.ui.pane({
        id: "quota",
        title: "CCQ · 额度与用量",
        render: renderPane,
      });
      if (typeof cmd.addCommand === "function") {
        cmd.addCommand({
          name: "ccq",
          description: "打开 CCQ 额度与用量详情",
          handler: () => {
            cmd.ui.openPane("quota");
          },
        });
      }
      surfacesRegistered = true;
      surfaceOk = true;
      return true;
    } catch (error: any) {
      // uiTick retries this every second, so an API that keeps throwing must not fill
      // the log: one line per minute is enough to name the failure.
      const now = Date.now();
      if (now - surfaceFailAt >= 60_000) {
        surfaceFailAt = now;
        writeLog(`SURFACE_FAILED inst=${token} ${String(error?.message ?? error).slice(0, 160)}`);
      }
      return false;
    }
  };

  /* M-4: per-request telemetry, and the only writer this machine has for duration_ms.
   *
   * cmd.on is session-scoped and the host disposes it on every rebind, so this is
   * registered at the factory and again on every session start. Without the rebind a
   * long-lived host reports the first chat's calls and goes silent for the rest of the
   * process - the same shape as the status-row mistake this project already recorded.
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

  const requeueUsage = (batch: any[]): void => {
    for (const row of batch) usageQueue.push(row);
    usage.failures += 1;
    if (usage.failures === 1 || usage.failures % 20 === 0) {
      writeLog(`USAGE_POST_FAILED inst=${token} failures=${usage.failures} queued=${usageQueue.length}`);
    }
    if (usageQueue.length > USAGE_QUEUE_MAX) {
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
      // The body is read for one thing only: the service's reason for declining. A
      // refusal by policy is not a blip, and re-queueing it would retry for the life of
      // the session.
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
    // An unpaired end - a nested subagent overwrote our stamp, or the mod host mounted
    // while a call was already in flight - reports no duration rather than somebody
    // else's. Absence leaves tokens_per_sec unpublished; a wrong denominator would
    // publish a wrong speed with a confident face.
    const gap =
      usagePendingStart && at >= usagePendingStart && at - usagePendingStart <= USAGE_REQUEST_MAX_MS
        ? at - usagePendingStart
        : 0;
    usagePendingStart = 0;
    if (!usage.shape) {
      // Key names and types only, never values (D-5). This line is the difference
      // between "the harness fields we read are right" and a silent zero forever.
      usage.shape = Object.keys(used).map((key: string) => `${key}:${typeof used[key]}`).join(",") || "none";
      writeLog(`USAGE_SHAPE inst=${token} keys=${usage.shape}`);
    }
    if (input + output <= 0) return; // a call that moved no tokens measures nothing
    usageSeq += 1;
    usageQueue.push({
      // Stable per mount: the store deduplicates on id, so a retried POST cannot count
      // the same call twice.
      id: `${token}-${usageSeq}`,
      model: String((event && event.model) || (typeof cmd.getModel === "function" ? cmd.getModel() : "") || ""),
      tokens_in: input,
      tokens_out: output,
      cost_total: Number.isFinite(cost) && cost > 0 ? cost : 0,
      duration_ms: gap,
      created_ms: at,
      session: sessionId,
    });
    void flushUsage().catch(() => {});
  };

  let usageDisposables: any[] = [];
  const bindUsage = (): void => {
    for (const disposable of usageDisposables) {
      try {
        disposable?.dispose?.();
      } catch {
        // Already disposed by the host on rebind; disposal is idempotent by contract.
      }
    }
    usageDisposables = [];
    usagePendingStart = 0;
    if (!USAGE_REPORTING || typeof cmd.on !== "function") return;
    try {
      usageDisposables = [
        cmd.on("run_start", (event: any) => {
          const id = String((event && event.sessionId) || "");
          if (id) {
            sessionId = id;
            claimFocus();
          }
          if (!usage.bound && id) {
            usage.bound = true;
            writeLog(`USAGE_BOUND inst=${token} session=set`);
          }
        }),
        cmd.on("model_request_start", () => {
          usagePendingStart = Date.now();
        }),
        cmd.on("model_request_end", recordUsage),
      ];
    } catch (error: any) {
      writeLog(`USAGE_HOOK_FAILED inst=${token} ${String(error?.message ?? error).slice(0, 120)}`);
    }
  };

  /* `carrier` is what separates a claim from a corpse in the same file: a record left
   * by a mod that stopped must not make another process stand down. In native mode
   * `injected` means "the widget surface registered", not "a page was written". */
  const stampBody = (patch: Record<string, unknown>): string =>
    JSON.stringify(
      {
        pid: process.pid,
        token,
        at: Date.now(),
        version,
        native: true,
        surface: "native",
        carrier: holding,
        injected: surfaceOk,
        rows: usage.rows,
        ...patch,
      },
      null,
      2,
    );

  const heartbeat = (patch: Record<string, unknown>): void => {
    try {
      fs.mkdirSync(runtime, { recursive: true });
      const temp = `${lockPath}.${process.pid}.tmp`;
      fs.writeFileSync(temp, stampBody(patch));
      fs.renameSync(temp, lockPath);
    } catch (error: any) {
      writeLog(`LOCK-FAILED ${String(error?.message ?? error)}`);
    }
  };

  /* The per-poll stamp goes through the async path: a synchronous write measured 1.8 s
   * once on the user's machine, and that is 1.8 s of the host's main thread. Only the
   * writes that must be durable before something else acts - the claim, the hand-back -
   * stay synchronous. One write in flight, newest state wins. */
  let pending: Record<string, unknown> | null = null;
  let stamping = false;

  const stamp = (patch: Record<string, unknown>): void => {
    pending = patch;
    void drain();
  };

  const drain = async (): Promise<void> => {
    if (stamping) return;
    stamping = true;
    try {
      while (pending) {
        const patch = pending;
        pending = null;
        const temp = `${lockPath}.${process.pid}.${Date.now()}.tmp`;
        try {
          await fs.promises.mkdir(runtime, { recursive: true });
          await fs.promises.writeFile(temp, stampBody(patch));
          await fs.promises.rename(temp, lockPath);
        } catch (error: any) {
          writeLog(`LOCK-FAILED ${String(error?.message ?? error).slice(0, 160)}`);
          try {
            await fs.promises.rm(temp, { force: true });
          } catch {
            // The next stamp writes its own file.
          }
        }
      }
    } finally {
      stamping = false;
    }
  };

  /* Liveness is judged by the stamp alone. A pid probe would need process.kill(pid, 0),
   * and on Windows that terminates the target instead of merely asking whether it
   * exists. */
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
    const age = Date.now() - at;
    return age >= 0 && age <= CARRIER_STALE_MS;
  };

  const claimCarrier = (): string => {
    const held = heldBy();
    if (held?.carrier && held.token !== token && fresh(held.at)) {
      return `pid ${held.pid} 的认领仍新鲜（${Math.round((Date.now() - held.at) / 1000)}s 前）`;
    }
    holding = true;
    heartbeat({ push: false });
    const back = heldBy();
    if (!back || back.token !== token) {
      holding = false;
      return back ? `认领被 pid ${back.pid} 抢先` : "认领后读不回自己的锁";
    }
    return "";
  };

  const releaseClaim = (): void => {
    if (!holding) return;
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

  const poll = async (): Promise<void> => {
    if (inFlight) return;
    inFlight = true;
    native.polledAt = Date.now();
    try {
      const reply = await fetch(`http://127.0.0.1:${SERVICE_PORT}/api/payload`, {
        cache: "no-store",
        signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
      });
      if (!reply.ok) throw new Error(`HTTP ${reply.status}`);
      const body = await reply.json();
      if (!isObject(body)) throw new Error("payload is not an object");
      native.body = body;
      native.at = Date.now();
      if (native.error) writeLog(`POLL-RECOVERED inst=${token}`);
      native.error = "";
      native.rev += 1;
      if (holding) stamp({ push: true });
    } catch (error: any) {
      const message = String(error?.message ?? error).slice(0, 120);
      if (!native.error) writeLog(`POLL-FAILED inst=${token} ${message}`);
      native.error = message;
      if (holding) stamp({ push: false });
    } finally {
      inFlight = false;
    }
  };

  const startPoller = (): void => {
    if (registry.pollerToken) return;
    registry.pollerToken = token;
    const busy = claimCarrier();
    writeLog(`POLLER inst=${token} carrier=${busy ? "busy" : "claimed"} v=${version}`);
    void poll();
    pollTimer = every(POLL_MS, () => void poll());
    // A process that could not claim at startup still retries: the holder may have
    // died without handing the stamp back, and --status would otherwise report a
    // corpse until the next app launch.
    claimTimer = every(CLAIM_RETRY_MS, () => {
      if (!holding && !claimCarrier()) {
        writeLog(`CLAIM-LATE inst=${token}`);
        stamp({ push: !native.error && !!native.body });
      }
    });
  };

  const stopPoller = (): void => {
    if (registry.pollerToken !== token) return;
    registry.pollerToken = null;
    try {
      pollTimer?.dispose?.();
    } catch {
      // Already disposed with the host.
    }
    try {
      claimTimer?.dispose?.();
    } catch {
      // Already disposed with the host.
    }
    pollTimer = null;
    claimTimer = null;
    releaseClaim();
  };

  const localSig = (): string => {
    const ctx = readCtx();
    const row = chat();
    return [
      sessionId,
      ctx?.tokens ?? "",
      ctx?.contextWindow ?? "",
      ctx?.percent ?? "",
      row?.cost ?? "",
      row?.tokens ?? "",
      row?.requests ?? "",
      row?.out ?? "",
      row?.active_ms ?? "",
    ].join("|");
  };

  const uiTick = (): void => {
    try {
      // The capability can flip between ticks. Retrying here is what makes a surface
      // that arrived after the factory appear without a second session start.
      registerSurfaces();
      if (
        registry.pollerToken &&
        registry.pollerToken !== token &&
        Date.now() - native.polledAt > POLLER_STALE_MS
      ) {
        writeLog(`POLLER-STALE inst=${token} old=${registry.pollerToken}`);
        registry.pollerToken = null;
      }
      if (!registry.pollerToken) startPoller();
      maybePostFocus();

      const signature = `${native.rev}|${native.error ? 1 : 0}|${localSig()}`;
      if (signature !== lastFrame) {
        lastFrame = signature;
        // state.set republishes this host's widget and pane; it is the documented
        // repaint seam, and it keeps the pane alive while it is open.
        cmd.state.set("ccq.frame", signature);
      }
      // Only remember a write that actually happened: the status capability can be
      // false on the first tick and true on the next, and a cached lastStatus would
      // suppress the very write that makes the row appear.
      const text = statusText();
      if (text !== lastStatus && setStatus(text)) {
        lastStatus = text;
      }
    } catch (error: any) {
      writeLog(`UI_TICK_FAILED inst=${token} ${String(error?.message ?? error).slice(0, 160)}`);
    }
  };

  const startUi = (): void => {
    if (ticker) {
      uiTick();
      return;
    }
    registerSurfaces();
    startPoller();
    ticker = every(UI_MS, uiTick);
    uiTick();
  };

  const stopSurfaceWatch = (): void => {
    try {
      surfaceTimer?.dispose?.();
    } catch {
      // Already disposed with the host.
    }
    surfaceTimer = null;
    surfaceTries = 0;
  };

  /* A host that never subscribes a surface is headless. Polling there would be waste,
   * so only the cheap capability getter runs on this bounded clock; if it flips, the
   * normal UI/poller clocks start. The bound keeps a CLI process from carrying a timer
   * for its whole life. */
  const watchSurface = (): void => {
    if (ticker || surfaceTimer) return;
    surfaceTries = 0;
    surfaceTimer = every(SURFACE_RETRY_MS, () => {
      if (interactive()) {
        writeLog(`SURFACE-LATE inst=${token} tries=${surfaceTries}`);
        stopSurfaceWatch();
        startUi();
        return;
      }
      surfaceTries += 1;
      if (surfaceTries >= SURFACE_RETRY_LIMIT) {
        stopSurfaceWatch();
        writeLog(`HEADLESS inst=${token} v=${version}`);
      }
    });
  };

  cmd.hooks({
    onSessionStart: (info: any) => {
      const id = String(info?.sessionId || "");
      if (id) {
        sessionId = id;
        claimFocus();
      }
      bindUsage();
      // The host clears every status segment when it rebinds; without this write the
      // new chat's row is blank until the next data change.
      lastStatus = "";
      lastFrame = "";
      registerSurfaces();
      // A host that answered false at mount can answer true by the time the session is
      // bound: capabilities are getters, and the surface subscription lands after the
      // factory. Starting the clocks here is what makes that first true stick.
      if (interactive()) {
        startUi();
      } else {
        setStatus(statusText());
        watchSurface();
      }
      writeLog(`SESSION inst=${token} source=${String(info?.source || "?")} has_id=${id ? "yes" : "no"}`);
    },
    onSessionEnd: ({ reason }: any) => {
      // `replaced` is a chat switch on a live host: the carrier must keep polling, and the
      // new chat's session start claims the HUD. Any other end means this chat is gone.
      if (reason !== "replaced") releaseFocus();
      if (reason === "reload" || reason === "shutdown") {
        stopSurfaceWatch();
        stopPoller();
      }
    },
  });

  bindUsage();
  registerSurfaces();
  {
    const text = statusText();
    if (setStatus(text)) lastStatus = text;
  }

  if (interactive()) {
    startUi();
  } else {
    watchSurface();
  }

  writeLog(
    `LOAD native mod=${cmd.name} v=${version} inst=${token} surface=${surfaceOk ? "native" : "none"} factory_ms=${Date.now() - openedAt}`,
  );

  try {
    process.once?.("exit", releaseClaim);
  } catch {
    // A host that will not take the hook still releases on session end.
  }
}