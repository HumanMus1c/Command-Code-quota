"""Land the two cells that only a real turn can land, in one isolated host instance.

Cell 1 (M-4, the local usage writer): `rates.tokens_per_sec` needs a real streaming
duration, and the only thing that measures it is our carrier watching `model_request_end`
inside the host. No fixture can substitute - the whole point is a duration we do not invent.

Cell 2 (the `本对话` premise): the chip reads `sessionStats.tokens`, whose semantics were
inferred from a fixture we wrote ourselves. The transcript side (`conversation_usage`) is
the authority for "what did this conversation cost", so the two are compared for one and
the same session id.

The user's own window is never touched: this starts a second instance with its own
--user-data-dir (the app makes no setPath call, and requestSingleInstanceLock keys on the
profile directory), gives *that* instance a debugging port, and drives it over CDP.

Unavoidable side effect, stated up front: the turn creates a real conversation under
~/.commandcode/projects/, so it appears in the sidebar. The prompt is the one given by
--prompt, kept tiny.

    python tools/verify_usage_landing.py
    python tools/verify_usage_landing.py --prompt "reply with the single word OK"

Everything the run observes is printed as ASCII; identifiers are truncated, because host
identifiers must not end up in artifacts (spec D-5). The temp profile and the instance
process tree are removed on the way out, including on failure.
"""

from __future__ import annotations

import argparse
import atexit
import json
import os
import shutil
import subprocess  # noqa: S404 - the harness launches the host it measures
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.watchdog import runtime_dir  # noqa: E402
from host_cdp import (  # noqa: E402
    CdpConnection,
    InjectError,
    commandcode_profile_dir,
    devtools_port,
    discover_targets,
    find_host_exe,
)
from isolate_host_freeze import (  # noqa: E402
    NEW_CHAT_PATTERN,
    SEED_IGNORE,
    find_label,
    kill_tree,
)

PORT = 18927
TEXTAREA_WAIT = 30.0

# Only field names and numbers are read out of the page. A session id is an identifier, so
# it is never printed in full and never written anywhere.
PAGE_JS = r"""
(async () => {
  const api = window.electronAPI || {};
  const out = { bridge: Boolean(api.sessionStats) };
  try {
    const reply = await api.getAppState();
    const state = (reply && reply.state) || {};
    const id = state.activeThreadId || null;
    out.thread = id ? String(id).slice(0, 8) : null;
    out.model = state.model || null;
    const thread = (state.threads || []).find((row) => row.id === id) || {};
    out.messages = Array.isArray(thread.messages) ? thread.messages.length : null;
    if (id && api.sessionStats) {
      const stats = await api.sessionStats(id);
      out.envelope = stats && Object.keys(stats).join(",");
      out.stats = (stats && stats.stats) || null;
      out.error = (stats && stats.error) || null;
    }
  } catch (error) { out.failed = String(error); }
  const host = document.getElementById("command-code-quota-widget");
  const root = host && host.shadowRoot;
  const cell = root && root.querySelector("[data-metric=session] em");
  out.chip = cell ? cell.textContent : null;
  // Which chips the board actually holds, and what the layout says - because "the session
  // chip is missing" has at least three causes (never mounted, hidden by a saved layout,
  // or a render that threw halfway and left the previous paint on screen).
  out.chips = root ? [...root.querySelectorAll(".chip")].map((c) => c.getAttribute("data-metric")) : null;
  out.layout = window.__ccqProbe ? window.__ccqProbe().metrics : null;
  out.probe = window.__ccqProbe ? window.__ccqProbe().session : "no-probe";
  return JSON.stringify(out);
})()
"""

# The heaviest conversation on disk is the one worth opening - it is the case the user
# complained about, and the host's resume path has to prove itself on a real transcript.
# Only the session id crosses into the page: the title is read there, used there, and never
# carried out, because a title is derived from the user's own prompt (spec D-5).
OPEN_BY_ID_JS = r"""
(async () => {
  const want = %s;
  const api = window.electronAPI || {};
  let title = null;
  let indexed = 0;
  try {
    const list = await api.threadIndexList();
    const rows = (list && list.threads) || [];
    indexed = rows.length;
    const found = rows.find((row) => String(row.id || "") === want);
    if (!found) {
      return JSON.stringify({ clicked: false, reason: "not in the thread index", indexed });
    }
    title = String(found.title || "").trim();
  } catch (error) {
    return JSON.stringify({ clicked: false, reason: "index read failed: " + error });
  }
  if (!title) {
    return JSON.stringify({ clicked: false, reason: "indexed thread has no title", indexed });
  }
  for (let attempt = 0; attempt < 20; attempt += 1) {
    const nodes = [...document.querySelectorAll("*")].filter((n) => {
      const text = (n.textContent || "").trim();
      return text && text.startsWith(title) && text.length <= title.length + 24;
    });
    if (nodes.length) {
      const hit = nodes[nodes.length - 1];
      for (const type of ["mousedown", "mouseup", "click"]) {
        hit.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, view: window }));
      }
      return JSON.stringify({ clicked: true, tag: hit.tagName, attempt, indexed });
    }
    await new Promise((resolve) => setTimeout(resolve, 300));
  }
  return JSON.stringify({ clicked: false, reason: "row never painted", indexed });
})()
"""

# A saved layout can hide a metric; that is the user's choice, not a broken chip. Bring it back
# through the widget's own edit API so a missing chip is never read as a missing feature.
SHOW_SESSION_JS = r"""
(() => {
  const probe = window.__ccqProbe ? window.__ccqProbe().metrics : null;
  if (!probe) {
    return JSON.stringify({ wasHidden: null, reason: "no board in this document" });
  }
  const wasHidden = probe.hidden.indexOf("session") >= 0;
  if (wasHidden) {
    window.__ccqLayout("add", "session");
  }
  const after = window.__ccqLayout();
  return JSON.stringify({ wasHidden, hidden: after.hidden, tail: after.order.slice(-3) });
})()
"""

# What the pace chip actually says, and which source it names. Read from the DOM rather than
# inferred: the claim under test is "the board shows this conversation's own timing".
RATE_TITLE_JS = r"""
(() => {
  const host = document.getElementById("command-code-quota-widget");
  const root = host && host.shadowRoot;
  const cell = root && root.querySelector("[data-metric=rate]");
  if (!cell) {
    return JSON.stringify({ present: false });
  }
  return JSON.stringify({
    present: true,
    value: (cell.querySelector("em") || {}).textContent || "",
    title: cell.getAttribute("title") || "",
  });
})()
"""

FOCUS_JS = r"""
(() => {
  const ta = document.querySelector('textarea[rows="1"]') || document.querySelector("textarea");
  if (!ta) {
    return JSON.stringify({ ok: false, textareas: document.querySelectorAll("textarea").length });
  }
  ta.focus();
  return JSON.stringify({ ok: true, value: String(ta.value || "").length });
})()
"""


def api(path: str, *, body: dict | None = None, timeout: float = 8.0) -> dict:
    request = urllib.request.Request(  # noqa: S310 - loopback only, no redirects followed
        f"http://127.0.0.1:{PORT}{path}",
        data=None if body is None else json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST" if body is not None else "GET",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        return json.loads(response.read().decode("utf-8", errors="replace"))


def compact(value: float) -> str:
    """The widget's own `compact()` form, so the expected chip text is derived, not guessed."""
    magnitude = abs(value)
    if magnitude >= 1e9:
        return f"{value / 1e9:.2f}B"
    if magnitude >= 1e6:
        return f"{value / 1e6:.2f}M"
    if magnitude >= 1e3:
        return f"{value / 1e3:.1f}K"
    return str(round(value))


def transcript_row(prefix: str) -> dict:
    """The authority for "what did this conversation cost": the table built from the host's own
    transcripts. The host's in-page counter is what is being checked against it, so the two
    must not share a code path - this reads files, the chip reads the bridge."""
    if not prefix:
        return {}
    try:
        # The route takes no body - forcing is what POST means here, and the scan is
        # incremental, so this only re-reads the transcript that just changed.
        api("/api/conversations/scan", body={}, timeout=90.0)
        rows = (api("/api/conversations?limit=200", timeout=30.0).get("conversations") or [])
    except (OSError, urllib.error.URLError, ValueError) as exc:
        print(f"conversations scan failed: {exc}")
        return {}
    hits = [row for row in rows if str(row.get("session_id", "")).startswith(prefix)]
    return hits[0] if hits else {}


def heaviest_row(exclude_prefix: str = "") -> dict:
    """The biggest conversation the transcript side knows about, i.e. the row worth reopening."""
    try:
        rows = (api("/api/conversations?limit=200", timeout=30.0).get("conversations") or [])
    except (OSError, urllib.error.URLError, ValueError) as exc:
        print(f"conversations read failed: {exc}")
        return {}
    ranked = sorted(
        (row for row in rows if not str(row.get("session_id", "")).startswith(exclude_prefix)),
        key=lambda row: -int(row.get("tokens_in") or 0) - int(row.get("tokens_out") or 0),
    )
    return ranked[0] if ranked else {}


def snapshot() -> dict:
    live = api("/api/live")
    rates = live.get("rates") or {}
    records = api("/api/usage/records?range=today&page_size=1")
    row = (records.get("records") or [{}])[0]
    return {
        "records_total": int(records.get("total") or 0),
        "basis": rates.get("basis"),
        "tokens_per_sec": rates.get("tokens_per_sec"),
        "requests": rates.get("requests"),
        "newest_entry_type": row.get("entry_type"),
        "newest_duration_ms": row.get("duration_ms"),
    }


def stood_down(modlog: Path, offset: int, pid: int) -> bool:
    """Did the carrier refuse to inject because a live instance already owns the readout?

    Asked and answered by the log the carrier writes about itself. Without this, "the board
    shows nothing" reads as a product failure when it is the single-painter rule working.
    """
    try:
        with modlog.open("r", encoding="utf-8", errors="replace") as handle:
            handle.seek(offset)
            tail = handle.read()
    except OSError:
        return False
    marker = f"inst={pid}#"
    return any("STAND-DOWN" in line and marker in line for line in tail.splitlines())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prompt", default="CCQ self-check: reply with the single word OK",
                        help="text typed into the composer")
    parser.add_argument("--turn-timeout", type=float, default=150.0,
                        help="seconds to wait for the carrier's row to land")
    parser.add_argument("--settle", type=float, default=40.0,
                        help="seconds to watch the chip converge after the host counter moves")
    parser.add_argument("--reopen", action=argparse.BooleanOptionalAction, default=True,
                        help="also click into an existing conversation and compare its totals")
    parser.add_argument("--send", action=argparse.BooleanOptionalAction, default=True,
                        help="send a turn (needs the model); --no-send only reads an existing chat")
    parser.add_argument("--hand-push", action=argparse.BooleanOptionalAction, default=True,
                        help="push the service payload into the page directly; --no-hand-push "
                             "leaves delivery to the carrier's own tick, which is what the user has")
    parser.add_argument("--boot", type=float, default=90.0)
    parser.add_argument("--ready", type=float, default=75.0)
    parser.add_argument("--keep", action="store_true",
                        help="leave the instance running (its tree is still reaped on exit)")
    args = parser.parse_args()

    try:
        before = snapshot()
    except (OSError, urllib.error.URLError, ValueError) as exc:
        print(f"SERVICE NOT ANSWERING on {PORT}: {exc}")
        print("start it first:  python entry.py --serve --port 18927")
        return 2
    print(f"before: {json.dumps(before)}")

    exe = find_host_exe()
    if not exe:
        print("HOST EXE NOT FOUND - cannot launch an isolated instance")
        return 2

    temp = Path(os.environ.get("TEMP", "/tmp"))
    profile = temp / "ccq-usage-landing"
    scratch = temp / "ccq-usage-landing-artifacts"
    shutil.rmtree(profile, ignore_errors=True)
    shutil.rmtree(scratch, ignore_errors=True)
    profile.mkdir(parents=True, exist_ok=True)
    scratch.mkdir(parents=True, exist_ok=True)

    source = commandcode_profile_dir()
    if source.exists():
        # A copy of the user's profile is what makes the instance land on a real project and
        # a priced model; caches, locks and the inherited port file are skipped.
        shutil.copytree(source, profile, ignore=shutil.ignore_patterns(*SEED_IGNORE), dirs_exist_ok=True)
        print(f"seeded profile from {source} (caches, locks, port file skipped)")

    env = dict(os.environ)
    for name in list(env):
        if name.startswith(("CMD_", "CC_")) or name == "COMMANDCODE_DESKTOP_PERF":
            env.pop(name)  # a plain launch: no inherited flags, no observer effect from the perf ring

    modlog = runtime_dir() / "mod.log"
    modlog_offset = modlog.stat().st_size if modlog.exists() else 0

    process = subprocess.Popen(  # noqa: S603 - the host we are verifying, literal path
        [exe, f"--user-data-dir={profile}", "--remote-debugging-port=0",
         "--remote-debugging-address=127.0.0.1", "--no-first-run", "--no-default-browser-check"],
        env=env,
    )
    torn_down = {"done": False}

    def teardown() -> None:
        if torn_down["done"]:
            return
        torn_down["done"] = True
        kill_tree(process.pid)
        # The instance holds LevelDB files in the profile; a delete issued in the same instant
        # as the kill leaves the directory behind, and a leftover copy of the user's profile in
        # TEMP is exactly the kind of trace this harness is not allowed to leave.
        for _ in range(10):
            shutil.rmtree(profile, ignore_errors=True)
            shutil.rmtree(scratch, ignore_errors=True)
            if not profile.exists() and not scratch.exists():
                break
            time.sleep(0.5)
        print(f"teardown: process alive={process.poll() is None}, "
              f"profile exists={profile.exists()}, scratch exists={scratch.exists()}")

    atexit.register(teardown)

    port = 0
    deadline = time.time() + args.boot
    while time.time() < deadline:
        port = devtools_port(profile) or 0
        if port:
            break
        if process.poll() is not None:
            print(f"INSTANCE EXITED EARLY with code {process.returncode}")
            return 2
        time.sleep(0.5)
    if not port:
        print(f"NO DEBUG PORT after {args.boot:.0f}s")
        return 2

    pages: list = []
    target_deadline = time.time() + 40.0
    while time.time() < target_deadline and not pages:
        try:
            pages = [row for row in discover_targets(port)
                     if row.ws_url.startswith(f"ws://127.0.0.1:{port}/")]
        except InjectError:
            pages = []
        if not pages:
            time.sleep(0.5)
    if not pages:
        print("NO PAGE TARGET - the window never came up")
        return 2

    # The first target is not always the workspace. A second instance can come up on a
    # pre-workspace document (title `index.html`) that has no composer at all: nothing is
    # mounted there, nothing is clickable, and every measurement would read as "no board".
    opened: list = []
    counts: list = []
    for row in pages:
        try:
            candidate = CdpConnection(row.ws_url, timeout=120.0)
        except InjectError as exc:
            print(f"  attach {row.title!r} failed: {exc}")
            continue
        opened.append(candidate)
        try:
            count = int(candidate.call("Runtime.evaluate", {
                "expression": "document.querySelectorAll('.cc-composer').length",
                "returnByValue": True,
            }).get("result", {}).get("value") or 0)
        except (InjectError, TypeError, ValueError):
            count = 0
        counts.append(count)
        print(f"  target {row.title!r} url={row.url[:60]} composer={count}")
    if not opened:
        print("NO ATTACHABLE PAGE")
        return 2
    # A composer may not exist yet even on the right document, so only prefer a page that
    # reports one when another page exists to prefer it over.
    connection = opened[counts.index(max(counts))] if max(counts) else opened[0]
    for extra in opened:
        if extra is not connection:
            try:
                extra.close()
            except Exception:  # noqa: BLE001 - an uncloseable spare must not fail the run
                pass
    print(f"instance pid={process.pid} port={port} pages={len(opened)}")

    def evaluate(expression: str):
        return connection.call("Runtime.evaluate", {"expression": expression, "returnByValue": True})

    def evaluate_async(expression: str):
        return connection.call(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
        )

    def page_state() -> dict:
        try:
            return json.loads(str(evaluate_async(PAGE_JS).get("result", {}).get("value", "{}")))
        except (InjectError, TypeError, ValueError):
            return {}

    def send(text: str) -> str:
        """Type through the Input domain and press Enter: the same trusted gesture the user makes.

        Setting `textarea.value` and dispatching a synthetic input event is NOT the same
        gesture - React owns that field, and a synthetic event can paint a value the send
        handler never reads, which would look like "the host ignored my message".
        """
        deadline_at = time.time() + TEXTAREA_WAIT
        focused = {}
        while time.time() < deadline_at:
            try:
                focused = json.loads(str(evaluate(FOCUS_JS).get("result", {}).get("value", "{}")))
            except (InjectError, TypeError, ValueError):
                focused = {}
            if focused.get("ok"):
                break
            time.sleep(0.5)
        if not focused.get("ok"):
            return f"NO TEXTAREA ({focused.get('textareas')})"
        connection.call("Input.insertText", {"text": text})
        for event in ("keyDown", "keyUp"):
            connection.call("Input.dispatchKeyEvent", {
                "type": event, "key": "Enter", "code": "Enter",
                "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13,
                "text": "\r" if event == "keyDown" else "",
            })
        return "sent"

    def reopen(row: dict) -> dict:
        """Click into a conversation the host has never opened in this process, then read what
        the bridge and the board say about it. This is the user's complaint path: click into an
        old chat and see numbers, not dashes."""
        session_id = str(row.get("session_id") or "")
        expected = int(row.get("tokens_in") or 0) + int(row.get("tokens_out") or 0)
        try:
            # awaitPromise is not optional here: this expression returns a Promise, and a plain
            # evaluate hands back the handle, which reads as an empty object (bit me on the CDP
            # leg already - `WidgetInjector.evaluate()` had the same hard-coded false).
            reply = evaluate_async(OPEN_BY_ID_JS % json.dumps(session_id))
            value = (reply or {}).get("result", {}).get("value")
            if value is None:
                print(f"reopen[{session_id[:8]}]: no value back - {json.dumps(reply)[:300]}")
                return {"ok": False, "reason": "evaluate returned no value"}
            hit = json.loads(str(value))
        except (InjectError, TypeError, ValueError) as exc:
            hit = {"clicked": False, "reason": f"evaluate failed: {exc}"}
        print(f"reopen[{session_id[:8]}]: {json.dumps(hit)} expected transcript total={expected}")
        if not hit.get("clicked"):
            return {"ok": False, "reason": str(hit.get("reason"))}
        switched: dict = {}
        deadline_at = time.time() + 45.0
        while time.time() < deadline_at:
            time.sleep(2.0)
            switched = page_state()
            if switched.get("thread") == session_id[:8]:
                break
        # The board obeys the user's saved layout, and a metric can be in `hidden`. Reading a
        # chip that this layout hides would look like "the feature does not work", so put it
        # back through the widget's own edit API first and say whether we had to.
        try:
            shown = json.loads(str(evaluate(SHOW_SESSION_JS).get("result", {}).get("value", "{}")))
        except (InjectError, TypeError, ValueError) as exc:
            shown = {"wasHidden": None, "error": str(exc)}
        print(f"layout: {json.dumps(shown)[:200]}")
        again = switched.get("stats") or {}
        counters = again.get("tokens") or {}
        total = int(counters.get("input") or 0) + int(counters.get("output") or 0)
        # The carrier pushes on its own tick, but it pushes into whichever window it picks, and a
        # second instance opens several. So the payload the service is serving right now is
        # handed to this page directly - the same bytes, the same `__ccqUpdate` contract, the
        # same version gate - and the reply is printed, because `{ok:false,reason:"version"}`
        # would otherwise look like "the board shows nothing".
        try:
            if not args.hand_push:
                print("hand push disabled: only the carrier's own tick may deliver the table")
            else:
                payload = api("/api/payload", timeout=15.0)
                handed = evaluate(f"JSON.stringify(window.__ccqUpdate({json.dumps(payload)}) || null)")
                print(f"pushed by hand: keys={sorted(payload)} in_map="
                      f"{session_id in (payload.get('conversations') or {})} "
                      f"reply={str((handed or {}).get('result', {}).get('value'))[:80]}")
        except (InjectError, OSError, urllib.error.URLError, ValueError, TypeError) as exc:
            print(f"hand push failed: {exc}")
        seen = [switched.get("chip")]
        deadline_at = time.time() + args.settle
        while time.time() < deadline_at:
            time.sleep(2.0)
            value = page_state().get("chip")
            if value != seen[-1]:
                seen.append(value)
                if value not in (None, "", "0", "—"):
                    break
        # The product promise is what shows on the board, not what the host counters say: a
        # resumed conversation is exactly the case where the counters are empty and the
        # transcript table has to answer instead.
        ok = bool(expected) and bool(seen) and seen[-1] == compact(expected)
        print(f"resumed[{session_id[:8]}]: thread={switched.get('thread')} chip={seen} "
              f"host_counters={total} transcript={expected} requests={row.get('requests')} "
              f"error={switched.get('error')} chips={json.dumps(switched.get('chips'))[:220]} "
              f"layout={json.dumps(switched.get('layout'))[:200]}")
        return {"ok": ok, "total": total, "expected": expected, "seen": seen}

    outcome = 1
    try:
        evaluate("1")
        after = before
        # The thread is created even when no turn is sent: that click is what makes the host
        # build a session, and the session is what loads the mod. Without it the board never
        # mounts and "the readout shows nothing" would be measured as if it were the product.
        clicked, state = find_label(evaluate, NEW_CHAT_PATTERN, args.ready, click=True)
        if not clicked:
            print(f"NO NEW-CHAT CONTROL after {args.ready:.0f}s; labels: {state.get('labels')}")
            return 3
        print(f"clicked {clicked!r}; page: {json.dumps(page_state())[:240]}")
        if args.send:
            time.sleep(2.0)
            print(f"send -> {send(args.prompt)}")

            polls = 0
            deadline = time.time() + args.turn_timeout
            while time.time() < deadline:
                time.sleep(3.0)
                polls += 1
                now = snapshot()
                if now["records_total"] > before["records_total"]:
                    after = now
                    break
                if polls % 5 == 0:
                    print(f"  waiting... {json.dumps(now)}")
        else:
            print("no turn sent: only the resumed-conversation path is being measured")

        print(f"after : {json.dumps(after)}")

        page = page_state()
        print(f"page  : {json.dumps(page)[:760]}")

        checks: list = []
        if args.send:
            # A's acceptance: the row that just landed must name the conversation it came from,
            # and the push must carry that conversation's measured pace. A duration that names
            # no chat can only ever answer "how fast is the account".
            thread = str(page.get("thread") or "")
            table = api("/api/payload", timeout=15.0).get("conversations") or {}
            # The page reports a truncated id (identifiers stay out of tool output), so the
            # lookup has to match on the prefix it actually gives back.
            entry = next(
                (value for key, value in table.items() if key.startswith(thread)), {}
            ) if thread else {}
            measured = int(entry.get("out") or 0), int(entry.get("active_ms") or 0)
            print(f"measured row: thread={thread} out={measured[0]} active_ms={measured[1]} "
                  f"cost={entry.get('cost')} tokens={entry.get('tokens')}")
            checks.append(("the landed call is attributed to its conversation", measured[1] > 0))
            if not (json.loads(str(evaluate(RATE_TITLE_JS).get("result", {}).get("value", "{}")) or "{}")
                    ).get("present", True) and stood_down(modlog, modlog_offset, process.pid):
                print("NOTE: this instance stood down from injecting - another pid already "
                      "holds the carrier claim, so there is no board here to read.")
            rate_note = evaluate(RATE_TITLE_JS)
            print(f"rate chip: {str((rate_note or {}).get('result', {}).get('value'))[:120]}")
            checks.append(("the pace chip reads this conversation's own timing",
                           "载体掐表" in str((rate_note or {}).get("result", {}).get("value", ""))))
            stats = page.get("stats") or {}
            tokens = stats.get("tokens") or {}
            host_total = (tokens.get("input") or 0) + (tokens.get("output") or 0)
            row = transcript_row(str(page.get("thread") or ""))
            transcript_total = int(row.get("tokens_in") or 0) + int(row.get("tokens_out") or 0)
            print(f"compare: host sessionStats={host_total} chip={page.get('chip')!r} "
                  f"transcript={transcript_total} requests={row.get('requests')}")
            checks.append(("live chat is one pool with the transcript",
                           bool(host_total) and host_total == transcript_total))

            # A chip painted `0` or a dash here is not a wrong reading: the board is a poll, and a
            # brand-new conversation genuinely has spent nothing until its first call lands. Watch
            # it converge, so "one cycle behind" can be told apart from "stuck".
            seen = [page.get("chip")]
            settle_deadline = time.time() + args.settle
            while time.time() < settle_deadline:
                time.sleep(2.0)
                value = page_state().get("chip")
                if value != seen[-1]:
                    seen.append(value)
                    if value not in (None, "", "0", "—"):
                        break
            print(f"chip converged: {seen} expected={compact(host_total)!r}")
            checks.append(("the chip catches up to the host counter",
                           bool(seen) and seen[-1] == compact(host_total)))

        if args.reopen:
            target_row = heaviest_row(exclude_prefix=str(page.get("thread") or ""))
            if not target_row:
                print("reopen: the transcript side has no other conversation to open")
            else:
                result = reopen(target_row)
                if result.get("reason"):
                    print(f"reopen blocked: {result['reason']}")
                checks.append(("a reopened conversation shows its transcript total on the board",
                               bool(result.get("ok"))))

        if modlog.exists():
            with modlog.open("r", encoding="utf-8", errors="replace") as handle:
                handle.seek(modlog_offset)
                tail = handle.read()
            usage = [line for line in tail.splitlines() if "USAGE" in line]
            print(f"mod.log USAGE lines ({len(usage)}):")
            for line in usage[-6:]:
                print(f"    {line[:190]}")

        basis = after.get("basis")
        ok_landing = basis not in (None, "none") and after.get("records_total", 0) > before["records_total"]
        if args.send:
            checks.insert(0, ("a row of usage_records landed from the carrier",
                              ok_landing and after.get("newest_entry_type") == "mod"))
        else:
            print(f"not re-sent: the table already holds {after.get('records_total')} "
                  f"row(s) today with basis={basis}")
        print()
        for name, passed in checks:
            print(f"VERDICT {name}: {'PASS' if passed else 'FAIL'}")
        outcome = 0 if checks and all(passed for _, passed in checks) else 1
    finally:
        connection.close()
        if not args.keep:
            teardown()
    return outcome


if __name__ == "__main__":
    raise SystemExit(main())
