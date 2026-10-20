"""The frozen exe's side of "is the backend up, and who starts it".

`open-panel.ps1` remains the source checkout's starter. The exe cannot depend on a
PowerShell script sitting next to it, so this module owns the same decision for the
packaged form: ask the loopback port over HTTP, start the service if nobody answers,
and wait for the answer instead of sleeping a fixed amount.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 18927


def _opener() -> urllib.request.OpenerDirector:
    # The system proxy must not see loopback traffic.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def service_state(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    *,
    timeout: float = 0.6,
) -> dict[str, Any] | None:
    """Who is serving the port, or None when nobody answers."""
    try:
        with _opener().open(f"http://{host}:{port}/api/state", timeout=timeout) as response:
            payload = json.loads(response.read(4_194_304).decode("utf-8", errors="replace"))
    except Exception:  # noqa: BLE001 - an absent service is a state, not a crash
        return None
    meta = payload.get("meta") if isinstance(payload, dict) else {}
    meta = meta if isinstance(meta, dict) else {}
    try:
        pid = int(meta.get("pid") or 0)
    except (TypeError, ValueError):
        pid = 0
    return {
        "pid": pid,
        "demo": bool(meta.get("demo")),
        "frozen": bool(meta.get("frozen")),
        "widget_version": str(meta.get("widget_version") or ""),
        "configured": bool(payload.get("configured")),
    }


def wait_for_service(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    *,
    timeout: float = 20.0,
    interval: float = 0.1,
) -> dict[str, Any] | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = service_state(host, port)
        if state is not None:
            return state
        time.sleep(interval)
    return None


def ensure_backend(
    host: str,
    port: int,
    spawn: Callable[[], Any],
    *,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Reuse the running service or start one, then wait for its own answer."""
    state = service_state(host, port)
    if state is not None:
        return {"ok": True, "started": False, "state": state}
    started_at = time.monotonic()
    try:
        spawn()
    except OSError as exc:
        return {"ok": False, "started": False, "error": f"无法启动后端：{exc}"}
    state = wait_for_service(host, port, timeout=timeout)
    if state is None:
        return {
            "ok": False,
            "started": True,
            "error": f"{host}:{port} 在 {timeout:.0f} 秒内没有应答",
        }
    return {
        "ok": True,
        "started": True,
        "state": state,
        "started_in": round(time.monotonic() - started_at, 3),
    }


def spawn_frozen_service(port: int = DEFAULT_PORT, demo: bool = False) -> subprocess.Popen:
    """Start this exe in --service mode, windowless, with its output on disk.

    A onefile exe is the entry for both modes: the panel process asks for a service
    process, and the service stays after the panel window closes.
    """
    if not getattr(sys, "frozen", False):
        raise RuntimeError("spawn_frozen_service 只在打包后的 exe 内可用")
    from .watchdog import runtime_dir

    log_dir = runtime_dir()
    log_dir.mkdir(parents=True, exist_ok=True)
    argv = [sys.executable, "--service", "--port", str(int(port))]
    if demo:
        argv.append("--demo")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )
    out = (log_dir / "service.out.log").open("ab")
    err = (log_dir / "service.err.log").open("ab")
    # A frozen parent exports _PYI_* so that child processes reuse its extraction
    # directory. That is exactly wrong for a service that must outlive the panel:
    # when the parent exits, the directory is deleted and the child loses _sqlite3 and
    # friends. PyInstaller's documented reset makes the child unpack its own copy.
    child_env = dict(os.environ)
    child_env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    try:
        return subprocess.Popen(
            argv,
            cwd=str(Path(sys.executable).resolve().parent),
            env=child_env,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            creationflags=flags,
            close_fds=True,
        )
    finally:
        out.close()
        err.close()


def post_quit(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, *, timeout: float = 3.0) -> bool:
    try:
        request = urllib.request.Request(
            f"http://{host}:{port}/api/quit",
            data=b"{}",
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with _opener().open(request, timeout=timeout) as response:
            response.read()
        return True
    except Exception:  # noqa: BLE001 - the old process may already be gone
        return False


def wait_for_pid_exit(pid: int, *, timeout: float = 20.0, interval: float = 0.1) -> bool:
    from .watchdog import pid_alive

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not pid_alive(pid):
            return True
        time.sleep(interval)
    return False
