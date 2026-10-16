"""Measure the new-chat freeze in an isolated host instance we own end to end.

The user's own Command Code window is never touched: this starts a second instance with its
own --user-data-dir (the app makes no setPath call, and requestSingleInstanceLock keys on the
user data directory, so a separate profile is a separate instance), gives *that* instance a
debugging port on the command line, and drives it over CDP.

Two measurements the carrier mod cannot give:
- **renderer unresponsiveness**, measured directly: a cheap Runtime.evaluate ping each cycle.
  CDP evaluates on the renderer's main thread, so a multi-second gap between replies IS the
  "the window ignored my clicks" number, not a proxy for it.
- **function-level attribution**, from a CPU profile recorded across the click.

    python tools/isolate_host_freeze.py --label first --pre-click "Skip"
    python tools/isolate_host_freeze.py --label plain
    python tools/isolate_host_freeze.py --label off --flag CMD_DISABLE_FILE_WATCHER=1

Every run prints the ping gaps, the self-time table, the profile path, and any mod.log lines
the run produced. The instance is killed by process tree and the temp profile is deleted on the
way out, including on failure.
"""

from __future__ import annotations

import argparse
import atexit
import json
import os
import shutil
import subprocess
import sys
import time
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
from trace_freeze_cdp import report  # noqa: E402

NEW_CHAT_PATTERN = r"new thread|new chat|new session|新对话|新建对话|新建会话|新建线程"

# A copy of the user's own profile is the only way an isolated instance lands on a real project
# folder - and without a project, startProjectWatch returns early and there is no freeze to measure.
# Caches are skipped (size, not signal); locks and the port file are skipped because an inherited
# DevToolsActivePort or Chromium lockfile would make the second instance look or behave broken.
SEED_IGNORE = (
    "Cache", "Code Cache", "GPUCache", "DawnGraphiteCache", "DawnWebGPUCache", "Shared Dictionary",
    "DevToolsActivePort", "lockfile", "Singleton*", "*.LOCK", "Crashpad", "crashdumps",
)

# What the window actually offers, so "no control found" is a diagnosis instead of a dead end.
STATE_JS = r"""
JSON.stringify({
  ready: document.readyState,
  labels: [...document.querySelectorAll('button, a, [role="button"]')]
      .map((n) => (n.textContent || '').trim().slice(0, 34)).filter(Boolean).slice(0, 30),
  inputs: document.querySelectorAll('textarea, [contenteditable="true"]').length,
  text: (document.body && document.body.innerText || '').replace(/\s+/g, ' ').slice(0, 200),
})
"""

# %s receives the label pattern JSON-encoded, so nothing here is interpolated into JS source.
LABEL_JS = r"""
(() => {
  const re = new RegExp(%s, 'i');
  const nodes = [...document.querySelectorAll('button, a, [role="button"]')];
  const hit = nodes.find((n) => re.test((n.textContent || '').trim()));
  return JSON.stringify(hit ? { label: (hit.textContent || '').trim().slice(0, 40) } : { label: null });
})()
"""

CLICK_JS = r"""
(() => {
  const re = new RegExp(%s, 'i');
  const nodes = [...document.querySelectorAll('button, a, [role="button"]')];
  const hit = nodes.find((n) => re.test((n.textContent || '').trim()));
  if (!hit) {
    return JSON.stringify({ label: null });
  }
  hit.click();
  return JSON.stringify({ label: (hit.textContent || '').trim().slice(0, 40) });
})()
"""


# The host exposes getCwd/getAppState on window.electronAPI; without this, "no freeze happened"
# cannot be told apart from "no project was attached, so there was nothing to watch".
CWD_JS = "window.electronAPI && window.electronAPI.getCwd ? window.electronAPI.getCwd() : 'no bridge'"
STATE_APP_JS = r"""
(async () => {
  const api = window.electronAPI || {};
  const out = { bridge: Object.keys(api).slice(0, 40) };
  try {
    const text = JSON.stringify(await api.getAppState());
    out.paths = (text.match(/"[^"]{0,90}GitHub[^"]{0,60}"/g) || []).slice(0, 5);
    out.keys = Object.keys(JSON.parse(text) || {}).slice(0, 25);
  } catch (error) { out.error = String(error); }
  return JSON.stringify(out);
})()
"""


def kill_tree(pid: int) -> None:
    """Kill the whole tree: Electron re-parents renderer/gpu/utility children on plain exit, and a
    leaked instance of a several-hundred-MB app on this 16 GB machine is not acceptable."""
    try:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, timeout=25,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:  # noqa: BLE001 - best-effort teardown; the final line reports the outcome
        pass


def read_state(evaluate) -> dict:
    try:
        return json.loads(str(evaluate(STATE_JS).get("result", {}).get("value", "{}")))
    except (InjectError, TypeError, ValueError):
        return {}


def child_names(pid: int) -> list:
    """Names of the instance's direct children - the trigger proof.

    A new-thread click that does not attach a project watch would show up as "no freeze" and
    look like evidence about the watcher, when it is evidence about nothing. git.exe children on
    the watch path (and a watcher that primed the index, see the log lines) say the path ran.
    """
    query = f"SELECT Name FROM Win32_Process WHERE ParentProcessId={pid}"
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              f"Get-CimInstance -Query '{query}' | ForEach-Object {{ $_.Name }}"],
                             capture_output=True, text=True, timeout=20,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:  # noqa: BLE001 - the probe must never fail the measurement
        return []
    return [line.strip() for line in out.stdout.splitlines() if line.strip()]


def find_label(evaluate, pattern: str, seconds: float, click: bool = False):
    """Find - and optionally click - the first control whose text matches, waiting for it to appear.

    The first-run wizard paints in stages: looking once, seconds after the window opened, finds
    only a loading row, which would wrongly read as "this wizard has no skip control".
    """
    js = (CLICK_JS if click else LABEL_JS) % json.dumps(pattern)
    deadline = time.time() + seconds
    state: dict = {}
    while time.time() < deadline:
        state = read_state(evaluate)
        try:
            found = json.loads(str(evaluate(js).get("result", {}).get("value", "{}")))
        except (InjectError, TypeError, ValueError):
            found = {}
        if found.get("label"):
            return found["label"], state
        time.sleep(0.4)
    return "", state


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", default="plain", help="name for this run's artifacts")
    parser.add_argument("--flag", action="append", default=[], help="ENV=1 to set for this launch (repeatable)")
    parser.add_argument("--pre-click", action="append", default=[],
                        help="label pattern to click before recording (repeatable), for a first-run wizard")
    parser.add_argument("--wait", type=float, default=20.0, help="seconds to watch after the click")
    parser.add_argument("--boot", type=float, default=90.0, help="seconds to wait for the instance")
    parser.add_argument("--ready", type=float, default=75.0, help="seconds to wait for a control to appear")
    parser.add_argument("--ping-every", type=float, default=0.02,
                        help="seconds between renderer pings (the freeze probe itself must not hog the thread)")
    parser.add_argument("--set-cwd", default="",
                        help="attach this project folder through electronAPI.setCwd before clicking")
    parser.add_argument("--then-set-cwd", default="",
                        help="attach this project folder right AFTER the click, then keep probing")
    parser.add_argument("--no-seed", action="store_true", help="start from an empty profile (shows the wizard)")
    args = parser.parse_args()

    exe = find_host_exe()
    if not exe:
        print("HOST EXE NOT FOUND - cannot launch an isolated instance")
        return 2
    temp = Path(os.environ.get("TEMP", "/tmp"))
    profile = temp / f"ccq-isolate-{args.label}"
    scratch = temp / f"ccq-isolate-{args.label}-artifacts"
    shutil.rmtree(profile, ignore_errors=True)
    shutil.rmtree(scratch, ignore_errors=True)
    profile.mkdir(parents=True, exist_ok=True)
    scratch.mkdir(parents=True, exist_ok=True)

    if not args.no_seed:
        source = commandcode_profile_dir()
        if source.exists():
            shutil.copytree(source, profile, ignore=shutil.ignore_patterns(*SEED_IGNORE), dirs_exist_ok=True)
            print(f"seeded profile from {source} (caches, locks and the port file skipped)")

    env = dict(os.environ)
    for name in list(env):
        if name.startswith(("CMD_", "CC_")):
            env.pop(name)  # the launch carries exactly the flags we name, nothing inherited
    for assignment in args.flag:
        key, _, value = assignment.partition("=")
        env[key] = value or "1"

    print(f"launching {exe}")
    print(f"  profile={profile}  flags={args.flag or '(none)'}")
    process = subprocess.Popen(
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
        shutil.rmtree(profile, ignore_errors=True)

    atexit.register(teardown)

    port = 0
    deadline = time.time() + args.boot
    while time.time() < deadline:
        port = devtools_port(profile) or 0
        if port:
            break
        if process.poll() is not None:
            print(f"INSTANCE EXITED EARLY with code {process.returncode} - nothing to measure")
            return 2
        time.sleep(0.5)
    if not port:
        print(f"NO DEBUG PORT after {args.boot:.0f}s")
        return 2
    print(f"  port={port} pid={process.pid}")

    target = None
    for _ in range(40):
        try:
            pages = [t for t in discover_targets(port) if t.ws_url.startswith(f"ws://127.0.0.1:{port}/")]
        except InjectError:
            pages = []
        if pages:
            target = pages[0]
            break
        time.sleep(0.5)
    if target is None:
        print("NO PAGE TARGET - the window never came up")
        return 2
    print(f"  target title={target.title!r} url={target.url[:80]}")

    try:
        connection = CdpConnection(target.ws_url, timeout=120.0)
    except InjectError as exc:
        print(f"ATTACH FAILED: {exc}")
        return 2

    modlog = runtime_dir() / "mod.log"
    modlog_offset = modlog.stat().st_size if modlog.exists() else 0

    def evaluate(expression: str):
        return connection.call("Runtime.evaluate", {"expression": expression, "returnByValue": True})

    def evaluate_async(expression: str):
        return connection.call(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
        )

    def read_cwd() -> str:
        try:
            return str(evaluate_async(CWD_JS).get("result", {}).get("value", ""))
        except InjectError as exc:
            return f"getCwd failed: {exc}"

    gaps: list[float] = []
    result: dict = {}
    try:
        evaluate("1")  # warm the session
        print(f"  visible text: {read_state(evaluate).get('text')!r}")
        print(f"  cwd before: {read_cwd()!r}")
        try:
            print(f"  app state: {str(evaluate_async(STATE_APP_JS).get('result', {}).get('value'))[:400]}")
        except InjectError as exc:
            print(f"  app state unavailable: {exc}")
        for pattern in args.pre_click:
            clicked_label, state = find_label(evaluate, pattern, args.ready, click=True)
            print(f"  pre-click {pattern!r} -> {clicked_label or 'NOT FOUND'}; "
                  f"now {state.get('text')!r}")
            time.sleep(1.5)

        if args.set_cwd:
            call = f"(window.electronAPI && window.electronAPI.setCwd ? window.electronAPI.setCwd({json.dumps(args.set_cwd)}) : 'no bridge').then(() => 'ok')"
            try:
                print(f"  setCwd -> {evaluate_async(call).get('result', {}).get('value')}")
            except InjectError as exc:
                print(f"  setCwd failed: {exc}")
            print(f"  cwd now: {read_cwd()!r}")
            time.sleep(2.0)

        # Wait for the control before recording, so the profile window is the click and not the wizard.
        present, state = find_label(evaluate, NEW_CHAT_PATTERN, args.ready)
        if not present:
            print(f"NO NEW-CHAT CONTROL after {args.ready:.0f}s - labels on the window:")
            print("   ", state.get("labels", []))
            print(f"  visible text: {state.get('text')!r}")
            return 3
        print(f"  new-chat control present: {present!r}")

        connection.call("Profiler.enable")
        connection.call("Profiler.start")
        clicked, _ = find_label(evaluate, NEW_CHAT_PATTERN, 5.0, click=True)
        print(f"  clicked: {clicked!r}")
        if args.then_set_cwd:
            call = f"(window.electronAPI && window.electronAPI.setCwd ? window.electronAPI.setCwd({json.dumps(args.then_set_cwd)}) : 'no bridge').then(() => 'ok')"
            try:
                print(f"  setCwd after the click -> {evaluate_async(call).get('result', {}).get('value')}")
            except InjectError as exc:
                print(f"  setCwd failed: {exc}")
            print(f"  cwd now: {read_cwd()!r}")
        deadline = time.time() + args.wait
        last = time.perf_counter()
        seen_children: dict = {}
        while time.time() < deadline:
            evaluate("performance.now()")
            now = time.perf_counter()
            gaps.append((now - last) * 1000.0)
            last = now
            if int(now) % 2 == 0:
                for name in child_names(process.pid):
                    seen_children[name] = seen_children.get(name, 0) + 1
            time.sleep(args.ping_every)
        result = connection.call("Profiler.stop") or {}
        print(f"  cwd after: {read_cwd()!r}")
        print(f"  children seen during the window: {seen_children or '(none)'}")
        # The instance writes its own log under the temp profile; grab it before teardown deletes it.
        try:
            shutil.copytree(profile / "logs", scratch / "logs", dirs_exist_ok=True)
        except OSError as exc:
            print(f"  could not harvest logs: {exc}")
    finally:
        connection.close()

    data = result.get("profile") or {}
    profile_out = scratch / f"ccq-{args.label}.cpuprofile"
    if data.get("nodes"):
        profile_out.write_text(json.dumps(data), encoding="utf-8")
        print(f"profile saved: {profile_out}")
    else:
        print("EMPTY PROFILE - no samples recorded")

    if gaps:
        ordered = sorted(gaps, reverse=True)
        print(f"\nrenderer ping gaps (n={len(gaps)}), worst ms: {[round(value) for value in ordered[:6]]}")
        print("    the largest gap is how long the window could not answer - that is the freeze")
        report(data, 18)

    if modlog.exists():
        with modlog.open("r", encoding="utf-8", errors="replace") as handle:
            handle.seek(modlog_offset)
            tail = handle.read()
        carried = [line for line in tail.splitlines()
                   if any(key in line for key in ("LOOP_STALL", "LOOP_IDLE", "TICK_SLOW", "LOAD", "SLAVE"))]
        print(f"\nmod.log lines from this run ({len(carried)}):")
        for line in carried[:12]:
            print(f"    {line}")

    host_log = scratch / "logs" / "main.log"
    if host_log.exists():
        lines = host_log.read_text(encoding="utf-8", errors="replace").splitlines()
        hits = [line for line in lines if any(key in line for key in
                ("file-watcher", "thread-index", "file-index", "watcher", "ripgrep", "project"))]
        print(f"\nhost main.log: {len(hits)} of {len(lines)} lines mention the watch/index path")
        for line in hits[:14]:
            print(f"    {line[:170]}")
    else:
        print("\nNO host main.log - the watch path cannot be shown to have run")

    teardown()
    print(f"\nteardown: instance killed, profile removed ({not profile.exists()})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
