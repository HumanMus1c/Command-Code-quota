"""Drive the injected readout in a real headless browser and assert what the
hand-written DOM shim cannot: that an unchanged poll touches nothing.

The fixture (app/web/widget-preview.html) mirrors the live host's composer
geometry and answers the bridge with an envelope. Serving app/web over plain
static HTTP means /api/live 404s, so the readout runs only on the mocked
electronAPI and its data is constant by construction - any DOM mutation the
observer records is therefore ghosting, not an update.

Usage:  python tools/check_widget.py
Exit code is non-zero when any assertion fails.
"""

from __future__ import annotations

import http.server
import json
import os
import re
import shutil
import socketserver
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

# The DevTools client lives with the rigs now: the product stopped attaching to a
# debugging port when the CDP leg was retired (docs/DESIGN.md §11).
from host_cdp import CdpConnection, InjectError  # noqa: E402

BROWSERS = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
)
POLL_MS = 2500
OBSERVE_SECONDS = 8.0


def start_static_server(directory: Path) -> tuple[socketserver.TCPServer, int]:
    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(directory), **kwargs)

        def log_message(self, *_args) -> None:
            pass  # keep the report readable

    server = socketserver.TCPServer(("127.0.0.1", 0), Handler)
    return server, server.server_address[1]


def launch_browser(executable: str, profile: Path, window_size: str = "") -> tuple[int, subprocess.Popen]:
    extra = [f"--window-size={window_size}"] if window_size else []
    process = subprocess.Popen(  # noqa: S603 - fixed allow-list of browser paths below
        [
            executable,
            "--headless=new",
            "--remote-debugging-port=0",
            "--remote-debugging-address=127.0.0.1",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--disable-gpu",
            # A persistent profile that crashed makes Chromium relaunch itself with
            # --restore-last-session --restart, so one leaked browser multiplies under
            # memory pressure instead of dying. Refuse the bubble and the restore it drives.
            "--disable-session-crashed-bubble",
            "--hide-crash-restore-bubble",
            *extra,
            "about:blank",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        port_file = profile / "DevToolsActivePort"
        deadline = time.time() + 25
        while time.time() < deadline:
            if port_file.exists():
                head = port_file.read_text(encoding="utf-8", errors="replace").splitlines()
                if head and head[0].strip().isdigit():
                    return int(head[0].strip()), process
            time.sleep(0.2)
        raise RuntimeError("headless browser never wrote DevToolsActivePort")
    except BaseException:
        # A browser that never reported a port is still a browser, and this call site
        # is the only one holding its handle. Without this it becomes an orphan.
        shutdown_browser(None, process, profile)
        raise


def shutdown_browser(
    connection: CdpConnection | None,
    process: subprocess.Popen | None,
    profile: Path,
) -> None:
    """Close the harness browser, then delete the profile it locks.

    terminate() reaps only the root process: renderers, utility processes and the
    crashpad handler get re-parented and keep holding memory - that is how 61 leaked
    browsers became 477 processes. So ask the browser to close itself, let it exit,
    and only fall back to killing the whole tree when it does not.
    """
    if connection is not None:
        try:
            connection.call("Browser.close")
        except Exception:  # noqa: BLE001 - the socket dies with the browser, which is the goal
            pass
        connection.close()
    if process is not None:
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            subprocess.run(  # noqa: S603 - literal tool, killing a tree we spawned
                ["taskkill", "/T", "/F", "/PID", str(process.pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=20,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
    # Windows keeps the directory locked briefly after the last handle closes.
    for _ in range(10):
        shutil.rmtree(profile, ignore_errors=True)
        if not profile.exists():
            return
        time.sleep(0.3)
    print(f"WARN  harness profile survived cleanup: {profile}", file=sys.stderr)


HARNESS_PREFIXES = ("ccq-widget-harness-", "ccq-height-trace-")
# The brand was GOAT Gauge before 2026-10-14: machines that already carry those
# profiles must still be swept, or the rename silently un-arms the guard that keeps
# a hard-killed run from accumulating browsers.
LEGACY_HARNESS_PREFIXES = ("goat-widget-harness-", "goat-height-trace-")
SWEEP_GLOBS = ("ccq-*", "goat-*")
STALE_AFTER_SECONDS = 6 * 3600


def browser_holds_profile(profile: Path) -> bool:
    """True while some browser still answers on the port this profile recorded."""
    try:
        head = (profile / "DevToolsActivePort").read_text(encoding="utf-8", errors="replace").splitlines()
        port = int(head[0].strip())
    except (OSError, ValueError, IndexError):
        return False
    import urllib.request

    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/json/version", timeout=0.4) as response:
            return "Browser" in json.loads(response.read().decode("utf-8", errors="replace"))
    except Exception:  # noqa: BLE001 - nothing answering means the profile belongs to nobody again
        return False


def prune_stale_profiles() -> int:
    """Delete this harness's own leftovers, so a hard kill cannot accumulate them.

    A run stopped with SIGKILL never reaches its `finally`, and every abandoned
    profile is hundreds of megabytes on disk plus a browser tree in memory. Only
    our own prefixes are touched, only after STALE_AFTER_SECONDS without a write,
    and only when nothing still serves the port recorded inside.
    """
    temp_root = Path(tempfile.gettempdir())
    quiet_since = time.time() - STALE_AFTER_SECONDS
    prefixes = HARNESS_PREFIXES + LEGACY_HARNESS_PREFIXES
    candidates = sorted(
        path for pattern in SWEEP_GLOBS for path in temp_root.glob(pattern)
    )
    removed = 0
    for candidate in candidates:
        if not candidate.name.startswith(prefixes) or not candidate.is_dir():
            continue
        try:
            if candidate.stat().st_mtime > quiet_since:
                continue
        except OSError:
            continue
        if browser_holds_profile(candidate):
            continue
        shutil.rmtree(candidate, ignore_errors=True)
        if not candidate.exists():
            removed += 1
    return removed


def page_target(port: int) -> dict:
    import urllib.request

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(f"http://127.0.0.1:{port}/json/list", timeout=5) as response:
        rows = json.loads(response.read().decode("utf-8", errors="replace"))
    for row in rows:
        if row.get("type") == "page" and row.get("webSocketDebuggerUrl", "").startswith("ws://127.0.0.1"):
            return row
    raise RuntimeError("no loopback page target")


def structural(record: dict) -> int:
    """Writes that can move or rebuild the board.

    The status dot's title/aria-label carries the data age and changes between polls
    by design, so it is bucketed separately instead of being counted as churn.
    """
    return sum(int(record.get(key, 0) or 0) for key in ("text", "style", "child", "attr"))


class Harness:
    def __init__(self, connection: CdpConnection) -> None:
        self.connection = connection
        self._id = 0

    def evaluate(self, expression: str, *, await_promise: bool = False):
        self._id += 1
        reply = self.connection.call(
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": await_promise,
            },
        ) or {}
        # `exceptionDetails` is a sibling of `result`, not a field inside it: read
        # the wrong level and a throwing page expression comes back as a silent
        # None, which every caller then misreads as "the board is empty".
        details = reply.get("exceptionDetails") or (reply.get("result") or {}).get("exceptionDetails")
        if details:
            raise RuntimeError(f"page threw: {details}")
        result = reply.get("result", {})
        if (result.get("subtype") or "") == "error":
            raise RuntimeError(f"page threw: {result.get('className')} {result.get('description')}")
        return result.get("value")


ARM = """
(() => {
  const node = document.getElementById('command-code-quota-widget');
  if (!node) return 'not-mounted';
  const row = node.shadowRoot.getElementById('row');
  window.__seen = {count: 0, text: 0, style: 0, child: 0, attr: 0, age: 0, where: []};
  window.__obs && window.__obs.disconnect();
  window.__obs = new MutationObserver((records) => {
    for (const record of records) {
      window.__seen.count++;
      if (record.type === 'characterData') window.__seen.text++;
      else if (record.attributeName === 'style') window.__seen.style++;
      else if (record.type === 'childList') window.__seen.child++;
      else if (record.attributeName === 'title' || record.attributeName === 'aria-label') {
        // The status dot's tooltip carries the data age, so it moves between polls by
        // design (P-5). Counting it as churn would bury the writes that matter.
        window.__seen.age++;
      } else window.__seen.attr++;
      if (record.type === 'childList' && window.__seen.where.length < 6) {
        const at = record.target;
        window.__seen.where.push(`child:${at.nodeName}.${at.className || ''}`);
      } else if (record.type === 'attributes' && window.__seen.where.length < 6) {
        const at = record.target;
        window.__seen.where.push(`attr:${record.attributeName}@${at.nodeName}.${at.className || ''}`);
      } else if (record.type === 'characterData' && window.__seen.where.length < 6) {
        window.__seen.where.push(`text:${(record.target.nodeValue || '').slice(0, 12)}`);
      }
    }
  });
  window.__obs.observe(row, {childList: true, subtree: true, attributes: true, characterData: true});
  return 'armed';
})()
"""

READ = "JSON.stringify(window.__seen)"

VALUE = """
(() => {
  const row = document.getElementById('command-code-quota-widget').shadowRoot.getElementById('row');
  const five = row.querySelector('[data-metric=five]');
  return JSON.stringify({
    value: five ? (five.querySelector('em') || {}).textContent : null,
    width: five ? (((five.querySelector('.bar > i') || {}).style) || {}).width : null,
  });
})()
"""

TAG = """
(() => {
  const row = document.getElementById('command-code-quota-widget').shadowRoot.getElementById('row');
  [...row.children].forEach((child, index) => { child.__slot = index; });
  return row.children.length;
})()
"""

SURVIVED = """
(() => {
  const row = document.getElementById('command-code-quota-widget').shadowRoot.getElementById('row');
  return JSON.stringify([...row.children].map((child, index) => child.__slot === index));
})()
"""

COLORS = """
(() => {
  const row = document.getElementById('command-code-quota-widget').shadowRoot.getElementById('row');
  const dot = row.querySelector('.chip.dot i');
  const fill = row.querySelector('.bar > i');
  const clear = (value) => !value || value === 'rgba(0, 0, 0, 0)' || value === 'transparent';
  return JSON.stringify({
    dot: dot ? getComputedStyle(dot).backgroundColor : null,
    fill: fill ? getComputedStyle(fill).backgroundColor : null,
    dotClear: dot ? clear(getComputedStyle(dot).backgroundColor) : true,
    fillClear: fill ? clear(getComputedStyle(fill).backgroundColor) : true,
  });
})()
"""

CTX = """
(() => {
  const row = document.getElementById('command-code-quota-widget').shadowRoot.getElementById('row');
  const chip = row.querySelector('[data-metric=ctx]');
  if (!chip) return JSON.stringify({present: false});
  const bar = chip.querySelector('[role=progressbar]');
  return JSON.stringify({
    present: true,
    label: (chip.querySelector('b') || {}).textContent,
    value: (chip.querySelector('em') || {}).textContent,
    now: bar ? bar.getAttribute('aria-valuenow') : null,
    max: bar ? bar.getAttribute('aria-valuemax') : null,
  });
})()
"""

PROBE = "JSON.stringify(window.__ccqProbe())"

SHAPES = "JSON.stringify((window.__ccqProbe().shapeChanges || []).slice(0,2))"

CLIP = """
(() => {
  const node = document.getElementById('command-code-quota-widget');
  const row = node.shadowRoot.getElementById('row');
  const last = row.lastElementChild;
  const box = row.getBoundingClientRect();
  const tail = last ? last.getBoundingClientRect() : box;
  return JSON.stringify({
    layout: node.dataset.layout,
    tiers: ['full', 'wrapped', 'tall'].indexOf(node.dataset.layout) >= 0,
    metrics: row.querySelectorAll('.chip[data-metric]').length,
    rowRight: Math.round(box.right),
    lastRight: Math.round(tail.right),
    outside: Math.round(Math.max(tail.right - box.right, tail.bottom - box.bottom)),
  });
})()
"""

DOT_TITLE = """
(() => {
  const dot = document.getElementById('command-code-quota-widget')
    .shadowRoot.querySelector('.chip.dot');
  return dot ? dot.title : '';
})()
"""

# The action group (the gear, and 添加/取消/保存 in the editor) has to own the row's
# spare width. `gap` is the distance from its right edge to the row's content edge and
# `free` is what the auto margin ate on that same line - without the second number the
# assertion could only ever catch a row that was already full.
ALIGN_READ = """
(() => {
  const node = document.getElementById('command-code-quota-widget');
  const row = node.shadowRoot.getElementById('row');
  const style = getComputedStyle(row);
  const box = row.getBoundingClientRect();
  const tools = row.querySelector('[data-act="edit"]') || row.querySelector('.tools');
  if (!tools) return JSON.stringify({ error: 'no-action-group' });
  const mine = tools.getBoundingClientRect();
  const kids = [...row.children];
  let prevRight = box.left + (parseFloat(style.paddingLeft) || 0);
  for (const kid of kids.slice(0, kids.indexOf(tools))) {
    const b = kid.getBoundingClientRect();
    if (b.top < mine.bottom - 1 && b.bottom > mine.top + 1) {
      prevRight = Math.max(prevRight, b.right);
    }
  }
  return JSON.stringify({
    tier: node.dataset.layout,
    edit: node.dataset.edit,
    gap: Math.round((box.right - (parseFloat(style.paddingRight) || 0)) - mine.right),
    free: Math.round(mine.left - prevRight),
  });
})()
"""

# Push derived data in, then let it lapse: the chip that leaves the board is worth
# tens of pixels of re-flow, which is the height jitter that was reported.
PUSH_RATE = """((on) => JSON.stringify(window.__ccqUpdate({
  version: window.__ccqWidgetVersion,
  server_time: Date.now(),
  rates: on ? {tokens_per_sec: 40} : {},
  projections: on ? {five_hour: {burn_per_hour: 2.5, verdict: "after_reset"}} : {},
})))(%s)"""

# The readout cannot fetch (the host's CSP pins `connect-src 'self'`), so the transcript-side
# totals have to ride the push. This proves the whole route in a real browser: the lookup is
# keyed by this page's own thread id, the value on screen is the pushed one, and a neighbour's
# number sitting in the same map is never borrowed.
PUSH_SESSION = """(() => {
  window.__ccqUpdate({
    version: window.__ccqWidgetVersion,
    server_time: Date.now(),
    rates: {}, projections: {},
    conversations: {
      'fixture-thread': {tokens: 1234567890, requests: 12},
      'another-chat': {tokens: 999999999999, requests: 9},
    },
  });
  const cell = document.getElementById('command-code-quota-widget').shadowRoot
    .querySelector('[data-metric=session] em');
  return JSON.stringify({value: cell ? cell.textContent : null});
})()"""

# What the pushed row supports beyond a total: a cost, and a pace the carrier timed for this
# conversation alone. Asserted in a real browser because the host's own board was not
# available to measure against - the user's running instance holds the carrier claim, and an
# isolated instance correctly stands down from injecting rather than painting a second board.
PUSH_CHAT = """(() => {
  window.__ccqUpdate({
    version: window.__ccqWidgetVersion,
    server_time: Date.now(),
    rates: { tokens_per_sec: 61 }, projections: {},
    conversations: {
      'fixture-thread': {
        tokens: 18515, requests: 1, cache_read: 0, input: 18470,
        cost: 0.0731, out: 45, active_ms: 8316,
      },
    },
  });
  const row = document.getElementById('command-code-quota-widget').shadowRoot.getElementById('row');
  const read = (id) => {
    const cell = row.querySelector(`[data-metric=${id}]`);
    return cell ? { value: (cell.querySelector('em') || {}).textContent,
                    title: cell.getAttribute('title') || '' } : null;
  };
  return JSON.stringify({ cost: read('chatcost'), rate: read('rate'), requests: read('requests') });
})()"""

# The same route when this thread was never timed: the retained ledger fills the chip, and the
# tooltip has to name that it is not this conversation's number. There is no trailing window
# left to expire - a machine that was idle for an hour is not a machine that was never measured.
PUSH_LEDGER = """(() => {
  window.__ccqUpdate({
    version: window.__ccqWidgetVersion,
    server_time: Date.now(),
    rates: { tokens_per_sec: 61 }, projections: {},
    conversations: {},
  });
  const row = document.getElementById('command-code-quota-widget').shadowRoot.getElementById('row');
  const read = (id) => {
    const cell = row.querySelector(`[data-metric=${id}]`);
    return cell ? { value: (cell.querySelector('em') || {}).textContent,
                    title: cell.getAttribute('title') || '' } : null;
  };
  return JSON.stringify({ rate: read('rate'), requests: read('requests') });
})()"""

GEOMETRY = """
(() => {
  const row = document.getElementById('command-code-quota-widget').shadowRoot.getElementById('row');
  return JSON.stringify({
    height: row.clientHeight,
    board: [...row.querySelectorAll('.chip[data-metric]')].map((c) => c.dataset.metric).join('+'),
    idle: row.querySelectorAll('.chip.idle').length,
  });
})()
"""

# Narrow the composer column so the row is under real width pressure: the board
# must degrade presentation, and then leave it alone while the data holds still.
NARROW = """
(() => {
  const column = document.querySelector('.cc-composer-host');
  column.style.maxWidth = '230px';
  return column.style.maxWidth;
})()
"""

WIDEN = """
(() => {
  const column = document.querySelector('.cc-composer-host');
  column.style.maxWidth = '';
  return column.style.maxWidth || 'restored';
})()
"""

SHED = """
(() => {
  const node = document.getElementById('command-code-quota-widget');
  const row = node.shadowRoot.getElementById('row');
  const probe = window.__ccqProbe();
  return JSON.stringify({
    layout: node.dataset.layout,
    level: probe.shedLevel,
    shed: row.querySelectorAll('.cd.shed, .bar.shed').length,
    moves: probe.levelChanges,
    metrics: row.querySelectorAll('.chip[data-metric]').length,
  });
})()
"""

# Replace the fixture's mock with one whose numbers move by exactly one field,
# so a keyed/guarded renderer must rewrite only that chip.
MOVE_ONE = """
(() => {
  const base = window.__ccqProbe;
  const original = window.electronAPI.accountOverview;
  window.electronAPI.accountOverview = async () => {
    const reply = await original();
    reply.overview.windowLimits.fiveHour.used += 0.01;
    return reply;
  };
  return 'moved';
})()
"""

# The editor is driven with real PointerEvents, because every previous harness
# called the layout API directly and so never touched the path that broke: the
# chip under the pointer, the release outside the board, the neighbours' movement.
DRIVE = """
(() => {
  const node = document.getElementById('command-code-quota-widget');
  const row = node.shadowRoot.getElementById('row');
  window.__fires = [];
  window.__animateCalls = 0;
  if (!Element.prototype.__ccqAnimateProbe) {
    const original = Element.prototype.animate;
    Element.prototype.animate = function (...args) {
      window.__animateCalls += 1;
      return original.apply(this, args);
    };
    Element.prototype.__ccqAnimateProbe = true;
  }
  window.__drag = {
    tag(id) {
      const chip = row.querySelector('[data-metric="' + id + '"]');
      if (chip) chip.__moved = 1;
      return Boolean(chip);
    },
    center(id) {
      const chip = row.querySelector('[data-metric="' + id + '"]');
      if (!chip) return null;
      const box = chip.getBoundingClientRect();
      return [Math.round(box.left + box.width / 2), Math.round(box.top + box.height / 2)];
    },
    // The leading edge, not the centre: a pointer parked on a chip's middle sits
    // past its midpoint, so "drag onto the first chip" legitimately lands second.
    left(id) {
      const chip = row.querySelector('[data-metric="' + id + '"]');
      if (!chip) return null;
      const box = chip.getBoundingClientRect();
      return [Math.round(box.left + 2), Math.round(box.top + box.height / 2)];
    },
    fire(type, x, y, buttons) {
      const el = node.shadowRoot.elementFromPoint(x, y) || row;
      el.dispatchEvent(new PointerEvent(type, {
        bubbles: true, cancelable: true, composed: true, clientX: x, clientY: y,
        button: 0, buttons, pointerId: 42, isPrimary: true, pointerType: 'mouse',
      }));
      window.__fires.push(type + ':' + (el.dataset.metric || el.className || el.nodeName));
      return el.dataset.metric || el.nodeName;
    },
    snap() {
      const chips = [...row.querySelectorAll('.chip[data-metric]')];
      const held = row.querySelector('.chip.dragging');
      // A selection inside an open shadow root is not reliably visible to the
      // document's own Selection, so ask the shadow root directly.
      const inside = typeof node.shadowRoot.getSelection === 'function'
        ? node.shadowRoot.getSelection()
        : window.getSelection();
      return JSON.stringify({
        order: chips.map((c) => c.dataset.metric).join('+'),
        held: held ? held.dataset.metric : null,
        // The element the drag started on, still the one on the board?
        same: Boolean(chips.find((c) => c.__moved === 1)),
        cursor: held ? getComputedStyle(held).cursor : null,
        lifted: held ? getComputedStyle(held).boxShadow !== 'none' : false,
        animates: window.__animateCalls,
        fires: window.__fires.slice(-3),
        select: getComputedStyle(row).userSelect || getComputedStyle(row).webkitUserSelect,
        caret: getComputedStyle(chips[0] || row).cursor,
        selected: inside ? String(inside) : '',
      });
    },
  };
  return 'ready';
})()
"""

# A host re-render that drops our subtree, with no dispose: the case that used to
# leave a second closure polling and painting into the replacement row.
REINJECT = """
(async () => {
  const src = await (await fetch('/widget.js')).text();
  document.getElementById('command-code-quota-widget').remove();
  (0, eval)(src);
  return document.querySelectorAll('#command-code-quota-widget').length;
})()
"""

# What the board must always equal: the ids the layout renders, in that order.
MEMBERSHIP = """
JSON.stringify((() => {
  const node = document.getElementById('command-code-quota-widget');
  const row = node.shadowRoot.getElementById('row');
  const probe = window.__ccqProbe();
  const kept = probe.metrics.order.filter((id) => probe.metrics.hidden.indexOf(id) < 0);
  const drawn = [...row.querySelectorAll('.chip[data-metric]')].map((c) => c.dataset.metric);
  return { kept, drawn, dots: row.querySelectorAll('.chip.dot').length };
})())
"""

# The mod hands the page the very same bytes the fixture serves, so the two cases it
# can hit were never exercised here: re-injecting the build that is already up (must be
# a no-op, not a second board), and injecting a newer build over a live one (the old
# closure has to be disposed, or both painters fight over the row).
GUARD_NOOP = """
(async () => {
  const ID = 'command-code-quota-widget';
  const before = document.getElementById(ID);
  before.__ccqMark = 'first';
  const src = await (await fetch('/widget.js')).text();
  (0, eval)(src);
  const after = document.getElementById(ID);
  return JSON.stringify({
    same: after === before,
    mark: after ? after.__ccqMark : null,
    copies: document.querySelectorAll('#' + ID).length,
  });
})()
"""

GUARD_UPGRADE = """
(async () => {
  const ID = 'command-code-quota-widget';
  const before = document.getElementById(ID);
  const src = await (await fetch('/widget.js')).text();
  const bumped = src.replace(/const VERSION = "[^"]*"/, 'const VERSION = "999.1"');
  if (bumped === src) return JSON.stringify({ error: 'version-pattern-not-found' });
  (0, eval)(bumped);
  const after = document.getElementById(ID);
  const probe = window.__ccqProbe();
  return JSON.stringify({
    copies: document.querySelectorAll('#' + ID).length,
    rebuilt: after !== before,
    ownsNode: probe.ownsNode,
    version: probe.version,
  });
})()
"""


def point(value) -> list:
    """Runtime.evaluate returns arrays natively, strings as strings."""
    return value if isinstance(value, list) else json.loads(value)


def drag_with_mouse(connection: CdpConnection, start: list, end: list, steps: int = 6) -> None:
    """Press-drag through CDP Input, i.e. the browser's own hit testing, selection
    and pointer-event generation.

    A dispatched PointerEvent never starts a text selection, so an assertion about
    selection written with synthetic events passes without testing anything.
    """
    x0, y0 = start
    x1, y1 = end
    connection.call(
        "Input.dispatchMouseEvent",
        {"type": "mousePressed", "x": x0, "y": y0, "button": "left", "clickCount": 1, "buttons": 1},
    )
    for step in range(1, steps + 1):
        connection.call(
            "Input.dispatchMouseEvent",
            {
                "type": "mouseMoved",
                "x": round(x0 + (x1 - x0) * step / steps),
                "y": round(y0 + (y1 - y0) * step / steps),
                "button": "left",
                "buttons": 1,
            },
        )
        time.sleep(0.05)
    connection.call(
        "Input.dispatchMouseEvent",
        {"type": "mouseReleased", "x": x1, "y": y1, "button": "left", "clickCount": 1, "buttons": 0},
    )


def main() -> int:
    executable = next((path for path in BROWSERS if Path(path).exists()), None)
    if not executable:
        print("no Edge or Chrome found; cannot run the browser harness")
        return 2

    # An optional directory lets the same assertions run against a baseline copy
    # (git show HEAD:app/web/widget.js), so a new assertion can be shown to fail
    # on the code it is meant to guard.
    web_root = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / "app" / "web"
    pruned = prune_stale_profiles()
    if pruned:
        print(f"pruned {pruned} stale harness profile(s)")
    server, port = start_static_server(web_root)
    profile = Path(tempfile.mkdtemp(prefix="ccq-widget-harness-"))
    process: subprocess.Popen | None = None
    connection: CdpConnection | None = None
    results: list[tuple[str, bool, str]] = []

    try:
        import threading

        threading.Thread(target=server.serve_forever, daemon=True).start()
        debug_port, process = launch_browser(executable, profile)
        target = page_target(debug_port)
        connection = CdpConnection(target["webSocketDebuggerUrl"], timeout=20)
        harness = Harness(connection)
        connection.call("Page.enable")
        connection.call(
            "Runtime.evaluate",
            {"expression": f"location.href='http://127.0.0.1:{port}/widget-preview.html'"},
        )

        deadline = time.time() + 20
        probe: dict = {}
        while time.time() < deadline:
            try:
                probe = json.loads(harness.evaluate(PROBE) or "{}")
            except (InjectError, RuntimeError, json.JSONDecodeError):
                probe = {}
            if probe.get("mounted"):
                break
            time.sleep(0.3)
        results.append(("fixture: production widget mounts in a real browser", bool(probe.get("mounted")), str(probe.get("version"))))

        colors = json.loads(harness.evaluate(COLORS) or "{}")
        results.append(("colour: status dot is not transparent", not colors.get("dotClear"), str(colors.get("dot"))))
        results.append(("colour: progress fill is not transparent", not colors.get("fillClear"), str(colors.get("fill"))))

        # Arm only after the board has settled: the first host answer replaces the
        # "waiting" placeholder, which is a one-off transition and not the ghosting
        # under test. Counting it made a correct renderer look guilty.
        settle_deadline = time.time() + 15
        while time.time() < settle_deadline:
            if json.loads(harness.evaluate(PROBE) or "{}").get("host"):
                break
            time.sleep(0.3)
        time.sleep(POLL_MS / 1000 + 1.0)
        # The context chip replaces tok/s: it is the only "speed-like" reading the
        # host actually serves live, so this also proves the D2 pull path reaches
        # sessionStats.contextUsage rather than a cached account aggregate.
        context = json.loads(harness.evaluate(CTX) or "{}")
        results.append((
            "context: the meter is pulled from host sessionStats, not pushed",
            context.get("present") is True
            and context.get("value") == "92.0K/256.0K"
            and context.get("now") == "92000"
            and context.get("max") == "256000",
            json.dumps(context, ensure_ascii=False),
        ))

        shapes_before = json.loads(harness.evaluate(SHAPES) or "[]")
        harness.evaluate(ARM)
        time.sleep(OBSERVE_SECONDS)
        seen = json.loads(harness.evaluate(READ) or "{}")
        seen["shapes_grew"] = len(json.loads(harness.evaluate(SHAPES) or "[]")) - len(shapes_before)
        results.append((
            f"ghost: unchanged data writes nothing for {OBSERVE_SECONDS:.0f}s (>2 polls)",
            structural(seen) == 0 and seen.get("shapes_grew", 1) == 0,
            json.dumps({k: v for k, v in seen.items() if k != "where"}) + " " + json.dumps(seen.get("where")) + " " + str(harness.evaluate(SHAPES))[:180],
        ))

        # A degraded board has to hold still as well: shedding is one level, and a
        # level that did not change may not cost a single class write.
        wide = json.loads(harness.evaluate(SHED) or "{}")
        harness.evaluate(NARROW)
        time.sleep(POLL_MS / 1000 + 1.5)
        shed = json.loads(harness.evaluate(SHED) or "{}")
        results.append((
            "degrade: a narrow board costs decoration, never a metric",
            shed.get("shed", 0) > 0
            and shed.get("level", -1) >= 0
            and shed.get("metrics") == wide.get("metrics")
            and shed.get("moves", 0) > wide.get("moves", 0),
            f"wide={json.dumps(wide)} -> {json.dumps(shed)}",
        ))
        harness.evaluate(ARM)
        time.sleep(OBSERVE_SECONDS)
        tight = json.loads(harness.evaluate(READ) or "{}")
        still = json.loads(harness.evaluate(SHED) or "{}")
        results.append((
            f"ghost: a settled shed board writes nothing for {OBSERVE_SECONDS:.0f}s",
            structural(tight) == 0 and still.get("moves") == shed.get("moves"),
            json.dumps({k: v for k, v in tight.items() if k != "where"})
            + " " + json.dumps(tight.get("where")) + " " + json.dumps(still),
        ))
        harness.evaluate(WIDEN)
        time.sleep(1.0)
        back = json.loads(harness.evaluate(SHED) or "{}")
        results.append((
            "restore: widening buys the presentation back at the same metric set",
            back.get("shed", 1) == 0 and back.get("metrics") == shed.get("metrics"),
            json.dumps(back),
        ))

        harness.evaluate(TAG)
        before = json.loads(harness.evaluate(VALUE) or "{}")
        harness.evaluate(MOVE_ONE)
        time.sleep(POLL_MS / 1000 + 1.5)
        survived = json.loads(harness.evaluate(SURVIVED) or "[]")
        after = json.loads(harness.evaluate(VALUE) or "{}")
        results.append((
            "identity: a value change patches in place, keeping every node",
            bool(survived) and all(survived),
            json.dumps(survived[:4]),
        ))
        results.append((
            "correctness: the changed number and bar width actually moved",
            before.get("value") != after.get("value") and bool(after.get("value")),
            f"{before.get('value')} -> {after.get('value')} / {after.get('width')}",
        ))

        # Last, because these pushes change the data the earlier windows measure.
        harness.evaluate(PUSH_RATE % "true")
        time.sleep(0.6)
        with_data = json.loads(harness.evaluate(GEOMETRY) or "{}")
        ack_off = harness.evaluate(PUSH_RATE % "false")
        time.sleep(0.6)
        lapsed = json.loads(harness.evaluate(GEOMETRY) or "{}")
        results.append((
            "lapse: a metric that ran out of data keeps its slot and the height",
            "rate" in str(with_data.get("board"))
            and with_data.get("board") == lapsed.get("board")
            and with_data.get("height") == lapsed.get("height")
            and lapsed.get("idle", 0) >= 1,
            f"ack={ack_off} {json.dumps(with_data)} -> {json.dumps(lapsed)}",
        ))

        # The reported collapse: leaving the editor used to leave data-layout
        # "editing" behind, which matches no tier rule, so the row fell back to
        # nowrap + overflow hidden and painted the tail outside its own box.
        harness.evaluate("window.__ccqLayout('edit')")
        time.sleep(0.5)
        harness.evaluate("window.__ccqLayout('cancel')")
        time.sleep(1.0)
        after_edit = json.loads(harness.evaluate(CLIP) or "{}")
        results.append((
            "exit editor: the row is back on a tier and paints nothing outside its box",
            after_edit.get("tiers") is True and after_edit.get("outside", 99) <= 1,
            json.dumps(after_edit),
        ))

        # ---- the action group is flush right ----
        # `free` is the spare width on the action group's own line, so the assertion
        # cannot pass by finding a row that was already full: the build without the
        # rule measured gap=97 (gear) and gap=574 (editor) here, i.e. floating in the
        # middle of the row. The headless viewport stays ~760px - `Emulation.
        # setDeviceMetricsOverride` does not widen it under --headless=new - so this
        # proves the wrapped tier; the single-line tier is the same rule one line up.
        aligned = json.loads(harness.evaluate(ALIGN_READ) or "{}")
        results.append((
            "align: the gear sits flush on its line's right edge, with free space eaten",
            abs(aligned.get("gap", 99)) <= 2 and aligned.get("free", 0) >= 12,
            json.dumps(aligned),
        ))
        title_read = str(harness.evaluate(DOT_TITLE))
        harness.evaluate("window.__ccqLayout('edit')")
        time.sleep(0.6)
        aligned_edit = json.loads(harness.evaluate(ALIGN_READ) or "{}")
        results.append((
            "align: 添加/取消/保存 stay flush right in the editor too",
            aligned_edit.get("gap", 99) <= 2 and aligned_edit.get("free", 0) >= 12,
            json.dumps(aligned_edit),
        ))
        # The dot's own tooltip is the only place its age is written down (P-5), and it
        # is also where a first-time user has to find out it can be dragged. The age
        # counts seconds and moves between the two reads, so both sides drop their
        # digits before the comparison - the words are what has to survive.
        title_edit = str(harness.evaluate(DOT_TITLE))
        stem = re.sub(r"\d+", "", title_read)
        edit_stem = re.sub(r"\d+", "", title_edit)
        results.append((
            "status: the editor adds the drag hint without dropping the data age",
            bool(stem) and stem in edit_stem
            and ("拖动" in edit_stem or "Drag" in edit_stem),
            f"{title_read!r} -> {title_edit!r}",
        ))
        harness.evaluate("window.__ccqLayout('cancel')")
        time.sleep(1.0)

        # ---- the drag, driven with real pointer events ----
        harness.evaluate("window.__ccqLayout('edit')")
        time.sleep(0.5)
        harness.evaluate(DRIVE)
        start = json.loads(harness.evaluate("window.__drag.snap()"))
        order0 = str(start.get("order", "")).split("+")
        harness.evaluate("window.__drag.tag('ctx')")
        origin = point(harness.evaluate("window.__drag.center('ctx')"))
        target = point(harness.evaluate("window.__drag.left('five')"))
        ox, oy = origin
        harness.evaluate(f"window.__drag.fire('pointerdown', {ox}, {oy}, 1)")
        for step in range(1, 9):
            x = round(ox + (target[0] - ox) * step / 8)
            harness.evaluate(f"window.__drag.fire('pointermove', {x}, {oy}, 1)")
            time.sleep(0.1)
        held = json.loads(harness.evaluate("window.__drag.snap()"))
        order1 = str(held.get("order", "")).split("+")
        results.append((
            "drag: one press crosses several chips and keeps its own element",
            held.get("same") is True
            and len(order1) == len(order0)
            and len(set(order1)) == len(order1)
            and order1.index("ctx") <= order0.index("ctx") - 3,
            json.dumps({k: held.get(k) for k in ("same", "held", "animates")})
            + " " + "+".join(order1),
        ))
        results.append((
            "drag: the held chip is visibly lifted and neighbours slide into place",
            held.get("held") == "ctx"
            and held.get("cursor") == "grabbing"
            and held.get("lifted") is True
            and held.get("animates", 0) > 0,
            json.dumps({k: held.get(k) for k in ("held", "cursor", "lifted", "animates")}),
        ))
        # The status dot used to be painted by the tools with no data-metric at all, so
        # the row's pointerdown returned before beginDrag and pressing it did nothing.
        # A build where it is not a board member has no centre to press: that absence is
        # the finding, not a rig error, so it is reported as a failed assertion.
        try:
            harness.evaluate("window.__drag.tag('status')")
            dotFrom = point(harness.evaluate("window.__drag.center('status')"))
            dotTo = point(harness.evaluate("window.__drag.left('five')"))
            dx, dy = dotFrom
            harness.evaluate(f"window.__drag.fire('pointerdown', {dx}, {dy}, 1)")
            dotOrder0 = str(json.loads(harness.evaluate("window.__drag.snap()")).get("order", "")).split("+")
            for step in range(1, 9):
                x = round(dx + (dotTo[0] - dx) * step / 8)
                harness.evaluate(f"window.__drag.fire('pointermove', {x}, {dy}, 1)")
                time.sleep(0.1)
            dotHeld = json.loads(harness.evaluate("window.__drag.snap()"))
            dotOrder1 = str(dotHeld.get("order", "")).split("+")
            dotPassed = (
                dotHeld.get("held") == "status"
                and dotHeld.get("same") is True
                and dotHeld.get("cursor") == "grabbing"
                and dotHeld.get("lifted") is True
                and len(dotOrder1) == len(dotOrder0)
                and dotOrder1.index("status") <= dotOrder0.index("status") - 2
            )
            dotDetail = (
                json.dumps({k: dotHeld.get(k) for k in ("held", "same", "cursor", "lifted")})
                + " " + "+".join(dotOrder1)
            )
            harness.evaluate(f"window.__drag.fire('pointerup', {dotTo[0]}, {dy}, 0)")
            time.sleep(0.3)
        except (TypeError, ValueError, IndexError, RuntimeError) as exc:
            dotPassed = False
            dotDetail = f"the dot is not on the board to press: {type(exc).__name__}: {exc}"
        results.append((
            "drag: the status dot is held, lifted, and crosses the board like a chip",
            dotPassed,
            dotDetail,
        ))

        # Real input this time: the complaint was the board painting itself purple
        # mid-drag, and only the browser's own selection machinery can produce it.
        press = point(harness.evaluate("window.__drag.center('tokens')"))
        drop = point(harness.evaluate("window.__drag.center('rate')"))
        drag_with_mouse(harness.connection, press, drop)
        time.sleep(0.4)
        dragged = json.loads(harness.evaluate("window.__drag.snap()"))
        results.append((
            "drag: a real press-drag never selects the board's text in the editor",
            dragged.get("select") == "none" and not str(dragged.get("selected", "")).strip(),
            json.dumps({k: dragged.get(k) for k in ("select", "selected")}),
        ))
        harness.evaluate(f"window.__drag.fire('pointerup', {target[0]}, {oy}, 0)")
        time.sleep(0.3)

        # A release outside the board must end the drag: it used to stay armed, and
        # the board then rearranged itself under a pointer that held nothing. So the
        # first move must NOT cross a chip - a crossing rebuilt the row and hid the
        # leak behind a dead node reference.
        second = point(harness.evaluate("window.__drag.center('avg')"))
        harness.evaluate(f"window.__drag.fire('pointerdown', {second[0]}, {second[1]}, 1)")
        harness.evaluate(f"window.__drag.fire('pointermove', {second[0] - 8}, {second[1]}, 1)")
        time.sleep(0.2)
        armed = json.loads(harness.evaluate("window.__drag.snap()"))
        harness.evaluate(
            "document.querySelector('textarea').dispatchEvent(new PointerEvent('pointerup',"
            f"{{bubbles:true, composed:true, clientX:{second[0] - 8}, clientY:{second[1]},"
            "buttons:0, pointerId:42}))"
            "||'released'"
        )
        released = json.loads(harness.evaluate("window.__drag.snap()"))
        for step in range(1, 6):
            harness.evaluate(
                f"window.__drag.fire('pointermove', {second[0] - 8 - 30 * step}, {second[1]}, 0)"
            )
            time.sleep(0.1)
        hovered = json.loads(harness.evaluate("window.__drag.snap()"))
        results.append((
            "drag: releasing outside the row ends it, and a bare hover never reorders",
            armed.get("held") == "avg"
            and released.get("held") is None
            and hovered.get("held") is None
            and hovered.get("order") == released.get("order"),
            json.dumps({"armed": armed.get("held"), "after": released.get("held"),
                        "hover": hovered.get("held")})
            + f" {released.get('order')} -> {hovered.get('order')}",
        ))
        harness.evaluate("window.__ccqLayout('save')")
        time.sleep(0.6)
        calm = json.loads(harness.evaluate("window.__drag.snap()"))
        results.append((
            "reading: outside the editor the numbers stay selectable, with an arrow caret",
            calm.get("select") != "none" and calm.get("caret") == "default",
            json.dumps({k: calm.get(k) for k in ("select", "caret")}),
        ))

        # ---- one painter per row ----
        # The host's React dropping our subtree is the trigger: with no dispose, a
        # second closure used to mount alongside the first, and each painted the
        # board it remembered into whichever node answered to the id - duplicates,
        # a hidden metric back on screen, the status dot eaten by a chip. One sample
        # can catch either painter, so membership is watched across a poll.
        copies = harness.evaluate(REINJECT, await_promise=True)
        time.sleep(1.0)
        harness.evaluate("window.__ccqLayout('edit')")
        harness.evaluate("window.__ccqLayout('hide', 'cache')")
        harness.evaluate("window.__ccqLayout('save')")
        samples = [json.loads(harness.evaluate(MEMBERSHIP))]
        # Any surviving closure still has a resize listener that renders on demand,
        # so waking the window is what proves there is only one painter: the stale
        # one repaints the board it remembers (cache back, the dot overwritten).
        harness.evaluate(
            "Object.defineProperty(document,'hidden',{configurable:true,get:() => false});"
            "document.dispatchEvent(new Event('visibilitychange'));"
            "window.dispatchEvent(new Event('resize'));"
        )
        for _ in range(3):
            time.sleep(0.6)
            harness.evaluate("window.dispatchEvent(new Event('resize'))")
            samples.append(json.loads(harness.evaluate(MEMBERSHIP)))
        drift = [s.get("drawn") for s in samples if s.get("kept") != s.get("drawn") or s.get("dots") != 1]
        member = samples[-1]
        results.append((
            "painter: the row stays exactly the layout across every poll",
            copies == 1 and not drift,
            f"copies={copies} drift={json.dumps(drift, ensure_ascii=False)} last="
            + json.dumps(member, ensure_ascii=False),
        ))

        # ---- the delivery shape a mod uses ----
        # Runs last on purpose: the upgrade step leaves the page on a made-up version.
        noop = json.loads(harness.evaluate(GUARD_NOOP, await_promise=True))
        results.append((
            "guard: re-injecting the build that is already up mounts nothing new",
            noop.get("same") is True and noop.get("mark") == "first" and noop.get("copies") == 1,
            json.dumps(noop),
        ))

        upgrade = json.loads(harness.evaluate(GUARD_UPGRADE, await_promise=True))
        results.append((
            "guard: a newer build takes the row over from the closure that owns it",
            upgrade.get("copies") == 1
            and upgrade.get("rebuilt") is True
            and upgrade.get("ownsNode") is True
            and upgrade.get("version") == "999.1",
            json.dumps(upgrade),
        ))

        # The displaced closure still has a heartbeat and a resize listener, so waking
        # the window is what proves it stopped painting into the row it used to own.
        harness.evaluate("window.__ccqLayout('edit')")
        harness.evaluate("window.__ccqLayout('hide', 'cache')")
        harness.evaluate("window.__ccqLayout('save')")
        settled = [json.loads(harness.evaluate(MEMBERSHIP))]
        for _ in range(3):
            time.sleep(0.6)
            harness.evaluate("window.dispatchEvent(new Event('resize'))")
            settled.append(json.loads(harness.evaluate(MEMBERSHIP)))
        stale = [s.get("drawn") for s in settled if s.get("kept") != s.get("drawn") or s.get("dots") != 1]
        results.append((
            "guard: after the takeover exactly one painter is left on the row",
            not stale,
            f"stale={json.dumps(stale, ensure_ascii=False)} last="
            + json.dumps(settled[-1], ensure_ascii=False),
        ))

        # Last, because it writes a value into the board that the ghost windows above must
        # not see: a real change measured as ghosting would send the next reader chasing it.
        session = json.loads(harness.evaluate(PUSH_SESSION) or "{}")
        results.append((
            "session: the pushed transcript total reaches the chip, keyed by this thread",
            session.get("value") == "1.23B",
            json.dumps(session),
        ))

        chat = json.loads(harness.evaluate(PUSH_CHAT) or "{}")
        cost = chat.get("cost") or {}
        pace = chat.get("rate") or {}
        calls = chat.get("requests") or {}
        results.append((
            "chatcost+rate: a timed row makes the cost and the pace this conversation's own",
            cost.get("value") == "$0.0731" and pace.get("value") == "5.4 tok/s"
            and "本场对话实测" in pace.get("title", "") and "当前这一个对话" in cost.get("title", ""),
            json.dumps(chat, ensure_ascii=False),
        ))
        results.append((
            "requests: the pushed row's own call count is labelled as this conversation's",
            calls.get("value") == "1" and "当前这一个对话" in calls.get("title", ""),
            json.dumps(calls, ensure_ascii=False),
        ))

        ledger = json.loads(harness.evaluate(PUSH_LEDGER) or "{}")
        lpace = ledger.get("rate") or {}
        lcalls = ledger.get("requests") or {}
        results.append((
            "ledger: an untimed thread falls back to the retained ledger and says so",
            lpace.get("value") == "61.0 tok/s" and "全部实测留存" in lpace.get("title", "")
            and "当前这一个对话" not in lpace.get("title", "")
            and "当前这一个对话" not in (lcalls or {}).get("title", ""),
            json.dumps(ledger, ensure_ascii=False),
        ))

    finally:
        shutdown_browser(connection, process, profile)
        server.shutdown()
        server.server_close()

    width = max(len(name) for name, _, _ in results)
    failures = 0
    for name, passed, detail in results:
        if not passed:
            failures += 1
        print(f"{'PASS' if passed else 'FAIL'}  {name:<{width}}  {detail}")
    print(f"\n{len(results) - failures}/{len(results)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
