"""Ask a live Command Code page for the *shape* of its bridge, and store only that.

This is what ``entry.py --probe`` used to do over the host's debugging port. The port
leg is gone from the product, so the probe lives here as a research tool: run it once
after a host update, before believing any field name written in ``docs/DESIGN.md``.

Needs the host started by hand with ``--remote-debugging-port`` (nothing in this repo
does that any more). Key names and types travel; no value does, because the same objects
carry the account name, e-mail and an avatar as base64.

    python tools/probe_host_bridge.py
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.watchdog import runtime_dir  # noqa: E402
from host_cdp import (  # noqa: E402
    CdpConnection,
    InjectError,
    commandcode_profile_dir,
    devtools_port,
    discover_targets,
)

PROBE_NAME = "probe.json"
MAX_PROBE_BYTES = 262_144
ACCOUNT_HASH = re.compile(r"^[0-9a-f]{12}$")

PROBE_EXPRESSION = """
(async () => {
  const PLAIN_KEY = /^[a-zA-Z][a-zA-Z0-9]{0,24}$/;
  const shape = (value, depth) => {
    if (value === null) return 'null';
    if (value === undefined) return 'undefined';
    if (Array.isArray(value)) {
      return {__array__: value.length, __item: value.length ? shape(value[0], depth + 1) : 'empty'};
    }
    const type = typeof value;
    if (type !== 'object') return type;
    if (depth >= 3) return 'object';
    const names = Object.keys(value);
    // The host keys some maps by thread ID, so a key name can itself be an
    // identifier. Anything that is not a plain field name is collapsed to a
    // count and a value type rather than written out.
    if (names.length > 20 || names.some((k) => !PLAIN_KEY.test(k))) {
      return {__map__: names.length, __value__: names.length ? shape(value[names[0]], depth + 1) : 'empty'};
    }
    const out = {};
    for (const key of names) out[key] = shape(value[key], depth + 1);
    return out;
  };
  const api = window.electronAPI;
  if (!api) return {ok: false, reason: 'no-electronAPI'};
  // Every bridge call answers an envelope, not the payload: accountOverview
  // resolves {success, overview} and getAppState resolves {success, state}.
  // Reading the envelope as if it were the payload yields undefined fields and
  // a readout that silently never appears, so unwrap before anything else.
  const NAMED = {accountOverview: 'overview', getAppState: 'state', sessionStats: 'stats',
    sessionContextBreakdown: 'breakdown'};
  const unwrap = (name, raw) => {
    if (!raw || typeof raw !== 'object') return raw;
    if (!Object.prototype.hasOwnProperty.call(raw, 'success')) return raw;
    const named = NAMED[name];
    if (named && raw[named] !== undefined) return raw[named];
    const rest = Object.keys(raw).filter((k) => k !== 'success' && !/error/i.test(k));
    return rest.length === 1 ? raw[rest[0]] : raw;
  };
  const out = {ok: true, methods: {}, envelopes: {}, shapes: {}};
  for (const name of ['accountOverview', 'getAppState', 'sessionStats', 'sessionContextBreakdown']) {
    out.methods[name] = typeof api[name];
  }
  let overview = null;
  let state = null;
  let threadId = null;
  try {
    const raw = await api.accountOverview();
    out.envelopes.accountOverview = Object.keys(Object(raw)).sort().join(',');
    overview = unwrap('accountOverview', raw);
    out.shapes.accountOverview = shape(overview, 0);
  } catch (error) { out.shapes.accountOverview = 'error'; }
  try {
    const raw = await api.getAppState();
    out.envelopes.getAppState = Object.keys(Object(raw)).sort().join(',');
    state = unwrap('getAppState', raw);
    out.shapes.getAppState = shape(state, 0);
    threadId = state && state.activeThreadId;
  } catch (error) { out.shapes.getAppState = 'error'; }
  if (typeof threadId === 'string' && threadId) {
    for (const name of ['sessionStats', 'sessionContextBreakdown']) {
      try {
        const raw = await api[name](threadId);
        out.envelopes[name] = Object.keys(Object(raw)).sort().join(',');
        out.shapes[name] = shape(unwrap(name, raw), 0);
      } catch (error) { out.shapes[name] = 'error'; }
    }
  } else {
    out.shapes.sessionStats = 'no-active-thread';
  }
  const user = overview && overview.user;
  const raw = user && (user.id || user.userId);
  const identity = (typeof raw === 'string' || typeof raw === 'number')
    ? String(raw)
    : (typeof (overview && overview.identity) === 'string' ? overview.identity : '');
  if (!identity || !globalThis.crypto || !crypto.subtle) {
    return Object.assign(out, {ok: false, reason: 'no-account-identity'});
  }
  const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(identity));
  out.accountHash = Array.from(new Uint8Array(bytes)).map((b) => b.toString(16).padStart(2, '0')).join('').slice(0, 12);
  return out;
})()
"""


def _write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, sort_keys=True)
        os.replace(temp_name, path)
    except OSError:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def probe_host(
    *,
    profile: Path | None = None,
    port: int | None = None,
    timeout: float = 20.0,
    now: Callable[[], float] = time.time,
) -> dict[str, Any]:
    profile = profile or commandcode_profile_dir()
    found = port if port else devtools_port(profile)
    if not found:
        return {"ok": False, "reason": "no-debug-port"}
    try:
        targets = discover_targets(found)
    except InjectError as exc:
        return {"ok": False, "reason": str(exc)}
    last = ""
    for target in targets:
        try:
            connection = CdpConnection(target.ws_url, timeout=timeout)
            try:
                reply = connection.call(
                    "Runtime.evaluate",
                    {
                        "expression": PROBE_EXPRESSION,
                        "awaitPromise": True,
                        "returnByValue": True,
                    },
                )
            finally:
                connection.close()
        except InjectError as exc:
            last = str(exc)
            continue
        value = (reply or {}).get("result", {}).get("value")
        if not isinstance(value, dict):
            last = "探针没有返回对象"
            continue
        digest = str(value.get("accountHash") or "")
        diagnostics = {
            "methods": value.get("methods"),
            "envelopes": value.get("envelopes"),
            "shapes": value.get("shapes"),
        }
        if not ACCOUNT_HASH.match(digest):
            # Key names and types are the point of the probe, so a failed identity
            # check must not throw away the very structure being diagnosed.
            return {"ok": False, "reason": str(value.get("reason") or "no-account-identity"), **diagnostics}
        payload = {"captured_at": round(now(), 3), **diagnostics}
        body = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        if len(body.encode("utf-8")) > MAX_PROBE_BYTES:
            return {"ok": False, "reason": "probe-too-large"}
        path = runtime_dir() / digest / PROBE_NAME
        _write(path, payload)
        return {"ok": True, "path": str(path), **diagnostics}
    return {"ok": False, "reason": last or "no-page"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=None, help="调试端口；默认读宿主的 DevToolsActivePort")
    args = parser.parse_args()
    result = probe_host(port=args.port)
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
