"""Behaviour tests for the panel's HTTP client.

``app/web/app.js`` only runs with a full dashboard DOM. The client itself is
self-contained, so the driver evaluates the source up to ``init()`` and replaces
``fetch`` with fixtures. A malformed 2xx body must reject instead of becoming an
empty success, and every read must settle even when the service never answers.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

PANEL_APP = Path(__file__).resolve().parent.parent / "app" / "web" / "app.js"

NODE_DRIVER = r"""
const fs = require("fs");
const vm = require("vm");
const http = require("http");
const source = fs.readFileSync(process.argv[2], "utf8");
// The whole file is safe to evaluate: the only top-level side effect is registering
// DOMContentLoaded, and that listener is a no-op in this context.

const results = [];
function check(name, condition, detail) {
  results.push({ name, ok: Boolean(condition), detail: String(detail === undefined ? "" : detail) });
}

let fetchImpl = async () => reply(200, "{}");
const reply = (status, text) => ({
  ok: status >= 200 && status < 300,
  status,
  text: async () => text,
  json: async () => JSON.parse(text),
});

const context = {
  console, setTimeout, clearTimeout, AbortSignal, URLSearchParams,
  encodeURIComponent, decodeURIComponent, Promise, Date, Math, JSON, Number,
  String, Object, Array, Boolean, RegExp, Error, TypeError, isFinite: Number.isFinite,
  document: {
    getElementById: () => null, addEventListener() {}, querySelectorAll: () => [],
    querySelector: () => null,
    documentElement: { dataset: {}, style: {}, setAttribute() {} },
  },
  window: {
    setTimeout, clearTimeout, addEventListener() {},
    matchMedia: () => ({ matches: false, addEventListener() {} }),
  },
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  navigator: { language: "zh-CN" },
  fetch: (...args) => fetchImpl(...args),
};
context.globalThis = context;
vm.createContext(context);
vm.runInContext(source, context, { filename: "app.js" });
if (typeof context.api !== "function") {
  console.log("FAIL api() was not defined");
  process.exit(1);
}

(async () => {
  let seen = null;

  fetchImpl = async (_path, init) => {
    seen = init;
    return reply(200, '{"ok":true,"value":1}');
  };
  const good = await context.api("/api/live");
  check("a valid JSON reply resolves", good && good.value === 1, JSON.stringify(good));
  check("a read carries a timeout signal", Boolean(seen && seen.signal), String(seen && seen.signal));

  seen = null;
  fetchImpl = async (_path, init) => {
    seen = init;
    return reply(200, "{}");
  };
  await context.api("/api/quit", { method: "POST", body: "{}" });
  check("a mutation keeps no default timeout", !(seen && seen.signal), String(seen && seen.signal));

  let message = "";
  fetchImpl = async () => reply(200, "{broken");
  try {
    await context.api("/api/live");
  } catch (error) {
    message = error.message;
  }
  check("malformed 2xx JSON rejects", /无法解析/.test(message), message);

  message = "";
  fetchImpl = async () => reply(200, "");
  try {
    await context.api("/api/live");
  } catch (error) {
    message = error.message;
  }
  check("an empty 2xx body rejects", /无法解析/.test(message), message);

  message = "";
  fetchImpl = async () => reply(503, '{"ok":false,"error":"down"}');
  try {
    await context.api("/api/live");
  } catch (error) {
    message = error.message;
  }
  check("a service error keeps its message", message === "down", message);

  fetchImpl = async () => reply(200, '{"ok":false,"state":"stopped"}');
  const stopped = await context.api("/api/opencode", { allowNotOk: true });
  check("an opt-in read renders an ok:false state", stopped.state === "stopped",
    JSON.stringify(stopped));

  message = "";
  try {
    await context.api("/api/opencode");
  } catch (error) {
    message = error.message;
  }
  check("ok:false still rejects by default", /请求失败/.test(message), message);

  fetchImpl = (_path, init) => new Promise((_resolve, reject) => {
    const signal = init && init.signal;
    if (!signal) return;
    const fail = () => reject(signal.reason);
    if (signal.aborted) fail(); else signal.addEventListener("abort", fail, { once: true });
  });
  message = "";
  try {
    await Promise.race([
      context.api("/api/live", { timeoutMs: 25 }),
      new Promise((_resolve, reject) => setTimeout(() => reject(new Error("stalled")), 1000)),
    ]);
  } catch (error) {
    message = error.message;
  }
  check("an explicit timeout settles with a local message", message === "本地服务响应超时", message);

  const controller = new AbortController();
  seen = null;
  fetchImpl = async (_path, init) => {
    seen = init;
    return reply(200, "{}");
  };
  await context.api("/api/live", { signal: controller.signal });
  check("a caller signal is preserved", seen && seen.signal === controller.signal,
    String(seen && seen.signal));

  context.applyThemeMode("dark", { persist: false });
  check("a manual mode paints the dark theme", context.document.documentElement.dataset.theme === "dark",
    context.document.documentElement.dataset.theme);
  check("a manual mode is remembered on the root", context.document.documentElement.dataset.themeMode === "dark",
    context.document.documentElement.dataset.themeMode);
  context.applyThemeMode("system", { persist: false });
  check("system mode follows a light host", context.document.documentElement.dataset.theme === "light",
    context.document.documentElement.dataset.theme);
  context.window.matchMedia = () => ({ matches: true, addEventListener() {} });
  context.applyThemeMode("system", { persist: false });
  check("system mode follows a dark host", context.document.documentElement.dataset.theme === "dark",
    context.document.documentElement.dataset.theme);

  const server = http.createServer((request, response) => {
    const send = (status, body) => {
      response.writeHead(status, { "Content-Type": "application/json" });
      response.end(body);
    };
    if (request.url === "/broken") send(200, "{broken");
    else if (request.url === "/empty") send(200, "");
    else if (request.url === "/slow") {
      response.writeHead(200, { "Content-Type": "application/json" });
      response.write('{"ok":');
      return;
    } else if (request.url === "/hang") return;
    else send(200, '{"ok":true,"value":1}');
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const base = `http://127.0.0.1:${server.address().port}`;
  fetchImpl = (...args) => globalThis.fetch(...args);
  try {
    const real = await context.api(`${base}/valid`);
    check("a real HTTP reply resolves", real && real.value === 1, JSON.stringify(real));

    message = "";
    try { await context.api(`${base}/broken`); } catch (error) { message = error.message; }
    check("a real HTTP malformed body rejects", /无法解析/.test(message), message);

    message = "";
    try { await context.api(`${base}/hang`, { timeoutMs: 50 }); } catch (error) { message = error.message; }
    check("a real HTTP stalled read times out", message === "本地服务响应超时", message);

    message = "";
    try { await context.api(`${base}/slow`, { timeoutMs: 50 }); } catch (error) { message = error.message; }
    check("a real HTTP stalled body times out", message === "本地服务响应超时", message);
  } finally {
    await new Promise((resolve) => { server.close(resolve); server.closeAllConnections(); });
  }

  for (const entry of results) {
    console.log(`${entry.ok ? "PASS" : "FAIL"}  ${entry.name}${entry.ok ? "" : `  -> ${entry.detail}`}`);
  }
  const failed = results.filter((entry) => !entry.ok);
  console.log(failed.length ? `${failed.length} FAILED` : "ALL PASSED");
  process.exitCode = failed.length ? 1 : 0;
})().catch((error) => {
  console.log(`FAIL driver crashed: ${error && error.stack ? error.stack : error}`);
  process.exit(1);
});
"""


def node_available() -> bool:
    return shutil.which("node") is not None


@unittest.skipUnless(node_available(), "node is not installed")
class PanelApiTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.driver = Path(self._tmp.name) / "driver.js"
        self.driver.write_text(NODE_DRIVER, encoding="utf-8")

    def test_requests_settle_on_every_path(self) -> None:
        result = subprocess.run(
            ["node", str(self.driver), str(PANEL_APP)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        output = (result.stdout or "") + (result.stderr or "")
        self.assertEqual(result.returncode, 0, f"node driver failed:\n{output}")
        self.assertIn("ALL PASSED", output)


if __name__ == "__main__":
    unittest.main()
