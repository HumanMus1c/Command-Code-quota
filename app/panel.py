"""The standalone panel window: pywebview hosted on the system WebView2 runtime.

The window is only a shell. It loads the dashboard the local service already serves,
so the operator view has one implementation and one source of truth (``app/web``);
nothing here renders or fetches quota data itself.

Two constraints come from how WebView2 behaves on this machine, and both are load-bearing:

* ``gui="edgechromium"`` is required. pywebview 6.2.1 fails to auto-detect a backend
  here - ``webview.guilib`` stays ``None`` and ``start()`` hangs without creating a
  window or raising - so an unspecified backend looks like "double-click did nothing".
* WebView2 paints through DirectComposition, so a GDI screen capture of this window is
  black. Diagnostics therefore ask the page for its own state (``_probe``) instead of
  screenshotting it.
"""

from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import time
import traceback
import urllib.request
from pathlib import Path

from . import system_theme
from .store import data_dir, setting

WINDOW_TITLE = "Command Code Quota"
APP_USER_MODEL_ID = "CommandCodeQuota.Panel"
MIN_SIZE = (760, 520)
DEFAULT_SIZE = (1280, 860)
# The dashboard's own backgrounds. WebView2 paints one of these before the page loads,
# so choosing it after the window exists is already one frame too late - the decision is
# made from the same registry read the page gets, before create_window().
BACKGROUND_LIGHT = "#f7f6f4"
BACKGROUND_DARK = "#14121a"
# WebView2's "Evergreen" runtime registers itself under this GUID; Edge alone is not
# enough to answer the question, and a missing runtime is the one failure a double-click
# cannot recover from on its own.
WEBVIEW2_CLIENT_KEY = r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
MUTEX_NAME = "Local\\CommandCodeQuotaPanel"
ERROR_ALREADY_EXISTS = 183

SW_RESTORE = 9
SW_SHOW = 5


def panel_url(host: str, port: int) -> str:
    return f"http://{host}:{port}/"


def _log_path() -> Path:
    return data_dir() / "panel.log"


def _crash_path() -> Path:
    return data_dir() / "panel-crash.log"


def log(message: str) -> None:
    """Append to the panel's own log in the user directory.

    The panel is started by pythonw: there is no console, and the redirected stdout can
    be lost with the process, so a failure that does not reach this file is unrecoverable.
    """
    try:
        path = _log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}\n")
    except OSError:
        pass


def write_crash(text: str) -> None:
    try:
        path = _crash_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {text}\n")
    except OSError:
        pass


def install_error_sinks() -> None:
    """Route uncaught exceptions - including worker threads - into the crash log.

    The edgechromium backend replaces the process's std handles, so a bare thread
    exception used to be invisible: the window sat at "connecting" and nothing recorded
    why. ``sys`` covers the main thread; ``threading.excepthook`` covers the rest.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass

    def dump(prefix: str, detail: str) -> None:
        write_crash(f"{prefix}\n{detail}")
        log(f"{prefix}: see {_crash_path()}")

    def excepthook(exc_type, exc, tb):  # noqa: ANN001 - sys.excepthook signature
        dump("未捕获异常", "".join(traceback.format_exception(exc_type, exc, tb)))

    def thread_excepthook(args):  # noqa: ANN001 - threading.ExceptHookArgs
        dump(
            f"线程 {args.thread.name if args.thread else '?'} 未捕获异常",
            "".join(
                traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)
            ),
        )

    sys.excepthook = excepthook
    threading.excepthook = thread_excepthook


def storage_dir() -> Path:
    """WebView2's user-data folder, deliberately inside our own data directory.

    The default for a non-private session is a ``pywebview`` folder beside the
    interpreter, and a private one is a temporary directory that dies with the process -
    either way the theme the operator picked would be gone on the next launch.
    """
    configured = setting("COMMANDCODE_QUOTA_PANEL_PROFILE")
    if configured:
        return Path(configured).expanduser().resolve()
    return data_dir() / "webview-profile"


def icon_path() -> Path:
    return Path(__file__).resolve().parent.parent / "assets" / "command-code-quota.ico"


def webview2_runtime_version() -> str:
    """Version of the installed WebView2 runtime, or "" when there is none."""
    try:
        import winreg
    except ImportError:  # non-Windows: pywebview has no WebView2 backend there
        return ""
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for key in (WEBVIEW2_CLIENT_KEY, WEBVIEW2_CLIENT_KEY.replace("SOFTWARE", "SOFTWARE\\WOW6432Node")):
            try:
                with winreg.OpenKey(hive, key) as handle:
                    value, _ = winreg.QueryValueEx(handle, "PV")
            except OSError:
                continue
            if str(value).strip() and str(value).strip() != "0.0.0.0":
                return str(value).strip()
    return ""


def _local_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def service_reachable(url: str, timeout: float = 2.0) -> bool:
    """True when something on this port answers as our service.

    ``/api/version`` is the cheapest thing the service owns; a plain ``/`` would also be
    answered by any other local server, which is what would leave the panel showing
    someone else's page.
    """
    try:
        with _local_opener().open(url.rstrip("/") + "/api/version", timeout=timeout) as response:
            return 200 <= int(response.status) < 400
    except OSError:
        return False


def _set_app_user_model_id() -> None:
    """Give this process its own taskbar identity.

    Without it the window groups under the interpreter that hosts it, which is exactly
    the "pinned as Google Chrome" complaint that the PWA branch existed to work around.
    """
    try:
        result = int(ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID))
        log(f"AppUserModelID {APP_USER_MODEL_ID} -> 0x{result & 0xFFFFFFFF:08x}")
    except (AttributeError, OSError) as exc:
        log(f"AppUserModelID not set: {type(exc).__name__}: {exc}")


_mutex_handle: int | None = None


def acquire_single_instance() -> bool:
    """Hold a named mutex for the life of the process; False means one is already up."""
    global _mutex_handle
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        if not handle:
            # No mutex is not a reason to refuse a window: treat it as "we are the panel".
            log("CreateMutexW returned no handle; continuing without single-instance guard")
            return True
        _mutex_handle = handle
        return ctypes.windll.kernel32.GetLastError() != ERROR_ALREADY_EXISTS
    except (AttributeError, OSError) as exc:
        log(f"single-instance guard failed: {type(exc).__name__}: {exc}")
        return True


def focus_existing_window() -> bool:
    """Bring an already-open panel to the foreground; True when one was found.

    Matches our own title on a window we do not own, then restores and activates it. This
    replaces the browser's hand-off: double-clicking twice is one window, not two.
    """
    try:
        user32 = ctypes.windll.user32
    except AttributeError:
        return False

    candidates: list[tuple[int, bool, bool]] = []
    enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def callback(hwnd, _lparam):
        length = user32.GetWindowTextLengthW(hwnd)
        if not length:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        if buffer.value != WINDOW_TITLE:
            return True
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value != os.getpid():
            visible = bool(user32.IsWindowVisible(hwnd))
            candidates.append((int(hwnd), visible, bool(user32.IsIconic(hwnd))))
        return True

    user32.EnumWindows(enum_proc(callback), 0)
    if not candidates:
        return False
    # Logging the shape of what we found is the only way to tell "another panel exists"
    # apart from "a panel exists that nobody can see" after the fact.
    log(f"found panel windows: {candidates}")
    hwnd, visible, iconic = candidates[0]
    if iconic:
        user32.ShowWindow(hwnd, SW_RESTORE)
    elif not visible:
        # SW_RESTORE does nothing to a window that was never shown, and a process started
        # with STARTF_USESHOWWINDOW/SW_HIDE has exactly such a window.
        user32.ShowWindow(hwnd, SW_SHOW)
    user32.SetForegroundWindow(hwnd)
    return True


def _probe(window) -> None:  # noqa: ANN001 - pywebview Window
    """Ask the page what it actually shows, and write the answer to the log.

    A screenshot of this window is black (DirectComposition) and the title bar cannot
    tell "still loading" from "loaded but empty", so the DOM itself is the only witness.
    """
    js = (
        "JSON.stringify({ready:document.readyState,url:location.href,title:document.title,"
        "cards:document.querySelectorAll('.card,.metric,.stat').length,"
        "live:(document.getElementById('live-label')||{}).textContent||'',"
        "bodyLen:(document.body?document.body.innerText.length:-1),"
        "theme:(document.documentElement.dataset.theme||'')})"
    )
    for attempt in range(4):
        time.sleep(3 + attempt)
        try:
            log(f"probe#{attempt + 1} {window.evaluate_js(js)}")
            return
        except Exception as exc:  # noqa: BLE001 - probing must never break the window
            log(f"probe#{attempt + 1} failed: {type(exc).__name__}: {exc}")


def _notify(title: str, text: str) -> None:
    """Show a modal when there is no console to read.

    Tests and scripted runs set COMMANDCODE_QUOTA_PANEL_QUIET=1; a dialog that waits for
    a click is the worst possible outcome for an unattended check.
    """
    log(f"{title}: {text}")
    if setting("COMMANDCODE_QUOTA_PANEL_QUIET") == "1":
        return
    try:
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x30)
    except (AttributeError, OSError):
        pass


def window_options(background_color: str = BACKGROUND_LIGHT) -> dict[str, object]:
    """How the shell window is built - no bridge, no DevTools entry point."""
    return {
        "width": DEFAULT_SIZE[0],
        "height": DEFAULT_SIZE[1],
        "min_size": MIN_SIZE,
        # Operators copy numbers out of the panel; a browser window gave them that.
        "text_select": True,
        "background_color": background_color,
    }


def service_theme(url: str, *, timeout: float = 1.0) -> dict[str, str]:
    """Resolve the theme the service will serve, before any window exists.

    A service from before this endpoint still answers /api/version, so a missing
    /api/theme falls back to the registry rather than holding the window closed.
    """
    try:
        with _local_opener().open(
            url.rstrip("/") + "/api/theme", timeout=timeout
        ) as response:
            data = json.loads(response.read().decode("utf-8", "replace"))
    except (OSError, ValueError):
        return system_theme.resolve("system")
    mode = str(data.get("mode") or "system")
    return system_theme.resolve(mode)


def background_for(theme: dict[str, str]) -> str:
    return BACKGROUND_DARK if theme.get("effective") == "dark" else BACKGROUND_LIGHT


def start_options(profile: Path, icon: Path) -> dict[str, object]:
    """Session options for ``webview.start()``.

    ``gui`` is spelled out because auto-detection returns no backend on this machine and
    ``start()`` then hangs instead of failing. ``private_mode`` is off so the operator's
    theme and column choices outlive the window, and the profile is ours - not a
    ``pywebview`` folder beside the interpreter and not a temporary directory.
    """
    options: dict[str, object] = {
        "gui": "edgechromium",
        "debug": False,
        "private_mode": False,
        "storage_path": str(profile),
    }
    if icon.is_file():
        # create_window() takes no icon; the taskbar and title-bar icon belongs to start().
        options["icon"] = str(icon)
    return options


def import_webview():  # noqa: ANN201 - returns the module, or raises ImportError
    """Import pywebview, with the fix named in the failure instead of a stack trace."""
    try:
        import webview  # noqa: PLC0415 - the panel is the only caller that needs it
    except ImportError as exc:
        raise ImportError(
            "面板窗口需要 pywebview。装一次即可："
            r'& ".venv\Scripts\python.exe" -m pip install -r requirements.txt'
        ) from exc
    return webview


def main(*, host: str = "127.0.0.1", port: int = 18927, open_window: bool = True) -> int:
    """Open the panel window against an already-running service.

    It never starts or stops the service: closing this window must not take the carrier's
    data path down with it. Returns the process exit code.
    """
    install_error_sinks()
    started = time.perf_counter()

    def since() -> str:
        return f"{time.perf_counter() - started:.2f}s"

    log(f"panel start pid={os.getpid()}")
    if port <= 0:
        log(f"--panel 需要一个固定端口（收到 {port}）。本机服务默认 18927。")
        return 2
    url = panel_url(host, port)

    try:
        webview = import_webview()
    except ImportError as exc:
        _notify("Command Code Quota 面板", str(exc))
        return 2

    runtime = webview2_runtime_version()
    if not runtime:
        _notify(
            "Command Code Quota 面板",
            "没有找到系统 WebView2 运行库（Microsoft Edge WebView2 Runtime），面板无法渲染。\n"
            "安装 Edge 或独立的 WebView2 Runtime 后重试；也可以直接用浏览器打开 " + url,
        )
        return 3
    log(f"webview2 runtime {runtime}")

    if not service_reachable(url):
        _notify(
            "Command Code Quota 面板",
            f"{url} 上没有人应答。先双击 CommandCodeQuota.exe，或 "
            r'& ".venv\Scripts\pythonw.exe" entry.py --serve。',
        )
        return 4
    log(f"service reachable at {since()}")

    if not open_window:
        return 0

    # The native mod only exists once a conversation starts, so the companion window is
    # what makes the readout present in a restored thread. One call here covers every
    # launcher path (exe, --panel, open-panel.ps1); the HUD owns its own single-instance
    # guard, and COMMANDCODE_QUOTA_HUD=0 turns it off.
    if setting("COMMANDCODE_QUOTA_HUD", "1") != "0":
        try:
            from .hud import ensure_running

            log(f"hud: {ensure_running(host, port)}")
        except Exception as exc:  # noqa: BLE001 - a companion must not block the panel
            log(f"hud start failed: {type(exc).__name__}: {exc}")

    if not acquire_single_instance():
        for _ in range(2):
            if focus_existing_window():
                log("已有面板窗口，聚焦后退出")
                return 0
            time.sleep(0.5)
        # The mutex was held by a process that is already gone; a second window is
        # better than no window.
        log("已有面板的互斥锁在握，但找不到它的窗口，照常开窗")

    _set_app_user_model_id()
    profile = storage_dir()
    profile.mkdir(parents=True, exist_ok=True)
    theme = service_theme(url)
    background = background_for(theme)
    log(
        "theme before create_window: mode=%s effective=%s background=%s"
        % (theme.get("mode"), theme.get("effective"), background)
    )
    window = webview.create_window(
        WINDOW_TITLE, url, **window_options(background)
    )
    if window is None:
        log("create_window returned nothing")
        return 5
    window.events.closed += lambda: log("window closed")
    # What the operator perceives as "startup" is the window appearing, then the page
    # being usable. Log both so a slow launch can be attributed instead of guessed at.
    window.events.shown += lambda: log(f"window shown at {since()}")
    window.events.loaded += lambda: log(f"page loaded at {since()}")

    # The debug probe is opt-in and only reads the DOM; DevTools stays off, because a
    # rendered page that any local process can drive is not what a read-only panel needs.
    if setting("COMMANDCODE_QUOTA_PANEL_DEBUG") == "1":
        threading.Thread(target=_probe, args=(window,), daemon=True, name="ccq-panel-probe").start()

    options = start_options(profile, icon_path())
    log(f"opening {url} (profile {profile}) at {since()}")
    webview.start(**options)
    log(f"webview.start returned (window closed) at {since()}")
    return 0


def status() -> dict[str, object]:
    """What ``--status`` can report without touching the window."""
    return {
        "runtime": webview2_runtime_version(),
        "profile": str(storage_dir()),
        "log": str(_log_path()),
        "icon": str(icon_path()),
    }


if __name__ == "__main__":
    raise SystemExit(main())
