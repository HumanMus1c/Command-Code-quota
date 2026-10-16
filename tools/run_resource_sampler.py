"""Cell C: sample the machine-wide resources that the "contention" hypothesis predicts.

WMI's formatted perf classes are used because they keep English property names on a Chinese Windows,
unlike Get-Counter, and this machine already proved that wmic answers empty (see the project notes).
Every tick also reads the carrier log, so a stall and the resource picture share one clock, and the
host's own page-fault rate is sampled per process - that is what "cold code pages under memory
pressure" would look like.

    python tools/run_resource_sampler.py --seconds 300

Read-only: it starts nothing, writes only a timestamped log into TEMP, and removes it on --clean.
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

sys.path.insert(0, str(Path(__file__).resolve().parent))

from catch_freeze_profile import modlog_path, read_window  # noqa: E402

PS = r"""
$m = Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory
$d = Get-CimInstance Win32_PerfFormattedData_PerfDisk_PhysicalDisk -Filter "Name='_Total'"
$c = Get-CimInstance Win32_PerfFormattedData_PerfOS_Processor -Filter "Name='_Total'"
$p = Get-CimInstance Win32_PerfFormattedData_PerfProc_Process -Filter "Name LIKE 'Command%'"
[pscustomobject]@{
  mem_free=$m.AvailableMBytes; commit=$m.CommittedBytes; commit_limit=$m.CommitLimit
  page_in=$m.PagesInputPersec; cache=$m.CacheBytes
  disk_pct=$d.PercentDiskTime; disk_queue=$d.AvgDiskQueueLength
  disk_read=$d.DiskReadBytesPersec; disk_write=$d.DiskWriteBytesPersec
  cpu=$c.PercentProcessorTime
  host_ws=($p | Measure-Object -Property WorkingSet -Sum).Sum
  host_faults=($p | Measure-Object -Property PageFaultsPersec -Sum).Sum
  host_n=($p | Measure-Object).Count
} | ConvertTo-Json -Compress
"""

FIELDS = ("mem_free", "commit", "commit_limit", "page_in", "cache", "disk_pct", "disk_queue",
          "disk_read", "disk_write", "cpu", "host_ws", "host_faults", "host_n")


def tick() -> dict:
    out = subprocess.run(["powershell", "-NoProfile", "-Command", PS],
                         capture_output=True, text=True, timeout=25).stdout.strip()
    if not out:
        return {}
    try:
        row = json.loads(out)
    except json.JSONDecodeError:
        return {}
    return row if isinstance(row, dict) else {}


def summarise(rows: list[dict], label: str) -> None:
    if not rows:
        print(f"  {label}: no samples")
        return
    def stat(key: str) -> str:
        vals = [float(r[key]) for r in rows if r.get(key) is not None]
        if not vals:
            return "n/a"
        return f"mean {sum(vals)/len(vals):,.0f}  max {max(vals):,.0f}"
    print(f"  {label} ({len(rows)} samples)")
    for key in FIELDS:
        print(f"    {key:<12} {stat(key)}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seconds", type=float, default=300.0)
    parser.add_argument("--interval", type=float, default=2.0)
    parser.add_argument("--threshold", type=float, default=2000.0, help="LOOP_STALL floor to report")
    args = parser.parse_args()

    log = modlog_path()
    offset = log.stat().st_size if log.exists() else 0
    out = Path(os.environ.get("TEMP", ".")) / f"ccq-res-{int(time.time())}.tsv"
    rows: list[dict] = []
    stalls: list[dict] = []
    views: set[str] = set()
    started = time.time()
    print(f"sampling every {args.interval:.0f}s for {args.seconds:.0f}s -> {out}")
    with out.open("w", encoding="utf-8") as sink:
        sink.write("epoch\t" + "\t".join(FIELDS) + "\n")
        while time.time() - started < args.seconds:
            found, triggers, _appended, offset = read_window(log, offset, args.threshold)
            stalls.extend(found)
            for line in triggers:
                match = re.search(r"inst=(\d+#\d+)", line)
                if match:
                    views.add(match.group(1))
            row = tick()
            if not row:
                time.sleep(args.interval)
                continue
            rows.append(row)
            sink.write(f"{time.time():.2f}\t" + "\t".join(str(row.get(k, "")) for k in FIELDS) + "\n")
            sink.flush()
            print(f"  t+{time.time()-started:5.0f}s  disk={row.get('disk_pct')}% queue={row.get('disk_queue')} "
                  f"cpu={row.get('cpu')}% free={row.get('mem_free')}MB page_in={row.get('page_in')} "
                  f"host_faults={row.get('host_faults')} views={len(views)} stalls={len(stalls)}", flush=True)
            time.sleep(args.interval)

    print(f"\nviews attached while sampling: {sorted(views)}")
    for row in stalls:
        print(f"STALL {row['at']} ms={row['ms']}")
    if stalls:
        print(f"-> {len(stalls)} stall(s) in this window: the hypothesis survived, see the profile from the catcher")
    else:
        print("-> 0 stalls over the floor. NOTE: this only counts if views were attached above.")
    summarise(rows, "whole window")
    print(f"log kept at {out} (delete it once the document cites the numbers)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
