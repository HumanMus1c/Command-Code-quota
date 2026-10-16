"""Correlate a host freeze with what the machine is doing at that instant.

The carrier writes LOOP_STALL (main thread held) and PAGE_SLOW (the page could not answer) with
timestamps; this watches that log and, the moment such a line appears, takes one census of the
host's children (with their start times) **and of physical free memory and commit headroom**.
Every five seconds the same census runs as a baseline - without it "git was running" or "memory
was low" would look like a cause simply because those things are true most of the time.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

STALL_PATTERN = re.compile(r"\[(\d{4}-\d{2}-\d{2}T[\d:.]+Z)\] (LOOP_STALL|LOOP_IDLE|PAGE_SLOW|TICK_SLOW|STAMP_SLOW) ms=(\d+)")
INTERESTING = re.compile(r"Command Code|git|node|bash|rg|python|conhost|cmd", re.I)


VIEW_PATTERN = re.compile(r"inst=(\d+#\d+)")


def log_path() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "CommandCodeQuota" / "mod.log"


def powershell(script: str) -> str:
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                             capture_output=True, text=True, timeout=25,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return out.stdout or ""
    except Exception:  # noqa: BLE001 - the observer must never become the thing measured
        return ""


FIND_HOST = (
    "Get-CimInstance -Query \"SELECT ProcessId FROM Win32_Process WHERE Name='Command Code.exe'\""
    " | ForEach-Object { $_.ProcessId }"
)


def host_pids() -> list:
    return [int(x) for x in powershell(FIND_HOST).split() if x.strip().isdigit()]


MEM_SCRIPT = (
    "$os = Get-CimInstance Win32_OperatingSystem; "
    "$os.FreePhysicalMemory/1MB ; ($os.TotalVirtualMemorySize - $os.FreeVirtualMemory)/1GB ; $os.TotalVisibleMemorySize/1MB"
)


def memory() -> str:
    """`freeGB/totalGB commitUsedGB` - the number that decides a paging story."""
    raw = powershell(MEM_SCRIPT).split()
    try:
        free, commit_used, total = (float(x) for x in raw[:3])
    except (ValueError, IndexError):
        return "mem=?"
    return f"free={free:.1f}/{total:.1f}GB commit={commit_used:.1f}GB"


def census(pids: list) -> list:
    """The host's children, with the second they started - one query, no loops."""
    if not pids:
        return []
    joined = ",".join(str(p) for p in pids)
    script = (
        "Get-CimInstance -Query \"SELECT ProcessId, ParentProcessId, Name, CreationDate FROM Win32_Process\""
        f" | Where-Object {{ {joined} -contains $_.ParentProcessId }} |"
        " ForEach-Object { $_.ProcessId.ToString() + '|' + $_.Name + '|' + $_.CreationDate.ToString('HH:mm:ss') }"
    )
    rows = []
    for line in powershell(script).splitlines():
        parts = line.strip().split("|")
        if len(parts) == 3 and parts[0].isdigit():
            rows.append((parts[1], parts[2]))
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", default=180.0, type=float)
    parser.add_argument("--baseline-every", default=5.0, type=float,
                        help="seconds between baseline censuses; each one enumerates every process, so a "
                             "long recording on a 16 GB machine should sample it slower, not faster")
    args = parser.parse_args()

    path = log_path()
    if not path.exists():
        print(f"no carrier log at {path} - the readout service or the mod is not running")
        return 2
    offset = path.stat().st_size
    pids = host_pids()
    print(f"watching {path.name} for {args.seconds:.0f}s; host pids={pids}")
    print("switch and create conversations while this runs - nothing here touches the app\n")

    events = []
    series: list = []
    # A window in which nobody created a view proves nothing about stalls. Count the views, so
    # "zero stalls" can never again be read as "no stalls happen" (this cost two rounds today).
    seen_views: set = set()
    triggers: list = []
    baseline = {"ticks": 0, "with_git": 0, "names": {}}
    last_census = 0.0
    deadline = time.time() + args.seconds
    while time.time() < deadline:
        try:
            size = path.stat().st_size
        except OSError:
            size = offset
        if size > offset:
            # Binary from end to end: a text handle's tell() is not a byte offset, and mixing
            # the two silently skips or re-reads part of a line.
            with path.open("rb") as handle:
                handle.seek(offset)
                blob = handle.read()
            offset += len(blob)
            chunk = blob.decode("utf-8", errors="replace")
            for line in chunk.splitlines():
                view = VIEW_PATTERN.search(line)
                if view and view.group(1) not in seen_views:
                    seen_views.add(view.group(1))
                    triggers.append((time.strftime("%H:%M:%S"), view.group(1), line[:60]))
                match = STALL_PATTERN.search(line)
                if not match:
                    continue
                at, kind, ms = match.groups()
                kids = census(host_pids() or pids)
                events.append((at, kind, int(ms), kids))
                shown = ", ".join(f"{name}@{started}" for name, started in kids if INTERESTING.search(name)) or "(no children)"
                print(f"  {at}  {kind} ms={ms}  {memory()}\n      children then: {shown}")
        if time.time() - last_census >= args.baseline_every:
            last_census = time.time()
            kids = census(host_pids() or pids)
            baseline["ticks"] += 1
            if any(name in ("git.exe", "cmd.exe") for name, _ in kids):
                baseline["with_git"] += 1
            for name, _ in kids:
                baseline["names"][name] = baseline["names"].get(name, 0) + 1
            try:
                free_gb = float(powershell(
                    "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory/1MB").strip() or "nan")
            except ValueError:
                free_gb = float("nan")
            series.append((time.strftime("%H:%M:%S"), free_gb,
                           sum(1 for name, _ in kids if name in ("git.exe", "cmd.exe"))))

    print(f"new views during the window (the trigger): {len(triggers)}")
    for stamp, token, line in triggers[:10]:
        print(f"    {stamp}  {token}  {line}")
    if not triggers:
        print("    NONE - nobody created or attached a conversation, so the stall count below means nothing")
    print(f"stalls captured: {len(events)}")
    for at, kind, ms, kids in events:
        git = [started for name, started in kids if name == "git.exe"]
        print(f"    {at} {kind} ms={ms} git_children={len(git)} started={git}")
    if series:
        free_values = [item[1] for item in series]
        starved = [row for row in series if row[1] < 1.5]
        print(f"memory over the window: free {min(free_values):.1f} GB .. {max(free_values):.1f} GB, "
              f"{len(starved)} of {len(series)} samples under 1.5 GB free")
        for stamp, free_gb, shells in series[:6]:
            print(f"    {stamp} free={free_gb:.1f}GB shell_children={shells}")
    if baseline["ticks"]:
        print(f"baseline over {baseline['ticks']} samples: git/cmd present in "
              f"{baseline['with_git']} ({100 * baseline['with_git'] // baseline['ticks']}%), "
              f"names={json.dumps(baseline['names'])}")
    else:
        print("baseline: no samples (host not running?)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
