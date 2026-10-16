"""Rebuild the per-host-process stall table that §6e of CHAT-SWITCH-FREEZE is built on.

One instance opening 11 views and stalling 10 times, next to another opening 11 views and stalling zero,
is the strongest contrast in the whole investigation - so the table that shows it has to be re-derivable
from the log rather than pasted from a chat. Times print in local time; the log is UTC.

    python tools/stall_history_by_instance.py
    python tools/stall_history_by_instance.py --min-views 1
"""

from __future__ import annotations

import argparse
import datetime
import os
import re
import sys
from pathlib import Path

LINE = re.compile(r"\[(?P<ts>[0-9T:.Z-]+)\]\s+(?P<body>.*)")
INST = re.compile(r"\binst=(\d+)#(\d+)")
MS = re.compile(r"\bms=(\d+)")


def modlog_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "CommandCodeQuota" / "mod.log"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--min-views", type=int, default=2, help="hide instances below this many views")
    parser.add_argument("--stall-ms", type=int, default=2500, help="LOOP_STALL floor (IGNORE_IDLE excluded)")
    args = parser.parse_args()

    log = modlog_path()
    if not log.exists():
        print(f"no carrier log at {log}")
        return 2

    first: dict[str, datetime.datetime] = {}
    views: dict[str, int] = {}
    slaves: dict[str, int] = {}
    stalls: dict[str, list] = {}
    skipped_idle = 0

    for raw in log.read_text(encoding="utf-8", errors="replace").splitlines():
        line = LINE.match(raw)
        if not line:
            continue
        stamp = datetime.datetime.strptime(line.group("ts"), "%Y-%m-%dT%H:%M:%S.%fZ")
        body = line.group("body")
        match = INST.search(body)
        if not match:
            continue
        pid = match.group(1)
        first.setdefault(pid, stamp)
        views[pid] = max(views.get(pid, 0), int(match.group(2)))
        if body.startswith("SLAVE"):
            slaves[pid] = slaves.get(pid, 0) + 1
        if body.startswith("LOOP_STALL"):
            ms = int(MS.search(body).group(1))
            if ms >= args.stall_ms and ms < 60_000:
                stalls.setdefault(pid, []).append((stamp, ms))
            elif ms >= 60_000:
                skipped_idle += 1  # a late tick over 60 s is LOOP_IDLE now; old lines were sleeps

    print(f"{log}  (local times, log is UTC+8; LOOP_STALL is written by the leader view, #1)")
    print(f'{"pid":<8} {"boot":<15} {"views":>5} {"SLAVE":>6} {"stalls":>6}  offset of each stall from that boot (minutes)')
    for pid in sorted(first, key=lambda key: first[key]):
        if views.get(pid, 0) < args.min_views:
            continue
        base = first[pid]
        rows = stalls.get(pid, [])
        offsets = ", ".join(f"+{(stamp - base).total_seconds() / 60:.1f}" for stamp, _ in rows) or "-"
        hours = rows[0][0] - base if rows else None
        print(f"{pid:<8} {(base + datetime.timedelta(hours=8)).strftime('%m-%d %H:%M:%S'):<15} "
              f"{views.get(pid, 0):>5} {slaves.get(pid, 0):>6} {len(rows):>6}  {offsets[:110]}")
    total = sum(len(v) for v in stalls.values())
    clean = [pid for pid in first if views.get(pid, 0) >= args.min_views and not stalls.get(pid)]
    print(f"\nstalls counted: {total} (floor {args.stall_ms} ms) over {len(stalls)} processes; "
          f"{len(clean)} processes with >= {args.min_views} views never stalled: {sorted(clean, key=lambda p: first[p])}")
    if skipped_idle:
        print(f"skipped {skipped_idle} ancient line(s) over 60 s - those were sleeps, logged as LOOP_STALL "
              f"before LOOP_IDLE existed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
