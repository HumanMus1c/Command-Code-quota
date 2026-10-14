// Command Code Quota 载体 mod（M-1：只做心跳与选主，注入在 M-2 才接入）。
// 由宿主自己从 ~/.commandcode/mods/ccq-gauge/ 加载，跑在 Electron 主进程里。
import type { ModApi } from "@commandcode/harness";

declare const process: any;
declare const globalThis: any;

const MOD_LABEL = "CCQ";
const LOCK_STALE_MS = 10 * 60 * 1000;
const LOG_LIMIT_BYTES = 256 * 1024;

function dirOfHere(): string {
  return new URL(".", import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1");
}

export default async function (cmd: ModApi): Promise<void> {
  const fs = await import("node:fs");
  const path = await import("node:path");
  const os = await import("node:os");
  const crypto = await import("node:crypto");

  const here = dirOfHere();
  const runtime = path.join(process.env.LOCALAPPDATA || path.join(os.homedir(), ".local", "share"), "CommandCodeQuota");
  const logPath = path.join(runtime, "mod.log");
  const lockPath = path.join(runtime, "mod.lock");

  const stamp = (): string => {
    try {
      const manifest = JSON.parse(fs.readFileSync(path.join(here, "manifest.json"), "utf8"));
      return String(manifest.widget_version || "?");
    } catch {
      return "?";
    }
  };

  const writeLog = (line: string): void => {
    try {
      // Bounded on purpose: this file is written from inside the user's own host
      // process, so an unbounded log is a leak charged to them.
      const size = fs.existsSync(logPath) ? fs.statSync(logPath).size : 0;
      const body = size > LOG_LIMIT_BYTES ? `--- truncated ${new Date().toISOString()} ---\n` : "";
      fs.mkdirSync(runtime, { recursive: true });
      fs.appendFileSync(logPath, `${body}[${new Date().toISOString()}] ${line}\n`);
    } catch {
      // A log we cannot write must never take the host down with it.
    }
  };

  try {
    fs.mkdirSync(runtime, { recursive: true });
  } catch {
    // fall through: the lock and log each guard themselves
  }

  const registry = (globalThis.__ccqGauge ??= { instances: 0, leaderToken: null });
  registry.instances += 1;
  const token = `${process.pid}#${registry.instances}`;
  const version = stamp();

  let inProcessLeader = false;
  if (!registry.leaderToken) {
    registry.leaderToken = token;
    inProcessLeader = true;
  }

  let fileLeader = false;
  try {
    const now = Date.now();
    if (fs.existsSync(lockPath)) {
      const held = JSON.parse(fs.readFileSync(lockPath, "utf8"));
      const fresh = typeof held?.at === "number" && now - held.at < LOCK_STALE_MS && held?.pid === process.pid;
      if (!fresh) {
        fileLeader = true;
      }
    } else {
      fileLeader = true;
    }
    if (fileLeader) {
      fs.writeFileSync(lockPath, JSON.stringify({ token, pid: process.pid, at: now, version }, null, 2));
    }
  } catch (error: any) {
    writeLog(`lock-error ${String(error?.message ?? error)}`);
  }

  let payload = "missing";
  try {
    const bytes = fs.readFileSync(path.join(here, "payload.js"));
    payload = `${bytes.length}B sha256:${crypto.createHash("sha256").update(bytes).digest("hex").slice(0, 12)}`;
  } catch (error: any) {
    writeLog(`payload-unreadable ${String(error?.message ?? error)}`);
  }

  writeLog(
    `LOAD mod=${cmd.name} v=${version} inst=${token} inproc_leader=${inProcessLeader} ` +
      `file_leader=${fileLeader} payload=${payload} cwd=${cmd.cwd}`,
  );

  // One segment per mod name and last write wins, so only the leader may speak -
  // otherwise every new chat rewrites the row with its own instance number.
  if (inProcessLeader) {
    try {
      cmd.ui.setStatus(`${MOD_LABEL} v${version} · mod 已加载`);
    } catch (error: any) {
      writeLog(`status-failed ${String(error?.message ?? error)}`);
    }
  }
}
