"""Run the flag A/B on the user's own host instance, without flags, and leave it running.

The isolated instance proved the subscription path is cheap but could never attach a big project
root, so the decisive cell has to be the real thing: same profile, same remembered project, same
windows. This quits the running instance only when nothing is in flight, relaunches it with every
CMD_/CC_ switch stripped from the environment, attaches through a debugging port passed on the
command line (the shortcut is not touched), and measures while creating threads.

    python tools/run_host_flag_ab.py --threads 4 --seconds-per 12
    python tools/run_host_flag_ab.py --threads 3 --project-substr WinWin

What it prints per thread: the worst interval in which the renderer could not answer (the freeze,
measured directly), plus one CPU profile across all clicks, plus the carrier's own log lines for the
new process - including the FLAGS line that proves which switches were actually present at its start.

It does NOT kill the host at the end: this is the user's window.
"""

from __future__ import annotations

import argparse
import atexit
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.inject import (  # noqa: E402
    CdpConnection,
    InjectError,
    commandcode_profile_dir,
    devtools_port,
    discover_targets,
)
from app.watchdog import find_host_exe  # noqa: E402
from isolate_host_freeze import (  # noqa: E402
    NEW_CHAT_PATTERN,
    SEED_IGNORE,
    find_label,
    kill_tree,
)
from trace_freeze_cdp import report  # noqa: E402

# What counts as "a session is in flight". git.exe and cmd.exe are deliberately NOT in this list:
# the host polls git for project status every few minutes, so treating them as busy made the guard
# refuse almost every real attempt - it protected nothing and blocked the measurement.
BUSY_NAMES = ("node.exe", "opencode", "bash.exe", "sh.exe", "rg.exe", "python.exe", "pythonw.exe",
              "dart.exe", "flutter", "git fsmonitor--daemon")

# Wider than the clicker's selector: what the window actually offers, so a thread row can be
# named in --click without guessing at the app's markup.
ALL_LABELS_JS = r"""
JSON.stringify([...document.querySelectorAll('button, a, [role="button"], [role="listitem"], li, [title]')]
  .map((n) => ((n.textContent || '').trim() + '|' + (n.getAttribute('title') || '')).replace(/\s+/g, ' ').slice(0, 64))
  .filter((s) => s !== '|').slice(0, 90))
"""

APP_STATE_JS = r"""
(async () => {
  const api = window.electronAPI || {};
  if (!api.getAppState) return 'no getAppState';
  const shape = (value, depth) => {
    if (Array.isArray(value)) return depth > 2 ? `array(${value.length})` : value.slice(0, 3).map((item) => shape(item, depth + 1));
    if (value && typeof value === 'object') {
      if (depth > 2) return Object.keys(value).slice(0, 8);
      const out = {};
      for (const key of Object.keys(value).slice(0, 16)) out[key] = shape(value[key], depth + 1);
      return out;
    }
    return typeof value === 'string' ? value.slice(0, 44) : value;
  };
  try { return JSON.stringify(shape(await api.getAppState(), 0), null, 1); }
  catch (error) { return 'getAppState threw: ' + String(error); }
})()
"""

# Sidebar rows are not buttons, so a label clicker cannot reach a conversation. Titles come from
# the app's own state and the deepest element whose text starts with one is what gets clicked.
THREADS_JS = r"""
(async () => {
  const api = window.electronAPI;
  if (!api || !api.getAppState) return '[]';
  const state = ((await api.getAppState()) || {}).state || {};
  return JSON.stringify((state.threads || []).map((t) => ({
    id: t.id, title: String(t.title || '').trim().slice(0, 48),
    messages: Array.isArray(t.messages) ? t.messages.length : t.messages,
    project: t.projectPath, updated: t.updatedAt,
  })));
})()
"""


PROJECTS_JS = r"""
(async () => {
  const api = window.electronAPI;
  if (!api || !api.getAppState) return '[]';
  const state = ((await api.getAppState()) || {}).state || {};
  const listed = (state.projects || []).map((row) => row && row.path).filter(Boolean);
  const expanded = state.expandedProjectPaths || [];
  return JSON.stringify([...new Set([...listed, ...expanded])]);
})()
"""


INSPECT_PORT = 9339


def inspector_url(seconds: float) -> str:
    """Wait for the Node inspector in the host's main process and return its ws url."""
    import urllib.request

    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{INSPECT_PORT}/json/list", timeout=2) as response:
                rows = json.loads(response.read().decode("utf-8", errors="replace"))
            for row in rows if isinstance(rows, list) else []:
                url = str(row.get("webSocketDebuggerUrl") or "")
                if url.startswith(f"ws://127.0.0.1:{INSPECT_PORT}/"):
                    return url
        except Exception:  # noqa: BLE001 - the inspector may not be up yet
            pass
        time.sleep(0.5)
    return ""


def transcript_sizes() -> dict:
    """thread id -> transcript bytes, read straight off ~/.commandcode/projects/<slug>/*.jsonl.

    state.threads lists the *current* project only, and the empty threads created by a test
    switch in milliseconds - the weight the user feels lives in these files, so selection has
    to be driven by their size and not by what the current window happens to show.
    """
    root = Path.home() / ".commandcode" / "projects"
    sizes = {}
    if not root.exists():
        return sizes
    for slug in root.iterdir():
        if not slug.is_dir():
            continue
        for row in slug.glob("*.jsonl"):
            try:
                sizes[row.stem] = {"bytes": row.stat().st_size, "slug": row.parent.name}
            except OSError:
                continue
    return sizes


def slug_matches(slug: str, path: str) -> bool:
    """`d-documents-git-hub-moe-player` is `D:\\Documents\\GitHub\\MoePlayer` with case folds and
    hyphens inserted at camel boundaries - so compare both with every non-alphanumeric removed."""
    flat = lambda value: re.sub(r"[^a-z0-9]", "", value.lower())  # noqa: E731
    return flat(slug) == flat(path)


def open_heaviest(evaluate, evaluate_async, probe, count: int, seconds: float, find) -> list:
    """Switch to the projects with the heaviest transcripts and open their biggest thread."""
    sizes = transcript_sizes()
    if not sizes:
        print("  no transcripts under ~/.commandcode/projects - nothing heavy to open")
        return []
    by_slug: dict = {}
    for tid, meta in sizes.items():
        bucket = by_slug.setdefault(meta["slug"], {"bytes": 0, "ids": {}})
        bucket["bytes"] += meta["bytes"]
        bucket["ids"][tid] = meta["bytes"]
    paths = json.loads(str(evaluate_async(PROJECTS_JS).get("result", {}).get("value", "[]")))
    print(f"  transcripts on disk: {len(sizes)} files in {len(by_slug)} projects")
    results = []
    for slug, bucket in sorted(by_slug.items(), key=lambda kv: -kv[1]["bytes"])[:count]:
        path = next((row for row in paths if slug_matches(slug, row)), None)
        name = Path(path).name if path else slug.rsplit("-", 1)[-1]
        switched, state = find(evaluate, re.escape(name), 10.0, click=True)
        rows = json.loads(str(evaluate_async(THREADS_JS).get("result", {}).get("value", "[]")))
        wanted = sorted(bucket["ids"].items(), key=lambda kv: -kv[1])
        by_id = {row.get("id"): row for row in rows}
        hit_row = next((by_id[tid] for tid, _ in wanted if tid in by_id), None)
        label = f"{name} ({bucket['bytes'] / 1e6:.1f} MB total)"
        if hit_row is None:
            print(f"  {label}: project row {name!r} clicked={bool(switched)}; its heaviest thread "
                  f"is not in the rendered list ({len(rows)} rows) - skipped")
            continue
        mb = bucket["ids"][hit_row["id"]] / 1e6
        raw = evaluate(CLICK_BY_TEXT_JS % json.dumps(hit_row["title"]))
        clicked = json.loads(str(raw.get("result", {}).get("value", "{}")))
        if not clicked.get("clicked"):
            print(f"  {label}: could not click row {hit_row['title']!r}: {clicked.get('why')}")
            continue
        worst, root = probe(seconds)
        results.append((f"{label} / {hit_row['title'][:24]} ({mb:.1f} MB)", root, worst))
        print(f"  opened {hit_row['title']!r} transcript {mb:.1f} MB in {name} -> worst silence {worst}ms")
    return results

CLICK_BY_TEXT_JS = r"""
(() => {
  const want = %s;
  if (!want || want.length < 3) return JSON.stringify({ clicked: false, why: 'title too short' });
  const matches = [...document.querySelectorAll('*')]
      .filter((n) => (n.textContent || '').trim().startsWith(want));
  const target = matches[matches.length - 1];
  if (!target) return JSON.stringify({ clicked: false, why: 'no element starts with that title' });
  target.scrollIntoView({ block: 'center' });
  target.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
  target.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
  target.click();
  return JSON.stringify({ clicked: true, tag: target.tagName, depth: matches.length });
})()
"""


def run(cmd: list, seconds: float = 25.0) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=seconds,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return (out.stdout or "") + (out.stderr or "")
    except Exception as exc:  # noqa: BLE001 - reported, never fatal
        return f"__error__ {exc}"


def host_pids() -> list:
    text = run(["powershell", "-NoProfile", "-Command",
                "Get-CimInstance -Query \"SELECT ProcessId FROM Win32_Process WHERE Name='Command Code.exe'\""
                " | ForEach-Object { $_.ProcessId }"])
    return [int(line.strip()) for line in text.splitlines() if line.strip().isdigit()]


def children_of(pids: list) -> list:
    if not pids:
        return []
    quoted = ",".join(str(p) for p in pids)
    text = run(["powershell", "-NoProfile", "-Command",
                f"Get-CimInstance -Query 'SELECT ProcessId, ParentProcessId, Name FROM Win32_Process' |"
                f" Where-Object {{ {quoted} -contains $_.ParentProcessId }} |"
                " ForEach-Object { $_.ProcessId.ToString() + ' ' + $_.Name }"])
    rows = []
    for line in text.splitlines():
        parts = line.strip().split(" ", 1)
        if len(parts) == 2 and parts[0].isdigit():
            rows.append((int(parts[0]), parts[1]))
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--threads", type=int, default=4, help="new threads to create and measure")
    parser.add_argument("--click", action="append", default=[],
                        help="label patterns to click in order, measuring the silence AFTER each one "
                             "(switching projects is a different path than creating a thread)")
    parser.add_argument("--watch", type=float, default=0.0,
                        help="click nothing and just probe for this many seconds - the user reproduces by hand")
    parser.add_argument("--private-runtime", action="store_true",
                        help="with --isolated: give the copy its own LOCALAPPDATA so its carrier is not "
                             "a stand-by passenger - otherwise the whole carrier work loop (the thing "
                             "under suspicion) never runs and a clean result proves nothing")
    parser.add_argument("--list", action="store_true",
                        help="print every clickable label and the app-state shape, then exit (no clicks)")
    parser.add_argument("--isolated", action="store_true",
                        help="do NOT touch the running instance: start a second one on a seeded temp "
                             "profile with a port, drive that, and kill it at the end")
    parser.add_argument("--open-threads", type=int, default=0,
                        help="open this many EXISTING conversations, heaviest first, measuring each switch")
    parser.add_argument("--open-heaviest", type=int, default=0,
                        help="walk the projects with the biggest transcripts on disk and open their "
                             "heaviest thread, measuring the silence of each switch")
    parser.add_argument("--seconds-per", type=float, default=12.0, help="probe window after each click")
    parser.add_argument("--project-substr", default="",
                        help="before each click, also click a control whose text contains this (attach that root)")
    parser.add_argument("--boot", type=float, default=90.0, help="seconds to wait for the relaunched host")
    parser.add_argument("--main-profile", type=float, default=0.0,
                        help="any positive value: also record the host's MAIN-process CPU profile for "
                             "the duration of this run (the clicks in it are the trigger). Only that "
                             "profile can name the function holding the thread LOOP_STALL measures.")
    parser.add_argument("--attach-only", action="store_true",
                        help="measure the instance that is already running instead of quitting and relaunching")
    args = parser.parse_args()

    exe = find_host_exe()
    profile = commandcode_profile_dir()
    if not exe:
        print("HOST EXE NOT FOUND")
        return 2

    port_file = profile / "DevToolsActivePort"
    port_mtime = port_file.stat().st_mtime if port_file.exists() else 0.0
    iso_dir = None
    private_log = None
    process = None

    if args.attach_only:
        running = host_pids()
        if not running:
            print("NOTHING RUNNING to attach to")
            return 2
        process = type("Attached", (), {"pid": running[0]})()
        port = devtools_port(profile) or 0
        if not port:
            print(f"the running pid={process.pid} has no debugging port - nothing to attach to")
            print("  start it with the flags off and a port first (the non-attach path of this tool does that)")
            return 2
        print(f"attaching to the running instance pid={process.pid} port={port} (no restart)")
        before, launched = running, None
    else:
        launched = None
        iso_dir = None
        if args.isolated:
            iso_dir = Path(os.environ.get("TEMP", "/tmp")) / "ccq-ab-iso"
            shutil.rmtree(iso_dir, ignore_errors=True)
            iso_dir.mkdir(parents=True, exist_ok=True)
            source = commandcode_profile_dir()
            if source.exists():
                shutil.copytree(source, iso_dir, ignore=shutil.ignore_patterns(*SEED_IGNORE), dirs_exist_ok=True)
            profile = iso_dir
            port_file = iso_dir / "DevToolsActivePort"
            port_mtime = 0.0
            before = []
            print(f"isolated: seeded profile at {iso_dir} (the running instance is left alone)")
        else:
            before = host_pids()
            print(f"host pids now: {before or '(none running)'}")
            busy = [f"{pid}:{name}" for pid, name in children_of(before) if name in BUSY_NAMES]
            if busy:
                print(f"REFUSING TO QUIT - something is in flight under the host: {busy}")
                print("  let the run finish (or say so explicitly) and re-run this.")
                return 3

    if before and not args.attach_only:
        for pid in before:
            # taskkill without /F = WM_CLOSE = the app's own quit path, so nothing is truncated.
            print(f"quitting pid={pid}: {run(['taskkill', '/PID', str(pid)]).strip()[:90]}")
        deadline = time.time() + 40
        while time.time() < deadline and host_pids():
            time.sleep(0.5)
        if host_pids():
            print("STILL RUNNING after the close request - not forcing it. Aborting.")
            return 3
        print("  old instance exited cleanly")

    if not args.attach_only:
        env = dict(os.environ)
        stripped = [name for name in env if name.startswith(("CMD_", "CC_"))]
        for name in stripped:
            env.pop(name)
        if args.isolated and args.private_runtime and iso_dir:
            local = iso_dir / "localappdata"
            local.mkdir(parents=True, exist_ok=True)
            env["LOCALAPPDATA"] = str(local)
            private_log = local / "CommandCodeQuota" / "mod.log"
            print(f"  private runtime at {local} - the copy carries for itself, it will not stand by")
        print(f"launching without flags (stripped: {stripped or '(none in this shell)'}); shortcut untouched")

        argv = [exe]
        if args.isolated:
            argv += [f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check"]
        argv += ["--remote-debugging-port=0", "--remote-debugging-address=127.0.0.1"]
        if args.main_profile:
            # The Node inspector in the main process is the only thing that can name the
            # function holding that thread; it is opened on loopback for this launch only.
            argv.append(f"--inspect=127.0.0.1:{INSPECT_PORT}")
        launched = subprocess.Popen(argv, env=env)
        process = launched

        deadline = time.time() + args.boot
        while time.time() < deadline:
            if port_file.exists() and port_file.stat().st_mtime > port_mtime:
                port = devtools_port(profile) or 0
                if port:
                    break
            time.sleep(0.5)
        if not port:
            print(f"NO FRESH DEBUG PORT after {args.boot:.0f}s (pid {process.pid} may still be booting)")
            return 2
        print(f"  pid={process.pid} port={port}")
        if args.isolated:
            def _cleanup(iso: Path = iso_dir, pid: int = process.pid) -> None:
                kill_tree(pid)
                shutil.rmtree(iso, ignore_errors=True)
            # A throw must not leave a several-hundred-MB instance of the user's app running.
            atexit.register(_cleanup)

    target = None
    for _ in range(60):
        try:
            pages = [t for t in discover_targets(port) if t.ws_url.startswith(f"ws://127.0.0.1:{port}/")]
        except InjectError:
            pages = []
        if pages:
            target = pages[0]
            break
        time.sleep(0.5)
    if target is None:
        print("NO PAGE TARGET")
        return 2

    try:
        connection = CdpConnection(target.ws_url, timeout=150.0)
    except InjectError as exc:
        print(f"ATTACH FAILED: {exc}")
        return 2

    def evaluate(expression: str):
        return connection.call("Runtime.evaluate", {"expression": expression, "returnByValue": True})

    def evaluate_async(expression: str):
        return connection.call("Runtime.evaluate",
                               {"expression": expression, "returnByValue": True, "awaitPromise": True})

    def current_cwd() -> str:
        try:
            return str(evaluate_async(
                "window.electronAPI && window.electronAPI.getCwd ? window.electronAPI.getCwd() : 'no bridge'"
            ).get("result", {}).get("value", ""))
        except InjectError as exc:
            return f"(getCwd failed: {exc})"

    def probe(seconds: float) -> tuple:
        """Worst silence, in ms, measured as the delay of a CDP reply.

        Runtime.evaluate runs on the renderer's main thread, so a multi-second gap between two
        pings is that many seconds in which the window could not answer - the symptom itself,
        not a proxy taken from the main process.
        """
        worst = 0.0
        deadline = time.time() + seconds
        last = time.perf_counter()
        while time.time() < deadline:
            evaluate("performance.now()")
            now = time.perf_counter()
            worst = max(worst, (now - last) * 1000.0)
            last = now
            time.sleep(0.02)
        return round(worst), current_cwd()

    per_thread: list = []
    profile_result: dict = {}
    main_profile: dict = {}
    recorder = None
    try:
        evaluate("1")
        print(f"  root at start: {current_cwd()!r}")
        if args.list:
            print("  labels:", str(evaluate(ALL_LABELS_JS).get("result", {}).get("value"))[:2400])
            print("  app state:", str(evaluate_async(APP_STATE_JS).get("result", {}).get("value"))[:2600])
            if args.isolated and iso_dir:
                kill_tree(process.pid)
                shutil.rmtree(iso_dir, ignore_errors=True)
                print(f"  isolated instance torn down (profile removed: {not iso_dir.exists()})")
            print("  (no clicks made, the user's window was not touched)")
            return 0
        connection.call("Profiler.enable")
        connection.call("Profiler.start")
        if args.main_profile:
            url = inspector_url(args.boot)
            if not url:
                print("  NO NODE INSPECTOR - the main-process profile cannot be taken")
            else:
                recorder = CdpConnection(url, timeout=600.0)
                recorder.call("Profiler.enable")
                recorder.call("Profiler.start")
                print(f"  main-process profiler running ({url[:52]}...)")

        if args.watch:
            print(f"  watching {args.watch:.0f}s - switch projects and open conversations now")
            worst, root = probe(args.watch)
            per_thread.append(("manual window", root, worst))
            print(f"  worst silence while you were switching: {worst}ms")

        for index, pattern in enumerate(args.click, 1):
            hit, state = find_label(evaluate, pattern, 10.0, click=True)
            if not hit:
                print(f"  [{index}] {pattern!r} -> NOT FOUND; labels={state.get('labels', [])[:12]}")
                continue
            worst, root = probe(args.seconds_per)
            per_thread.append((f"click {hit}", root, worst))
            print(f"  [{index}] clicked {hit!r} -> root {root!r}, worst silence {worst}ms")

        if args.open_heaviest:
            per_thread.extend(open_heaviest(evaluate, evaluate_async, probe,
                                            args.open_heaviest, args.seconds_per, find_label))

        if args.open_threads:
            listing = json.loads(str(evaluate_async(THREADS_JS).get("result", {}).get("value", "[]")))
            print(f"  threads in state: {len(listing)} (heaviest first below)")
            for row in sorted(listing, key=lambda item: -(item.get("messages") or 0))[:8]:
                print(f"      messages={row.get('messages')} project={row.get('project')} title={row.get('title')!r}")
            chosen = sorted(listing, key=lambda item: -(item.get("messages") or 0))[:args.open_threads]
            for index, row in enumerate(chosen, 1):
                payload = CLICK_BY_TEXT_JS % json.dumps(row.get("title") or "")
                hit: dict = {}
                # Rows paint late; a not-found attempt clicks nothing, so retrying is safe.
                retry = time.time() + 15.0
                while time.time() < retry:
                    hit = json.loads(str(evaluate(payload).get("result", {}).get("value", "{}")))
                    if hit.get("clicked"):
                        break
                    time.sleep(1.5)
                if not hit.get("clicked"):
                    print(f"  [{index}] could not open {row.get('title')!r}: {hit.get('why')}")
                    continue
                worst, root = probe(args.seconds_per)
                per_thread.append((f"open {(row.get('title') or '')[:22]} ({row.get('messages')})", root, worst))
                print(f"  [{index}] opened {row.get('title')!r} messages={row.get('messages')} "
                      f"of project {row.get('project')!r} -> worst silence {worst}ms")

        if not args.click and not args.watch and not args.open_threads and not args.open_heaviest:
            for index in range(args.threads):
                if args.project_substr:
                    # The switch itself is the path the user reported; measuring only the click
                    # that follows it once missed a 7194 ms stall entirely.
                    hit, _ = find_label(evaluate, args.project_substr, 8.0, click=True)
                    worst, root = probe(args.seconds_per)
                    per_thread.append((f"project {hit}", root, worst))
                    print(f"  [{index + 1}] project {hit or 'NOT FOUND'!r} -> root {root!r}, silence {worst}ms")
                clicked, state = find_label(evaluate, NEW_CHAT_PATTERN, args.boot / 4, click=True)
                if not clicked:
                    print(f"  [{index + 1}] no new-thread control; labels={state.get('labels', [])[:12]}")
                    break
                worst, root = probe(args.seconds_per)
                per_thread.append((index + 1, clicked, worst))
                print(f"  [{index + 1}] clicked {clicked!r} -> worst silence {worst}ms")

        profile_result = connection.call("Profiler.stop") or {}
        if recorder is not None:
            main_profile = (recorder.call("Profiler.stop") or {}).get("profile") or {}
        print(f"  root at end: {current_cwd()!r}")
    finally:
        connection.close()
        if recorder is not None:
            try:
                recorder.close()
            except Exception:  # noqa: BLE001 - the recording is already in hand
                pass

    data = profile_result.get("profile") or {}
    out = Path(os.environ.get("TEMP", "/tmp")) / f"ccq-ab-{int(time.time())}.cpuprofile"
    if data.get("nodes"):
        out.write_text(json.dumps(data), encoding="utf-8")
        print(f"profile saved: {out}")
        report(data, 12)
    else:
        print("EMPTY PROFILE")

    print("\nworst silence per thread:", per_thread or "(no clicks landed)")
    print("verdict inputs: a cell is 'frozen' when worst silence reaches ~1000ms or more.")

    if main_profile.get("nodes"):
        main_out = Path(os.environ.get("TEMP", "/tmp")) / f"ccq-main-{int(time.time())}.cpuprofile"
        main_out.write_text(json.dumps(main_profile), encoding="utf-8")
        print(f"\nMAIN-PROCESS profile saved: {main_out}")
        print("    this is the host's main thread - the one LOOP_STALL says was held for seconds")
        report(main_profile, 25)
    elif args.main_profile:
        print("\nNO MAIN-PROCESS PROFILE recorded")

    modlog = private_log or Path(os.environ.get("LOCALAPPDATA", "")) / "CommandCodeQuota" / "mod.log"
    if modlog.exists():
        lines = [l for l in modlog.read_text(encoding="utf-8", errors="replace").splitlines()
                 if str(process.pid) in l]
        print(f"\ncarrier log lines for the new pid ({len(lines)}):")
        for line in lines[-12:]:
            print(f"    {line[:170]}")

    if args.isolated and iso_dir:
        kill_tree(process.pid)
        shutil.rmtree(iso_dir, ignore_errors=True)
        print(f"\nteardown: isolated instance killed, temp profile removed ({not iso_dir.exists()})")
    else:
        print(f"\nleft running: pid={process.pid} (this is the user's window; nothing was killed)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
