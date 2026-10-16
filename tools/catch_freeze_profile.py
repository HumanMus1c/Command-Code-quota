"""Catch a main-process CPU profile of the user's own host, during a freeze the user causes.

Every cell measured so far was driven by this harness, and all of them stayed under 800 ms - which
is why "the freeze is X" claims keep dying. The missing observation is the real one: the user switching
or opening a conversation in their long-running window, with the profiler already running. This tool
waits for the carrier's own `LOOP_STALL` line to appear in mod.log and keeps the profile chunk that
covered it, so nobody has to time a button press against a stopwatch.

    python tools/catch_freeze_profile.py --probe           # 8 s sanity check, no freeze needed
    python tools/catch_freeze_profile.py --seconds 300     # arm it, then use the app normally

Requirements: the host was started with `--inspect=127.0.0.1:9339`. The instance relaunched by
`run_host_flag_ab.py` already has it; otherwise one restart is needed and this tool says so.

What it deliberately does not do: it never clicks, never types, never restarts. It reads a debugger
port and a log file. The profiler itself costs about 1 % of the main thread with a 1 ms sampling
interval - small, but not zero, so a stall recorded here is "a stall that happened while a profiler
was attached", which is stated in the output.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.inject import CdpConnection  # noqa: E402
from run_host_flag_ab import inspector_url  # noqa: E402
from trace_freeze_cdp import report  # noqa: E402

STALL_RE = re.compile(r"\[(?P<ts>[^\]]+)\]\s+LOOP_STALL ms=(?P<ms>\d+)")
# A negative window is only worth something if the gesture that should trigger the freeze actually
# happened inside it, so count the carrier's own lines: FLAGS is once per host process, SLAVE is once
# per conversation view attached, PAGE_SLOW is the renderer failing to answer a write in time.
TRIGGER_RE = re.compile(r"\b(SLAVE|FLAGS|PAGE_SLOW)\b")
SAMPLE_US = 1_000


def modlog_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "CommandCodeQuota" / "mod.log"


def read_window(log: Path, offset: int, threshold: float) -> tuple[list[dict], list[str], int, int]:
    """Return (stalls, trigger lines, lines appended, new offset) for what was written since `offset`."""
    try:
        size = log.stat().st_size
    except OSError:
        return [], [], 0, offset
    if size < offset:  # rotated or truncated: restart from the beginning of the file
        offset = 0
    if size == offset:
        return [], [], 0, offset
    with log.open("r", encoding="utf-8", errors="replace") as handle:
        handle.seek(offset)
        block = handle.read()
        new_offset = handle.tell()
    stalls = [
        {"at": match.group("ts"), "ms": int(match.group("ms")), "line": match.group(0).strip()}
        for match in STALL_RE.finditer(block)
        if int(match.group("ms")) >= threshold
    ]
    lines = [line.strip() for line in block.splitlines() if line.strip()]
    triggers = [line[:170] for line in lines if TRIGGER_RE.search(line)]
    return stalls, triggers, len(lines), new_offset


def context_lines(log: Path, needle_ts: str, window: int = 4000) -> list[str]:
    """Print the lines that share the log region around a stall, newest needle first."""
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    lines = text.splitlines()
    index = max((i for i, line in enumerate(lines) if needle_ts in line), default=-1)
    if index < 0:
        return []
    return lines[max(0, index - 12): index + 3]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seconds", type=float, default=300.0, help="total arming window")
    parser.add_argument("--chunk", type=float, default=25.0, help="profile length to keep")
    parser.add_argument("--threshold", type=float, default=2500.0, help="LOOP_STALL ms that counts")
    parser.add_argument("--probe", action="store_true", help="record one short profile and stop")
    parser.add_argument("--out", default="", help="where to write the .cpuprofile")
    args = parser.parse_args()

    log = modlog_path()
    print(f"carrier log: {log} ({'exists' if log.exists() else 'MISSING - the mod is not loaded'})")
    url = inspector_url(3.0 if args.probe else 2.0)
    if not url:
        print("NO NODE INSPECTOR on 127.0.0.1:9339 - the running host was not started with --inspect.")
        print("To get one: python tools/run_host_flag_ab.py --threads 0")
        print("(it checks the busy guard, closes the instance with WM_CLOSE, relaunches with --inspect "
              "and a port, clicks nothing, and leaves it running)")
        return 2

    offset = log.stat().st_size if log.exists() else 0
    stamp = int(time.time())
    out = Path(args.out or Path(os.environ.get("TEMP", ".")) / f"ccq-catch-{stamp}.cpuprofile")

    chunk = min(args.chunk, 8.0) if args.probe else args.chunk
    deadline = time.time() + (chunk + 2 if args.probe else args.seconds)
    connection = CdpConnection(url, timeout=900.0)
    connection.call("Profiler.enable")
    connection.call("Profiler.setSamplingInterval", {"interval": SAMPLE_US})
    print(f"attached to the main process (sampling {SAMPLE_US} us, chunk {chunk:.0f} s)")
    previous: dict = {}
    note = "profiler was attached while this ran"
    captured: list[dict] = []
    seen_triggers: list[str] = []
    seen_lines = 0

    try:
        while time.time() < deadline:
            connection.call("Profiler.start")
            slice_end = time.time() + chunk
            hit: list[dict] = []
            while time.time() < slice_end:
                time.sleep(0.25)
                found, triggers, appended, offset = read_window(log, offset, args.threshold)
                hit.extend(found)
                seen_triggers.extend(triggers)
                seen_lines += appended
            profile = (connection.call("Profiler.stop") or {}).get("profile") or {}
            if args.probe:
                previous = profile
                break
            if hit:
                captured = hit
                previous = profile
                break
            if profile.get("nodes"):
                previous = profile
            print(f"  {chunk:.0f} s, no stall over {args.threshold:.0f} ms yet "
                  f"(triggers seen in this chunk: {len(triggers)}, total {len(seen_triggers)})", flush=True)
    except Exception as exc:  # noqa: BLE001 - losing the debugger must not lose the profile
        print(f"  inspector lost mid-run: {str(exc)[:160]}")
    finally:
        try:
            connection.call("Profiler.disable")
        except Exception:  # noqa: BLE001 - best effort on a debugger we do not own
            pass

    if not (previous.get("nodes")):
        print("nothing to write (no profile captured)")
        return 1

    out.write_text(json.dumps(previous), encoding="utf-8")
    print(f"\nwrote {out} ({out.stat().st_size:,} bytes) - {note}")
    for row in captured:
        print(f"  stall at {row.get('at')} ms={row.get('ms')}")
        for line in context_lines(log, str(row.get("at", ""))):
            print(f"    | {line[:170]}")
    views = sorted({str(row.split("inst=", 1)[1].split()[0]) for row in seen_triggers if "inst=" in row})
    print(f"\ncarrier lines appended in this window: {seen_lines}; "
          f"trigger lines: {len(seen_triggers)}; views seen: {views or 'NONE'}")
    for row in seen_triggers[:6]:
        print(f"    > {row[:170]}")
    if not captured:
        if views:
            print("  the gesture DID happen and no stall over the threshold was recorded: the main thread "
                  "stayed responsive while you switched - so LOOP_STALL is not your freeze, look at the "
                  "renderer/compositor next")
        else:
            print("  NOTHING CREATED OR ATTACHED A CONVERSATION IN THIS WINDOW, so the zero stalls mean "
                  "nothing. Re-run it while actually switching.")
    print("\nmain-thread self time in that window:")
    report(previous, 20)
    return 0


if __name__ == "__main__":
    sys.exit(main())
