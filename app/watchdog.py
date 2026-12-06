"""Diagnostics for a readout that has no terminal and no DevTools session.

The board is mounted by the mod the host loads on its own, so nothing here opens a
debugging port, launches the host, or attaches Chrome DevTools Protocol - that leg was
removed on 2026-10-16, and the freeze rigs keep their own client in ``tools/host_cdp.py``.

What is left is what the panel and the starter actually ask: is a service answering on
the loopback port, which mode is it serving, and is the carrier inside the host still
stamping its heartbeat. Pid liveness is asked of ``tasklist``, never of :func:`os.kill`,
which on Windows terminates the process instead of probing it.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

from .store import setting

HOST_PROCESS = "Command Code"
LOG_NAME = "watchdog.log"
MOD_LOCK_NAME = "mod.lock"
# The carrier stamps with Date.now(), i.e. epoch milliseconds, and writes its own pid
# - the host's - so liveness is exact and this window only has to cover a host that was
# killed without clearing the file.
MOD_STALE_MS = 30_000


def runtime_dir() -> Path:
    """Where the carrier stamp and our own log live (``COMMANDCODE_QUOTA_DATA`` overrides)."""
    configured = setting("COMMANDCODE_QUOTA_DATA")
    if configured:
        return Path(configured).expanduser().resolve()
    root = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(root) / "CommandCodeQuota"


def hidden_startup_info() -> Any:
    """Hide the console window Windows would otherwise hand to a console child.

    ``windowsHide`` only does anything for ``shell=True`` in this interpreter, and a
    service started by ``pythonw`` has no console to inherit: without this every
    ``tasklist`` probe pops a window that flashes and closes.
    """
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = subprocess.SW_HIDE
    return info


def hidden_flags() -> dict[str, Any]:
    """The kwargs that keep a spawned console tool from taking over the screen."""
    if os.name != "nt":
        return {}
    return {
        "startupinfo": hidden_startup_info(),
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
    }


def _capture(argv: list[str]) -> str:
    try:
        return subprocess.run(
            argv, capture_output=True, text=True, errors="replace", timeout=10, **hidden_flags()
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def parse_process_name(text: str, pid: int) -> str:
    """Image name for ``pid`` in ``tasklist /FO CSV`` output.

    The header is localized, so rows are matched by column position only.
    """
    for line in text.splitlines():
        row = [cell.strip().strip('"') for cell in line.split('","')]
        if len(row) >= 2 and row[1] == str(pid):
            return row[0]
    return ""


def parse_process_count(text: str, image: str) -> int:
    wanted = image.lower()
    total = 0
    for line in text.splitlines():
        row = [cell.strip().strip('"') for cell in line.split('","')]
        if len(row) >= 2 and row[0].lower() == wanted and row[1].isdigit():
            total += 1
    return total


def _native_pid_alive(pid: int) -> bool | None:
    """Ask the kernel directly; None means "this platform cannot answer".

    ``os.kill(pid, 0)`` is not usable here because on Windows it terminates the target.
    ``OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)`` + ``GetExitCodeProcess`` is the
    safe equivalent and costs microseconds; tasklist was half a second per call and
    showed up directly in the console's first paint. Access-denied returns None so the
    caller can fall back to tasklist rather than report another user's process as dead.
    """
    if os.name != "nt" or pid <= 0:
        return None
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        process_query_limited_information = 0x1000
        still_active = 259
        handle = kernel32.OpenProcess(process_query_limited_information, False, int(pid))
        if not handle:
            return None if ctypes.get_last_error() == 5 else False  # 5 = access denied
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return None
            return code.value == still_active
        finally:
            kernel32.CloseHandle(handle)
    except (AttributeError, OSError, ValueError):
        return None


def _native_host_processes(image: str) -> int | None:
    """Count processes by image name with a Toolhelp snapshot (milliseconds)."""
    if os.name != "nt" or not image:
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class ProcessEntry32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_void_p),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", wintypes.LONG),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry32W)]
        kernel32.Process32FirstW.restype = wintypes.BOOL
        kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry32W)]
        kernel32.Process32NextW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        th32cs_snapprocess = 0x00000002
        invalid_handle = ctypes.c_void_p(-1).value
        snapshot = kernel32.CreateToolhelp32Snapshot(th32cs_snapprocess, 0)
        if not snapshot or int(snapshot) == invalid_handle:
            return None
        try:
            entry = ProcessEntry32W()
            entry.dwSize = ctypes.sizeof(ProcessEntry32W)
            wanted = image.lower()
            count = 0
            present = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
            while present:
                if str(entry.szExeFile).lower() == wanted:
                    count += 1
                present = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
            return count
        finally:
            kernel32.CloseHandle(snapshot)
    except (AttributeError, OSError, ValueError):
        return None


def pid_alive(
    pid: int, *, capture: Callable[[list[str]], str] | None = None
) -> bool:
    if pid <= 0:
        return False
    if capture is None:
        native = _native_pid_alive(pid)
        if native is not None:
            return native
        capture = _capture
    return bool(parse_process_name(capture(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV"]), pid))


def host_processes(*, capture: Callable[[list[str]], str] | None = None) -> int:
    if capture is None:
        native = _native_host_processes(f"{HOST_PROCESS}.exe")
        if native is not None:
            return native
        capture = _capture
    return parse_process_count(
        capture(["tasklist", "/FI", f"IMAGENAME eq {HOST_PROCESS}.exe", "/FO", "CSV", "/NH"]),
        f"{HOST_PROCESS}.exe",
    )


def read_json(path: Path) -> dict[str, Any] | None:
    """A corrupt or half-written file reads as absent rather than raising (L-6)."""
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return loaded if isinstance(loaded, dict) else None


def file_logger(path: Path, clock: Callable[[], float] = time.time) -> Callable[[str], None]:
    """Append with timestamps, and never let logging break the loop it is logging.

    ``pythonw`` has no console, so without this a service can die mid-session and leave
    nothing behind - which is exactly how an argparse mismatch stayed invisible for a
    whole day.
    """

    def log(message: str) -> None:
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(clock()))} {message}{os.linesep}"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as stream:
                stream.write(line)
        except OSError:
            pass

    return log


def mod_report(
    *,
    now: float | None = None,
    path: Path | None = None,
    alive: Callable[[int], bool] = pid_alive,
) -> dict[str, Any]:
    """What the host-loaded mod last said about itself, or an all-empty report."""
    record = read_json(path or (runtime_dir() / MOD_LOCK_NAME)) or {}
    stamp = record.get("at")
    try:
        # Milliseconds on both sides: comparing a JS Date.now() stamp against
        # time.time() yields a huge negative age, which then reads as "fresh"
        # forever and quietly disables the staleness guard.
        age_ms = (time.time() * 1000 if now is None else now * 1000) - float(stamp)
    except (TypeError, ValueError):
        age_ms = None
    try:
        owner = int(record.get("pid") or -1)
    except (TypeError, ValueError):
        owner = -1
    try:
        # M-4's readback: how many model calls this carrier has handed to the service.
        # Read as "0" it means nothing watched yet, which is a different statement from
        # the service refusing them - that reason lands in mod.log, not here.
        rows = int(record.get("rows") or 0)
    except (TypeError, ValueError):
        rows = 0
    return {
        "present": bool(record),
        "pid": owner if record else 0,
        "alive": bool(alive(owner)) if record else False,
        "version": str(record.get("version") or ""),
        # The carrier's own statement that it holds the board. It is reported apart from
        # push because a stopped carrier, or one that never registered a surface, leaves a
        # record that must not be read as "someone is carrying the board".
        "carrier": bool(record.get("carrier")),
        "push": bool(record.get("push")),
        "injected": bool(record.get("injected")),
        # 0.2.0's stamp says which leg wrote it and which surface it registered. The old
        # lock has neither field, and an absent value must stay false here.
        "native": bool(record.get("native")),
        "surface": str(record.get("surface") or ""),
        "age_seconds": round(age_ms / 1000, 1) if age_ms is not None else None,
        "fresh": age_ms is not None and 0 <= age_ms <= MOD_STALE_MS,
        "rows": rows,
    }


def backend_report(port: int = 18927, *, timeout: float = 2.0) -> dict[str, Any]:
    """Ask the port owner which mode it is serving, instead of inferring it.

    Guessing from a PID list is what let a synthetic 70-credit pool be read as
    the account's real ceiling; the endpoint states it outright.
    """
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(
            urllib.request.Request(f"http://127.0.0.1:{port}/api/state"), timeout=timeout
        ) as response:
            payload = json.loads(response.read(4_194_304).decode("utf-8", errors="replace"))
    except Exception as exc:  # noqa: BLE001 - a diagnostic never raises
        return {"port": port, "reachable": False, "error": type(exc).__name__}
    meta = payload.get("meta") or {}
    try:
        server_pid = int(meta.get("pid") or 0)
    except (TypeError, ValueError):
        server_pid = 0
    return {
        "port": port,
        "reachable": True,
        # The serving process identifies itself rather than being guessed from a PID
        # list: two instances used to share this port (SO_REUSEADDR) and the only way to
        # see which one was answering was to ask it.
        "pid": server_pid,
        "mode": "demo" if meta.get("demo") else "live",
        "configured": bool(payload.get("configured")),
        "key_source": str(meta.get("key_source") or ""),
        "widget_version": str(meta.get("widget_version") or ""),
    }


def _widget_drift(served: str) -> dict[str, Any]:
    """Compare the browser preview version the running service reports with the one on disk.

    This no longer describes the native mod: it does not discard a payload over a version
    tag, and its install version lives in package.json. ``widget_drift`` remains useful for
    the preview page, whose script is still served by this process.

    The served value must come from the service's own answer: importing the constant
    here would read this process's copy, which is always in step with the disk and so
    could never report the drift this exists to catch.
    """
    from .mod_install import widget_version

    try:
        on_disk = widget_version()
    except Exception:  # noqa: BLE001 - an unreadable source is reported, not raised
        on_disk = ""
    return {
        "served": served,
        "source": on_disk,
        "drift": bool(served and on_disk and served != on_disk),
    }


def status(*, capture: Callable[[list[str]], str] | None = None,
           alive: Callable[[int], bool] | None = None) -> dict[str, Any]:
    """One JSON answer to "what is running, and is the board being carried"."""
    is_alive = alive or (lambda pid: pid_alive(pid, capture=capture))
    mod = mod_report(alive=is_alive)
    backend = backend_report()
    return {
        "host_processes": host_processes(capture=capture),
        # Which leg carries the board. The host's own mod is the only one left, so
        # "none" means the plugin is absent or its stamp went stale. The old DevTools
        # injector and its lock are gone, so there is no second leg to compare against.
        "carrier": "mod" if (mod["push"] and mod["alive"] and mod["fresh"]) else "none",
        "mod": mod,
        "backend": backend,
        "widget_source": str(Path(__file__).resolve().parent / "web" / "widget.js"),
        # Preview-only now: bump widget.js, leave the old service running, and the page
        # keeps serving the version it loaded at startup. The native surface does not
        # compare this tag, so this field no longer explains a blank readout.
        "widget_drift": _widget_drift(str(backend.get("widget_version") or "")),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="读数条后端与原生插件的诊断")
    parser.add_argument("--status", action="store_true", help="打印诊断信息")
    parser.parse_args(argv)
    print(json.dumps(status(), ensure_ascii=False, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
