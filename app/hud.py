"""The always-on-top readout window: a companion, never an injection.

Command Code 0.2.0 loads a mod only after a conversation starts, so the native
three-line board cannot appear in a restored thread that has not sent a message.
This window is the answer to that host limit: it reads the same loopback payload
the mod polls and stays visible independently of any Command Code session.

It is deliberately a small pywebview shell, like ``panel.py``. The page lives in
``app/web/hud.html`` and is served by the local service, so it shares an origin
with ``/api/payload`` and needs no bridge, no DevTools port and no injected script.
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from ctypes import wintypes
from pathlib import Path
from typing import Any

from . import system_theme
from .store import data_dir, setting

WINDOW_TITLE = "CCQ 读数条"
APP_USER_MODEL_ID = "CommandCodeQuota.Hud"
MUTEX_NAME = "Local\\CommandCodeQuotaHud"
HUD_PAGE = "/hud.html"
WIDTH = 470
HEIGHT = 138
POSITION_FILE = "hud-position.json"
LOG_FILE = "hud.log"
CRASH_FILE = "hud-crash.log"
ERROR_ALREADY_EXISTS = 183

BACKGROUND_LIGHT = "#f7f8fa"
BACKGROUND_DARK = "#1b1725"

SW_RESTORE = 9
SW_SHOW = 5
WM_CLOSE = 0x0010
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200
SPI_GETWORKAREA = 0x0030
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_ROUND = 2

_mutex_handle: int | None = None


def hud_url(host: str, port: int) -> str:
    return f"http://{host}:{port}{HUD_PAGE}"


def _log_path() -> Path:
    return data_dir() / LOG_FILE


def _crash_path() -> Path:
    return data_dir() / CRASH_FILE


def log(message: str) -> None:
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
    """A pythonw window has no console; an uncaught error must reach a file."""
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
        dump(f"线程 {args.thread.name if args.thread else '?'} 未捕获异常",
             "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)))

    sys.excepthook = excepthook
    threading.excepthook = thread_excepthook


def storage_dir() -> Path:
    """A profile of the HUD's own: two WebView2 processes must not share one."""
    configured = setting("COMMANDCODE_QUOTA_HUD_PROFILE")
    if configured:
        return Path(configured).expanduser().resolve()
    return data_dir() / "webview-hud-profile"


def icon_path() -> Path:
    return Path(__file__).resolve().parent.parent / "assets" / "command-code-quota.ico"


def _local_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def service_reachable(url: str, timeout: float = 1.0) -> bool:
    try:
        with _local_opener().open(url.rstrip("/") + "/api/version", timeout=timeout) as response:
            return 200 <= int(response.status) < 400
    except OSError:
        return False


def webview2_runtime_version() -> str:
    try:
        import winreg
    except ImportError:
        return ""
    key = r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for path in (key, key.replace("SOFTWARE", "SOFTWARE\\WOW6432Node")):
            try:
                with winreg.OpenKey(hive, path) as handle:
                    value, _ = winreg.QueryValueEx(handle, "PV")
            except OSError:
                continue
            if str(value).strip() and str(value).strip() != "0.0.0.0":
                return str(value).strip()
    return ""


def _notify(title: str, text: str) -> None:
    log(f"{title}: {text}")
    if setting("COMMANDCODE_QUOTA_HUD_QUIET") == "1" or setting("COMMANDCODE_QUOTA_PANEL_QUIET") == "1":
        return
    try:
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x30)
    except (AttributeError, OSError):
        pass


def _set_app_user_model_id() -> None:
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except (AttributeError, OSError):
        pass


def acquire_single_instance() -> bool:
    global _mutex_handle
    if os.name != "nt":
        return True
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        if not handle:
            log("CreateMutexW returned no handle; continuing without single-instance guard")
            return True
        _mutex_handle = handle
        return kernel32.GetLastError() != ERROR_ALREADY_EXISTS
    except (AttributeError, OSError) as exc:
        log(f"single-instance guard failed: {type(exc).__name__}: {exc}")
        return True


def is_running() -> bool:
    """True while any process holds the named mutex, including one still starting."""
    if os.name != "nt":
        return False
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        if not handle:
            return False
        try:
            return kernel32.GetLastError() == ERROR_ALREADY_EXISTS
        finally:
            kernel32.CloseHandle(handle)
    except (AttributeError, OSError):
        return False


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


def _window_title(hwnd: int) -> str:
    user32 = ctypes.windll.user32
    length = user32.GetWindowTextLengthW(hwnd)
    if not length:
        return ""
    buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buffer, length + 1)
    return buffer.value


def _window_pid(hwnd: int) -> int:
    pid = wintypes.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def _window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    rect = RECT()
    if not ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)


def _process_image(pid: int) -> str:
    """Executable behind a window, so a browser tab titled like the host is not it."""
    if not pid:
        return ""
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(2048)
        buffer = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return buffer.value
        return ""
    finally:
        kernel32.CloseHandle(handle)


def _enumerate_windows() -> list[dict[str, Any]]:
    user32 = ctypes.windll.user32
    records: list[dict[str, Any]] = []
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        title = _window_title(hwnd)
        if not title:
            return True
        rect = _window_rect(hwnd)
        if rect is None:
            return True
        left, top, right, bottom = rect
        if right - left < 320 or bottom - top < 220:
            return True
        records.append({
            "hwnd": int(hwnd),
            "title": title,
            "pid": _window_pid(hwnd),
            "rect": rect,
        })
        return True

    user32.EnumWindows(enum_proc(callback), 0)
    return records


def find_command_code_window() -> tuple[int, tuple[int, int, int, int]] | None:
    """The largest visible window owned by ``Command Code.exe``, or a title match."""
    best: tuple[int, tuple[int, int, int, int]] | None = None
    best_area = 0
    title_match: tuple[int, tuple[int, int, int, int]] | None = None
    for record in _enumerate_windows():
        image = os.path.basename(_process_image(record["pid"])).lower()
        left, top, right, bottom = record["rect"]
        area = (right - left) * (bottom - top)
        if image == "command code.exe" and area > best_area:
            best = (record["hwnd"], record["rect"])
            best_area = area
        if title_match is None and record["title"].strip().lower() == "command code":
            title_match = (record["hwnd"], record["rect"])
    return best or title_match


def _work_area() -> tuple[int, int, int, int]:
    rect = RECT()
    try:
        ctypes.windll.user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0)
    except (AttributeError, OSError):
        pass
    if rect.right <= rect.left or rect.bottom <= rect.top:
        return (0, 0, 1920, 1080)
    return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)


def _system_scale() -> float:
    try:
        dpi = int(ctypes.windll.user32.GetDpiForSystem())
        if dpi > 0:
            return dpi / 96.0
    except (AttributeError, OSError):
        pass
    return 1.0


def default_position(rect: tuple[int, int, int, int], scale: float) -> tuple[int, int]:
    """Logical x/y inside the host window's top-right corner, clamped on screen.

    The caller passes physical screen pixels; ``create_window`` wants logical ones.
    Pure on purpose: the placement rule is the part a test can pin without a window.
    """
    scale = scale if scale > 0 else 1.0
    left, top, right, bottom = rect
    width = round(WIDTH * scale)
    height = round(HEIGHT * scale)
    gap = round(20 * scale)
    x = right - width - gap
    y = top + round(52 * scale)
    work_left, work_top, work_right, work_bottom = _work_area()
    x = max(work_left + gap, min(x, work_right - width - gap))
    y = max(work_top + gap, min(y, work_bottom - height - gap))
    return round(x / scale), round(y / scale)


def _position_path() -> Path:
    return data_dir() / POSITION_FILE


def load_position() -> tuple[int, int] | None:
    try:
        data = json.loads(_position_path().read_text(encoding="utf-8"))
        x, y = int(data["x"]), int(data["y"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return x, y


def save_position(x: int, y: int) -> None:
    try:
        path = _position_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"x": int(x), "y": int(y)}), encoding="utf-8")
    except OSError:
        pass


def window_options(background: str, x: int | None = None, y: int | None = None) -> dict[str, Any]:
    """The HUD is small, fixed and above normal windows; it is not a dashboard."""
    options: dict[str, Any] = {
        "width": WIDTH,
        "height": HEIGHT,
        "resizable": False,
        "on_top": True,
        "background_color": background,
        "text_select": False,
    }
    if x is not None and y is not None:
        options["x"] = int(x)
        options["y"] = int(y)
    return options


def start_options(profile: Path, icon: Path) -> dict[str, Any]:
    options: dict[str, Any] = {
        "gui": "edgechromium",
        "debug": False,
        "private_mode": False,
        "storage_path": str(profile),
    }
    if icon.is_file():
        options["icon"] = str(icon)
    return options


def import_webview():  # noqa: ANN201 - returns the module, or raises ImportError
    try:
        import webview  # noqa: PLC0415 - only the window path needs it
    except ImportError as exc:
        raise ImportError(
            "读数条需要 pywebview，安装一次即可："
            r'& ".venv\Scripts\python.exe" -m pip install -r requirements.txt'
        ) from exc
    return webview


def service_theme(url: str, timeout: float = 1.0) -> dict[str, str]:
    try:
        with _local_opener().open(url.rstrip("/") + "/api/theme", timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8", "replace"))
    except (OSError, ValueError):
        return system_theme.resolve("system")
    return system_theme.resolve(str(data.get("mode") or "system"))


def _hud_windows() -> list[tuple[int, int]]:
    found: list[tuple[int, int]] = []
    for record in _enumerate_windows():
        if record["title"] == WINDOW_TITLE:
            found.append((record["hwnd"], record["pid"]))
    return found


def focus_existing_window() -> bool:
    found = _hud_windows()
    if not found:
        return False
    hwnd = found[0][0]
    try:
        user32 = ctypes.windll.user32
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
        return True
    except (AttributeError, OSError):
        return False


def close_running() -> dict[str, Any]:
    sent = 0
    for hwnd, _pid in _hud_windows():
        try:
            ctypes.windll.user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            sent += 1
        except (AttributeError, OSError):
            pass
    return {"ok": sent > 0, "closed": sent}


def spawn_command(host: str, port: int) -> tuple[list[str], Path]:
    """The argv and working directory that start a detached HUD process."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--hud", "--port", str(port)], Path(sys.executable).resolve().parent
    entry = Path(__file__).resolve().parent.parent / "entry.py"
    executable = Path(sys.executable)
    if executable.name.lower() == "python.exe":
        sibling = executable.with_name("pythonw.exe")
        if sibling.is_file():
            executable = sibling
    return [str(executable), str(entry), "--hud", "--port", str(port)], entry.parent


def spawn(host: str = "127.0.0.1", port: int = 18927) -> int:
    argv, cwd = spawn_command(host, port)
    directory = data_dir()
    directory.mkdir(parents=True, exist_ok=True)
    out = (directory / "hud.out.log").open("ab")
    err = (directory / "hud.err.log").open("ab")
    flags = 0
    if os.name == "nt":
        flags = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    try:
        process = subprocess.Popen(
            argv,
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            creationflags=flags,
            close_fds=True,
        )
    finally:
        out.close()
        err.close()
    log(f"spawn pid={process.pid} {' '.join(argv)}")
    return int(process.pid)


def status() -> dict[str, Any]:
    windows = _hud_windows()
    return {
        "ok": True,
        "running": bool(windows) or is_running(),
        "pid": windows[0][1] if windows else 0,
        "title": WINDOW_TITLE,
        "page": HUD_PAGE,
        "log": str(_log_path()),
        "profile": str(storage_dir()),
        "webview2": webview2_runtime_version(),
    }


def ensure_running(host: str = "127.0.0.1", port: int = 18927) -> dict[str, Any]:
    """Start the HUD once, unless the operator turned it off explicitly."""
    current = status()
    if current["running"]:
        return {**current, "started": False}
    if setting("COMMANDCODE_QUOTA_HUD", "1") == "0":
        return {**current, "ok": False, "started": False, "skipped": "disabled"}
    try:
        pid = spawn(host, port)
    except OSError as exc:
        log(f"spawn failed: {type(exc).__name__}: {exc}")
        return {**current, "ok": False, "started": False, "error": str(exc)}
    # The spawned pid belongs last: `status()` still answers pid 0 until the window
    # exists, and letting it override this field made the caller believe nothing started.
    return {**current, "ok": True, "started": True, "pid": pid, "running": True}


def _hwnd_of(window) -> int:  # noqa: ANN001 - pywebview Window
    try:
        native = window.native
        if native is None:
            return 0
        return int(native.Handle.ToInt64())
    except (AttributeError, ValueError, OSError):
        return 0


def _decorate(hwnd: int, *, dark: bool = False) -> None:
    """No taskbar slot, rounded corners and a title bar that matches the page."""
    if not hwnd or os.name != "nt":
        return
    try:
        user32 = ctypes.windll.user32
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_TOOLWINDOW)
        preference = ctypes.c_int(DWMWCP_ROUND)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(preference), ctypes.sizeof(preference)
        )
        # The page follows the service theme; without this the native caption stays
        # light and the window reads as two different applications stacked together.
        immersive = ctypes.c_int(1 if dark else 0)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd,
            DWMWA_USE_IMMERSIVE_DARK_MODE,
            ctypes.byref(immersive),
            ctypes.sizeof(immersive),
        )
    except (AttributeError, OSError) as exc:
        log(f"window decoration skipped: {type(exc).__name__}: {exc}")


def main(*, host: str = "127.0.0.1", port: int = 18927) -> int:
    install_error_sinks()
    started = time.perf_counter()
    log(f"hud start pid={os.getpid()}")
    if port <= 0:
        log(f"--hud requires a fixed port, got {port}")
        return 2
    if not acquire_single_instance():
        log("another HUD holds the mutex; focusing it and exiting")
        focus_existing_window()
        return 0

    try:
        webview = import_webview()
    except ImportError as exc:
        _notify("Command Code Quota 读数条", str(exc))
        return 2

    runtime = webview2_runtime_version()
    if not runtime:
        _notify(
            "Command Code Quota 读数条",
            "没有找到系统 WebView2 运行库（Microsoft Edge WebView2 Runtime），读数条无法渲染。",
        )
        return 3
    log(f"webview2 runtime {runtime}")

    base = f"http://{host}:{port}"
    url = f"{base}{HUD_PAGE}"
    # Theme and reachability probe the service root, not the page: `/hud.html/api/...`
    # is a 404 and the window would silently fall back to the system theme.
    theme = service_theme(base)
    deadline = time.monotonic() + 15.0
    while not service_reachable(base):
        if time.monotonic() >= deadline:
            _notify(
                "Command Code Quota 读数条",
                f"{url} 没有响应。先启动本地服务（CommandCodeQuota.exe 或 entry.py --serve），再打开读数条。",
            )
            return 4
        time.sleep(0.2)
    log(f"service reachable at {time.perf_counter() - started:.2f}s")

    _set_app_user_model_id()
    profile = storage_dir()
    profile.mkdir(parents=True, exist_ok=True)
    background = BACKGROUND_DARK if theme.get("effective") == "dark" else BACKGROUND_LIGHT

    saved = load_position()
    if saved is not None:
        x, y = saved
        log(f"position saved={x},{y}")
    else:
        found = find_command_code_window()
        rect = found[1] if found else _work_area()
        x, y = default_position(rect, _system_scale())
        log(f"position default={x},{y} host={'yes' if found else 'no'}")

    window = webview.create_window(
        WINDOW_TITLE,
        url,
        **window_options(background, x, y),
    )
    if window is None:
        log("create_window returned nothing")
        return 5

    def on_moved(moved_x, moved_y):  # noqa: ANN001 - pywebview event args
        save_position(int(moved_x), int(moved_y))

    window.events.moved += on_moved
    window.events.loaded += lambda: log(f"page loaded at {time.perf_counter() - started:.2f}s")
    window.events.closed += lambda: log("window closed")

    def after_start() -> None:
        # `shown` can fire before the native form has a caption to decorate, and a flag
        # set that early is sometimes overwritten by the first activation. Apply it as
        # soon as the HWND exists, then again once the page has loaded.
        hwnd = 0
        for _ in range(100):
            hwnd = _hwnd_of(window)
            if hwnd:
                break
            time.sleep(0.1)
        if not hwnd:
            log("no native window handle; decoration skipped")
            return
        dark = theme.get("effective") == "dark"
        _decorate(hwnd, dark=dark)
        if window.events.loaded.wait(20):
            _decorate(hwnd, dark=dark)
        log(f"decorated hwnd={hwnd} dark={'yes' if dark else 'no'}")

    log(f"opening {url} (profile {profile})")
    webview.start(func=after_start, **start_options(profile, icon_path()))
    log("webview.start returned (window closed)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())