"""Attribute a host UI freeze to functions, by profiling the page through DevTools.

LOOP_STALL in the carrier mod only says the main process's JS thread was held. The symptom
the user reports - the window ignores clicks for seconds after a new chat - lives in the
renderer, and no gauge we have says which function owns it. This attaches to the debugging
port the host already opened (the same leg the readout uses), records a CPU profile while
the user creates a chat, and prints self time per function plus the single longest gap
between samples - a long gap is the thread being held inside one call, which is what a
freeze looks like in a profile.

Run it, create a chat while it counts down, and read the table. Compare two runs: one with
the watcher flags off, one with CMD_DISABLE_FILE_WATCHER=1.

    python tools/trace_freeze_cdp.py --seconds 14
    python tools/trace_freeze_cdp.py --seconds 14 --target-index 1

Needs the host started with a loopback debugging port (install.ps1 -WithShortcut).
Never restarts or drives the host: it only reads, and the user does the clicking.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.inject import (  # noqa: E402
    CdpConnection,
    InjectError,
    commandcode_profile_dir,
    devtools_port,
    discover_targets,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=14.0, help="recording window")
    parser.add_argument("--target-index", type=int, default=0, help="which page target")
    parser.add_argument("--top", type=int, default=15, help="rows of the self-time table")
    parser.add_argument("--out", default="", help="where to write the .cpuprofile")
    parser.add_argument("--port", type=int, default=0, help="debugging port, skipping discovery")
    parser.add_argument("--profile", default="", help="profile dir holding DevToolsActivePort")
    args = parser.parse_args()

    port = args.port or devtools_port(Path(args.profile).expanduser() if args.profile else commandcode_profile_dir())
    if not port:
        print("NO DEBUG PORT - the host was started without one, so nothing can be profiled.")
        print("  give the user's own shortcut the port, then let them start the host themselves:")
        print("      powershell -ExecutionPolicy Bypass -File .\\install.ps1 -WithShortcut")
        return 2

    try:
        targets = [t for t in discover_targets(port) if t.ws_url.startswith(f"ws://127.0.0.1:{port}/")]
    except InjectError as exc:
        print(f"DISCOVERY FAILED: {exc}")
        return 2
    if not targets:
        print(f"NO PAGE TARGETS on port {port}")
        return 2
    if args.target_index >= len(targets):
        print(f"target index {args.target_index} out of range, {len(targets)} page(s) listed")
        return 2
    target = targets[args.target_index]
    print(f"port={port} target[{args.target_index}] title={target.title!r} url={target.url[:90]}")
    for index, row in enumerate(targets):
        print(f"    page {index}: {row.title[:60]!r} {row.url[:70]}")

    try:
        connection = CdpConnection(target.ws_url, timeout=max(60.0, args.seconds * 4))
    except InjectError as exc:
        print(f"ATTACH FAILED: {exc}")
        return 2

    out = Path(args.out) if args.out else Path.home() / "AppData" / "Local" / "Temp" / f"ccq-freeze-{int(time.time())}.cpuprofile"
    try:
        connection.call("Profiler.enable")
        connection.call("Profiler.start")
        print(f"recording {args.seconds:.0f}s - NOW create a new chat in Command Code")
        for remaining in range(int(args.seconds), 0, -2):
            time.sleep(min(2.0, max(0.1, remaining)))
            print(f"    ... {remaining - 2}s")
        result = connection.call("Profiler.stop") or {}
    except InjectError as exc:
        print(f"PROFILING FAILED: {exc}")
        return 2
    finally:
        connection.close()

    profile = result.get("profile") or {}
    if not profile.get("nodes"):
        print("EMPTY PROFILE - no samples: the window did not run JS during the recording.")
        return 1
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(profile), encoding="utf-8")
    print(f"profile saved: {out} ({out.stat().st_size} bytes)")
    report(profile, args.top)
    return 0


def report(profile: dict[str, Any], top: int) -> None:
    nodes = {int(row["id"]): row for row in profile.get("nodes", [])}
    samples = profile.get("samples") or []
    deltas = profile.get("timeDeltas") or []
    self_ms: dict[str, float] = defaultdict(float)
    biggest_gap = 0.0
    biggest_gap_where = ""
    for index, node_id in enumerate(samples):
        delta = float(deltas[index]) if index < len(deltas) else 0.0
        node = nodes.get(int(node_id))
        frame = (node or {}).get("callFrame") or {}
        name = frame.get("functionName") or "(anonymous)"
        url = (frame.get("url") or "").split("/")[-1]
        line = frame.get("lineNumber")
        label = f"{name} @ {url}:{line}" if url else name
        self_ms[label] += delta / 1000.0
        if delta > biggest_gap:
            biggest_gap = delta
            biggest_gap_where = label

    total = sum(self_ms.values())
    span_ms = (float(profile.get("endTime", 0)) - float(profile.get("startTime", 0))) / 1000.0
    print(f"\nsamples={len(samples)} js_time={total:.0f}ms span={span_ms:.0f}ms")
    print(f"longest gap between samples = {biggest_gap / 1000.0:.0f}ms at {biggest_gap_where}")
    print("    (a gap of seconds means the thread was inside that one call, not between calls)")
    print(f"\ntop {top} by self time:")
    for label, ms in sorted(self_ms.items(), key=lambda row: -row[1])[:top]:
        if ms < 1.0:
            continue
        print(f"    {ms:8.0f}ms  {label[:110]}")


if __name__ == "__main__":
    raise SystemExit(main())
