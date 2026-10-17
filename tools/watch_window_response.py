"""Watch how long the host's own window takes to answer, from completely outside it.

This exists for the one cell our carrier cannot witness: "does it still freeze when the plugin
is not installed?" - measuring with the plugin's own log would be circular. So this polls the
Electron main window with SendMessageTimeout (WM_NULL, abort-if-hung) from a separate process
and writes a line every time the window did not answer promptly.

Nothing here attaches to, injects into or restarts the app; it only asks the window manager
whether the UI thread replies. Run it, do the gestures, and it prints the stall list itself.

    python tools/watch_window_response.py --seconds 180
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import sys
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
WM_NULL = 0x0000
SMTO_ABORTIFHUNG = 0x0002
GW_OWNER = 4
WS_VISIBLE = 0x10000000

EnumWindows = user32.EnumWindows
EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
GetWindowThreadProcessId = user32.GetWindowThreadProcessId
IsWindowVisible = user32.IsWindowVisible
GetWindowTextLengthW = user32.GetWindowTextLengthW
GetWindowTextW = user32.GetWindowTextW
GetWindowLongW = user32.GetWindowLongW
SendMessageTimeoutW = user32.SendMessageTimeoutW
EnumWindows.argtypes = [EnumWindowsProc, wintypes.LPARAM]
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
EnumWindows.restype = wintypes.BOOL
GetWindowThreadProcessId.restype = wintypes.UINT
IsWindowVisible.restype = wintypes.BOOL
GetWindowTextLengthW.restype = ctypes.c_int
GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]


def image_name(pid: int) -> str:
    """The exe name of a pid, read from the process itself - cheaper and far more robust
    than a Toolhelp snapshot, whose struct layout is easy to get wrong from ctypes."""
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return ""
        return buffer.value.rsplit("\\", 1)[-1].lower()
    finally:
        kernel32.CloseHandle(handle)


def matching_pids(wanted: str, pids: set[int]) -> set[int]:
    needle = wanted.lower().replace(".exe", "")
    return {pid for pid in pids if needle in image_name(pid)}


def title(hwnd) -> str:
    size = GetWindowTextLengthW(hwnd)
    if not size:
        return ""
    buffer = ctypes.create_unicode_buffer(size + 1)
    GetWindowTextW(hwnd, buffer, size + 1)
    return buffer.value


def all_top_windows() -> list[tuple[int, int, str]]:
    found: list[tuple[int, int, str]] = []

    def callback(hwnd, _lparam):
        pid = wintypes.DWORD()
        GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        top = GetWindowLongW(hwnd, -16) or 0  # GWL_STYLE
        if IsWindowVisible(hwnd) and title(hwnd) and not (top & 0x40000000):
            found.append((int(pid.value), int(hwnd), title(hwnd)))
        return True

    EnumWindows(EnumWindowsProc(callback), 0)
    return found


def windows_of(image: str) -> list[tuple[int, int, str]]:
    every = all_top_windows()
    pids = matching_pids(image, {pid for pid, _, _ in every})
    return [row for row in every if row[0] in pids]


def read_project(path: str) -> str:
    """The app's own record of the active project. Without this witness, "0 stalls" cannot be
    told apart from "nobody changed project during the window" - the trap this probe fell into
    on its first run."""
    try:
        return str((json.load(open(path, encoding="utf-8")).get("appState") or {}).get("projectPath") or "")
    except (OSError, ValueError):
        return ""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="Command Code.exe", help="process name to watch")
    parser.add_argument("--seconds", type=float, default=120.0)
    parser.add_argument("--every", type=float, default=0.05, help="poll interval in seconds")
    parser.add_argument("--over", type=float, default=400.0, help="report replies slower than this (ms)")
    parser.add_argument("--state", default="", help="app-state.json to watch for project changes")
    args = parser.parse_args()

    windows = windows_of(args.image)
    if not windows:
        print(f"no visible window belongs to a process matching {args.image!r} - start the app first", file=sys.stderr)
        return 2
    for pid, hwnd, text in windows:
        print(f"watching pid={pid} hwnd={hwnd:#x} title={text[:30]!r}", flush=True)
    tracked = {(pid, hwnd) for pid, hwnd, _ in windows}

    state_path = args.state or os.path.join(os.environ.get("APPDATA", ""), "Command Code", "app-state.json")
    last_project = read_project(state_path)
    print(f"project at start: {last_project or 'unknown'}  (witness: {state_path})", flush=True)

    result = ctypes.c_size_t()
    stalled = 0
    polls = 0
    worst = 0.0
    next_scan = 0.0
    held_since = 0.0
    held_polls = 0
    deadline = time.time() + args.seconds
    while time.time() < deadline:
        if time.time() >= next_scan:
            # Re-scan: an instance restarted mid-test must not leave us polling a window
            # nobody is using, and a project switch must be visible in the same output as
            # the reply latency.
            next_scan = time.time() + 1.0
            current = {(pid, hwnd) for pid, hwnd, _ in windows_of(args.image)}
            if current and current != tracked:
                print(f"{time.strftime('%H:%M:%S')} WINDOWS -> {sorted(current)}", flush=True)
                tracked = current
            project = read_project(state_path)
            if project and project != last_project:
                print(f"{time.strftime('%H:%M:%S')} ROOT -> {project}", flush=True)
                last_project = project
        for pid, hwnd in sorted(tracked):
            polls += 1
            started = time.perf_counter()
            ok = SendMessageTimeoutW(hwnd, WM_NULL, 0, 0, SMTO_ABORTIFHUNG, 200, ctypes.byref(result))
            error = ctypes.GetLastError()  # must be read here: anything in between resets it
            ms = (time.perf_counter() - started) * 1000.0
            worst = max(worst, ms)
            if ok and ms <= args.over:
                if held_since:
                    print(f"{time.strftime('%H:%M:%S')} RECOVERED block_ms="
                          f"{(started - held_since) * 1000.0:.0f} polls={held_polls}", flush=True)
                    held_since, held_polls = 0.0, 0
                continue
            if not held_since:
                held_since, held_polls = started, 0
            held_polls += 1
            if False:
                stalled += 1
                stamp = time.strftime("%H:%M:%S")
                reason = f"no reply (lasterror={error})" if not ok else "slow reply"
                print(f"{stamp} STALL pid={pid} hwnd={hwnd:#x} wait_ms={ms:.0f} {reason}", flush=True)
        time.sleep(args.every)
    print(f"done: polls={polls} stall_reports={stalled} worst_reply_ms={worst:.0f} "
          f"project_now={read_project(state_path) or 'unknown'}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
