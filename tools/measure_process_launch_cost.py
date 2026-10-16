"""Measure what creating a process costs on this machine, because that number explains the freeze.

Command Code's main process spawns git ~57 times a minute (measured: 57 distinct git.exe children
in 60 idle seconds), and on a healthy Windows box a child process appears in 5-30 ms. Here the
same trivial launches cost 130-550 ms, which turns an "every few seconds, poll git" design into a
main thread that spends about a third of its life inside child_process.spawn - and into the
6.4-8.4 second freeze that lands exactly when a new conversation opens (a burst of spawns).

Run it twice to compare: once as-is, once with the suspected interceptor gone (Watt/S302 process
injection, or an antivirus real-time scan). Nothing here needs admin, and nothing is installed.

    python tools/measure_process_launch_cost.py
    python tools/measure_process_launch_cost.py --trials 9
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trials", type=int, default=5)
    args = parser.parse_args()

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
