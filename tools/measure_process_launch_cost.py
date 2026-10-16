"""Measure what creating a process costs on this machine - the number a freeze theory has to survive.

Command Code's main process spawns git ~57 times a minute (measured: 57 distinct git.exe children
in 60 idle seconds), so if launch cost were abnormal the main thread would be spending a third of
its life inside child_process.spawn. It is not: with this harness idle the trivial launches come out
at 18-31 ms (p50 20 ms), and they stay at 18-26 ms even while six conversations are being created
concurrently. That falsified the "expensive process creation" half of the freeze theory - see
docs/CHAT-SWITCH-FREEZE.zh.md 6d. Keep this tool as the check that re-runs that falsification in 30 s.

Run it twice to compare: once as-is, once with the suspected interceptor gone (Watt/S302 process
injection, or an antivirus real-time scan). Nothing here needs admin, and nothing is installed.

    python tools/measure_process_launch_cost.py
    python tools/measure_process_launch_cost.py --trials 9
    python tools/measure_process_launch_cost.py --watch 70 --interval 3
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

HEALTHY_MS = 30

CASES = (
    ("whoami (tiny native exe)", ["whoami"]),
    ("where.exe (tiny native exe)", ["where", "git"]),
    ("cmd /c ver", ["cmd", "/c", "ver"]),
    ("git --version", ["git", "--version"]),
    ("python -c pass", [sys.executable, "-c", "pass"]),
)


def best_of(command: list, trials: int) -> tuple:
    best, values = 1 << 30, []
    for _ in range(trials):
        started = time.perf_counter()
        try:
            subprocess.run(command, capture_output=True, timeout=30)
        except Exception as exc:  # noqa: BLE001 - a missing binary is a result, not a crash
            return -1, [str(exc)[:40]]
        ms = (time.perf_counter() - started) * 1000.0
        values.append(round(ms))
        best = min(best, ms)
    return round(best), sorted(values)


def host_children_now() -> dict:
    """Children of the *running host*, by name - not every git on the machine.

    Counting all git.exe processes and labelling them the host's would let any other tool (mine,
    in several rounds today) look like host activity, so the census is filtered by parent pid.
    """
    finder = ("Get-CimInstance -Query \"SELECT ProcessId FROM Win32_Process WHERE Name='Command Code.exe'\""
              " | ForEach-Object { $_.ProcessId }")
    found = subprocess.run(["powershell", "-NoProfile", "-Command", finder], capture_output=True, text=True,
                           timeout=25, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    pids = [int(x) for x in found.stdout.split() if x.strip().isdigit()]
    if not pids:
        return {}
    joined = ",".join(str(p) for p in pids)
    script = ("Get-CimInstance -Query \"SELECT ProcessId, ParentProcessId, Name FROM Win32_Process\""
              f" | Where-Object {{ {joined} -contains $_.ParentProcessId }} | ForEach-Object {{ $_.Name }}")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True,
                         timeout=25, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    counts: dict = {}
    for line in out.stdout.splitlines():
        name = line.strip()
        if name:
            counts[name] = counts.get(name, 0) + 1
    return counts


def watch(seconds: float, interval: float) -> int:
    """Launch cost as a time series, next to how many git/cmd children exist at that moment.

    Comparing two single readings cannot tell 'this machine is slow to spawn' from 'spawning is
    slow while something is spawning'. Sampling both in the same instant can.
    """
    rows = []
    deadline = time.time() + seconds
    while time.time() < deadline:
        kids = host_children_now()
        best, _ = best_of(["whoami"], 3)
        rows.append((time.strftime("%H:%M:%S"), best, kids.get("git.exe", 0) + kids.get("cmd.exe", 0)))
        print(f"  {rows[-1][0]}  launch={best:4}ms  git/cmd children now={rows[-1][2]}")
        time.sleep(max(0.0, interval - 0.5))
    if not rows:
        print("no samples")
        return 0
    costs = sorted(row[1] for row in rows)
    busy = [row[1] for row in rows if row[2] > 0]
    quiet = [row[1] for row in rows if row[2] == 0]
    print(f"\np50={costs[len(costs) // 2]}ms  max={costs[-1]}ms  min={costs[0]}ms over {len(rows)} samples")
    if busy and quiet:
        print(f"    while git/cmd children exist: p50={sorted(busy)[len(busy) // 2]}ms ({len(busy)} samples)")
        print(f"    while none exist:            p50={sorted(quiet)[len(quiet) // 2]}ms ({len(quiet)} samples)")
        print("    a wide gap means the cost is caused by concurrent spawning, not by the machine itself")
    else:
        print("    only one of the two states was observed - extend --watch until both appear, or compare")
        print("    a run with the host quit against a run with it running")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trials", type=int, default=5)
    parser.add_argument("--watch", type=float, default=0.0,
                        help="sample launch cost over this many seconds alongside the host's child count")
    parser.add_argument("--interval", type=float, default=2.0, help="seconds between --watch samples")
    args = parser.parse_args()

    if args.watch:
        print(f"watching for {args.watch:.0f}s: one launch timing every {args.interval:.0f}s, with the host's git/cmd children")
        return watch(args.watch, args.interval)

    print(f"process launch cost, best of {args.trials} (healthy Windows: under {HEALTHY_MS} ms)\n")
    worst = 0
    for label, command in CASES:
        best, values = best_of(command, args.trials)
        flag = "OK" if best <= HEALTHY_MS else f"x{best / HEALTHY_MS:.0f}"
        print(f"  {label:32s} {best:6} ms   median~{values[len(values) // 2]:4}  {flag}")
        worst = max(worst, best)
    print()
    if worst <= HEALTHY_MS:
        print("verdict: launching children is cheap here - the freeze is NOT a spawn-cost story.")
    else:
        print(f"verdict: every child process costs ~{worst:.0f} ms here, "
              f"{worst / HEALTHY_MS:.0f}x the healthy figure.")
        print("    A host that spawns git continuously will therefore look 'frozen' no matter what")
        print("    its own code does. Compare with the interceptor/AV disabled, then re-run this.")
    runtime = Path.home() / "AppData" / "Local" / "CommandCodeQuota" / "mod.log"
    if runtime.exists():
        print(f"\nfor the freeze side of the story, grep the carrier log: {runtime}")
        print('    grep -E "LOOP_STALL|PAGE_SLOW|FLAGS" that file')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
