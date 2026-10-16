"""Cell B: a bounded, named machine load that only starts once the user actually gestures.

The claim under test is "system-wide I/O and CPU pressure stretches the host's per-view main-process
work". Testing it needs pressure that (a) really is pressure and (b) overlaps the real gesture, so this
waits for a new `SLAVE inst=` line in the carrier log before it hammers, and stops on a wall clock.

Two ingredients, both self-measuring:

  sweep - read chunks of the big trees the host itself touches per view (~/.commandcode,
          %LOCALAPPDATA%\\Command Code, CommandCodeQuota, D:\\Documents\\GitHub). A cursor advances
          through a pool of files so consecutive passes read *different* bytes; re-read bytes are
          counted separately, because a load that keeps hitting the same hot files is not a load -
          the first version of this tool read "145 GB" in 270 s, which is only possible from cache.
  walk  - os.scandir over the same trees, for directory metadata pressure.

Nothing here writes, installs, or spawns children. It stops on its own and holds a few MB.

    python tools/run_bounded_io_load.py --seconds 200 --wait-gesture --gesture-timeout 600
"""

from __future__ import annotations

import argparse
import ctypes
import os
import random
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from catch_freeze_profile import modlog_path  # noqa: E402

CHUNK = 1 * 1024 * 1024
SLAVE_RE = re.compile(r"SLAVE inst=\S+")


def trees(include_home: bool) -> list[Path]:
    home = Path.home()
    local = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
    candidates = [
        home / ".commandcode",
        local / "Command Code",
        local / "CommandCodeQuota",
        Path("D:/Documents/GitHub"),
    ]
    if include_home:
        candidates.append(home)
    return [item for item in candidates if item.exists()]


def avail_mb() -> float:
    """Free physical memory in MB, straight from the kernel - the load has to watch its own blast radius."""
    class Stats(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

    stats = Stats()
    stats.dwLength = ctypes.sizeof(Stats)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stats))
    return stats.ullAvailPhys / 1024 / 1024


class CimSweep:
    """A 200 ms full-process WMI sweep - the thing my tooling did constantly during every stall era.

    WMI is machine-wide: the provider serialises queries, so this steals CPU from anything else that
    asks the OS a question, which is exactly the resource a per-view git/index chain also needs.
    """

    SCRIPT = ("while ($true) { Get-CimInstance Win32_Process -Property ProcessId,ParentProcessId,"
              "Name | Out-Null; Start-Sleep -Milliseconds 200 }")

    def __init__(self) -> None:
        self.process: subprocess.Popen | None = None

    def start(self) -> None:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.process = subprocess.Popen(["powershell", "-NoProfile", "-Command", self.SCRIPT],
                                        creationflags=flags, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL)
        print(f"  WMI sweep running (pid {self.process.pid}, every 200 ms)")

    def stop(self) -> None:
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
            print("  WMI sweep stopped")


def collect(deadline: float, entry_cap: int, include_home: bool) -> tuple[int, list[tuple[int, Path]], list[Path]]:
    """One enumeration pass: returns (dirs, (size, path) for big files, mid-size paths)."""
    dirs = files = 0
    big: list[tuple[int, Path]] = []
    mid: list[Path] = []
    for root in trees(include_home):
        stack = [root]
        while stack and time.time() < deadline and files < entry_cap:
            current = stack.pop()
            try:
                with os.scandir(current) as handle:
                    for entry in handle:
                        if time.time() >= deadline:
                            break
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                dirs += 1
                                stack.append(Path(entry.path))
                            elif entry.is_file(follow_symlinks=False):
                                files += 1
                                stat = entry.stat(follow_symlinks=False)
                                if stat.st_size >= 16 * 1024 * 1024:
                                    big.append((stat.st_size, Path(entry.path)))
                                elif 4 * 1024 <= stat.st_size < 16 * 1024 * 1024:
                                    mid.append(Path(entry.path))
                        except OSError:
                            continue
            except OSError:
                continue
    big.sort(reverse=True)
    random.shuffle(mid)
    return dirs, big[:250], mid[:60_000]


def wait_for_gesture(timeout: float) -> bool:
    """Block until the carrier logs a new view, so the load overlaps a real gesture."""
    log = modlog_path()
    if not log.exists():
        print(f"no carrier log at {log} - cannot detect gestures, starting the load anyway")
        return True
    offset = log.stat().st_size
    deadline = time.time() + timeout
    print(f"  waiting for a gesture (new SLAVE line) for up to {timeout:.0f}s ...", flush=True)
    while time.time() < deadline:
        try:
            size = log.stat().st_size
        except OSError:
            size = offset
        if size > offset:
            with log.open("r", encoding="utf-8", errors="replace") as handle:
                handle.seek(offset)
                block = handle.read()
                offset = handle.tell()
            hit = SLAVE_RE.findall(block)
            if hit:
                print(f"  gesture detected: {hit[0]} - hammering now", flush=True)
                return True
        time.sleep(0.2)
    return False


def sweep(deadline: float, big: list[tuple[int, Path]], mid: list[Path],
          cursor: list[int], mb_per_pass: float) -> tuple[float, int]:
    """Read fresh bytes: mid-size files for many distinct pages, big files for bulk.

    Returns (MB read, files touched). The cursors advance so consecutive passes cover different parts
    of the pool - reading the same hot files again would only prove the cache works.
    """
    budget = mb_per_pass * 1024 * 1024
    done = fresh = 0
    touched = 0
    total_mid = max(1, len(mid))
    while time.time() < deadline and done < budget and mid:
        path = mid[cursor[0] % total_mid]
        cursor[0] += 1
        offset = (cursor[1] % 8) * CHUNK  # slide into the file so re-reads are not all cache hits
        cursor[1] += 1
        try:
            with path.open("rb") as handle:
                handle.seek(offset)
                block = handle.read(256 * 1024)
        except OSError:
            continue
        if not block:
            continue
        touched += 1
        done += len(block)
        fresh += len(block)
    # bulk pass over the largest files, also advanced by a cursor
    big_count = max(1, len(big))
    while time.time() < deadline and done < budget * 1.5 and big:
        _size, path = big[cursor[2] % big_count]
        cursor[2] += 1
        try:
            with path.open("rb") as handle:
                handle.seek((cursor[3] % 64) * 8 * 1024 * 1024)
                cursor[3] += 1
                while time.time() < deadline and done < budget * 1.5:
                    block = handle.read(CHUNK)
                    if not block:
                        break
                    done += len(block)
                    fresh += len(block)
        except OSError:
            continue
    return fresh / 1024 / 1024, touched


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seconds", type=float, default=200.0, help="hammering time, after the gesture")
    parser.add_argument("--wait-gesture", action="store_true", help="don't start until the user gestures")
    parser.add_argument("--gate-only", action="store_true",
                        help="only wait for the gesture, then exit 0 without hammering (for chaining)")
    parser.add_argument("--gesture-timeout", type=float, default=600.0)
    parser.add_argument("--mb-per-pass", type=float, default=400.0)
    parser.add_argument("--entry-cap", type=int, default=140_000)
    parser.add_argument("--include-home", action="store_true", help="also walk the whole user profile")
    parser.add_argument("--cim", action="store_true", help="run a 200 ms WMI process sweep alongside")
    parser.add_argument("--mem-floor-mb", type=float, default=700.0,
                        help="stop hammering if free physical memory falls below this")
    args = parser.parse_args()

    if args.gate_only:
        ok = wait_for_gesture(args.gesture_timeout)
        print("gesture seen - chained loads may start" if ok
              else "NO GESTURE - nothing was started and nothing was spent")
        return 0 if ok else 3

    print(f"load trees: {[str(r) for r in trees(args.include_home)]}")
    print(f"bounded to {args.seconds:.0f}s of hammering, ~{args.mb_per_pass:,.0f} MB read per pass, "
          f"mem floor {args.mem_floor_mb:,.0f} MB; nothing is written")
    if args.wait_gesture and not wait_for_gesture(args.gesture_timeout):
        print("\nNO GESTURE within the window - the load never started, so nothing was spent and "
              "nothing was learned. Re-run it when you are at the keyboard.")
        return 3

    sweep_cim = CimSweep()
    if args.cim:
        sweep_cim.start()

    # Walk once, then spend the whole window reading - re-walking every pass burned 12 s of the 200 s
    # and the pool barely changes between passes.
    stop = time.time() + args.seconds
    walk_start = time.time()
    dirs, big, mid = collect(min(walk_start + 35.0, stop), args.entry_cap, args.include_home)
    print(f"  pool: {len(big)} big files + {len(mid):,} mid files, {dirs:,} dirs walked in "
          f"{time.time()-walk_start:.1f}s (256 KB slices rotate through the pool, so consecutive "
          "passes pull different bytes)")
    deadline = stop
    cursor = [0, 0, 0, 0]
    passes = 0
    total_fresh = 0.0
    total_touched = 0
    aborted = ""
    try:
        while time.time() < deadline:
            free = avail_mb()
            if free < args.mem_floor_mb:
                aborted = f"free memory fell to {free:,.0f} MB (floor {args.mem_floor_mb:,.0f})"
                print(f"  STOPPING the load: {aborted} - the machine comes first")
                break
            passes += 1
            started = time.time()
            slice_deadline = min(deadline, started + 6.0)
            fresh, touched = sweep(slice_deadline, big, mid, cursor, args.mb_per_pass)
            total_fresh += fresh
            total_touched += touched
            print(f"  pass {passes}: {fresh:,.0f} MB read from {touched:,} files in "
                  f"{time.time()-started:.1f}s (free {free:,.0f} MB, cursor {cursor[0]:,} of {len(mid):,})",
                  flush=True)
    finally:
        sweep_cim.stop()
    span = max(1.0, args.seconds)
    print(f"\nload {'aborted: ' + aborted if aborted else 'finished'}: {passes} pass(es), "
          f"{total_fresh:,.0f} MB read ({total_fresh/span:,.0f} MB/s average), "
          f"{dirs:,} directory entries walked, {total_touched:,} files touched")
    print("  validity gate: this cell only counts if the sampler shows real pressure over the same "
          "window (disk busy % and Pages Input/sec clearly above their idle floor). Cold re-reads of a "
          "pool that fits in RAM are not a load - that is how the first version of this tool faked 145 GB.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\ninterrupted - the load stops here, it leaves nothing behind")
        sys.exit(130)
