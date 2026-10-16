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
from isolate_host_freeze import NEW_CHAT_PATTERN, find_label, read_state  # noqa: E402
from trace_freeze_cdp import report  # noqa: E402

BUSY_NAMES = ("node.exe", "git.exe", "bash.exe", "rg.exe", "python.exe", "pythonw.exe", "sh.exe")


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
    parser.add_argument("--seconds-per", type=float, default=12.0, help="probe window after each click")
    parser.add_argument("--project-substr", default="",
                        help="before each click, also click a control whose text contains this (attach that root)")
    parser.add_argument("--boot", type=float, default=90.0, help="seconds to wait for the relaunched host")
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
        before = host_pids()
        print(f"host pids now: {before or '(none running)'}")
        busy = [f"{pid}:{name}" for pid, name in children_of(before) if name in BUSY_NAMES]
        if busy:
            print(f"REFUSING TO QUIT - something is in flight under the host: {busy}")
            print("  let the run finish (or say so explicitly) and re-run this.")
            return 3
        launched = None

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
        print(f"launching without flags (stripped: {stripped or '(none in this shell)'}); shortcut untouched")

        launched = subprocess.Popen(
            [exe, "--remote-debugging-port=0", "--remote-debugging-address=127.0.0.1"], env=env)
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

    per_thread: list = []
    profile_result: dict = {}
    try:
        evaluate("1")
        print(f"  root at start: {current_cwd()!r}")
        connection.call("Profiler.enable")
        connection.call("Profiler.start")
        for index in range(args.threads):
            if args.project_substr:
                hit, state = find_label(evaluate, args.project_substr, 8.0, click=True)
                print(f"  [{index + 1}] project click {args.project_substr!r} -> "
                      f"{hit or ('NOT FOUND; labels=' + str(state.get('labels', [])[:8]))}")
                time.sleep(2.0)
                print(f"      root now: {current_cwd()!r}")
            clicked, state = find_label(evaluate, NEW_CHAT_PATTERN, args.boot / 4, click=True)
            if not clicked:
                print(f"  [{index + 1}] no new-thread control; labels={state.get('labels', [])[:8]}")
                break
            worst = 0.0
            deadline = time.time() + args.seconds_per
            last = time.perf_counter()
            while time.time() < deadline:
                evaluate("performance.now()")
                now = time.perf_counter()
                worst = max(worst, (now - last) * 1000.0)
                last = now
                time.sleep(0.02)
            per_thread.append((index + 1, clicked, round(worst)))
            print(f"  [{index + 1}] clicked {clicked!r} -> worst renderer silence {worst:.0f}ms")
        profile_result = connection.call("Profiler.stop") or {}
        print(f"  root at end: {current_cwd()!r}")
    finally:
        connection.close()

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

    modlog = Path(os.environ.get("LOCALAPPDATA", "")) / "CommandCodeQuota" / "mod.log"
    if modlog.exists():
        lines = [l for l in modlog.read_text(encoding="utf-8", errors="replace").splitlines()
                 if str(process.pid) in l]
        print(f"\ncarrier log lines for the new pid ({len(lines)}):")
        for line in lines[-12:]:
            print(f"    {line[:170]}")

    print(f"\nleft running: pid={process.pid} (this is the user's window; nothing was killed)")
    atexit.register(lambda: None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
