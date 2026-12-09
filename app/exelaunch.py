"""The onefile exe's modes: launch, service, restart helper, selftest.

The exe is GUI-subsystem (`console=False`), so double-clicking it never opens a console.
The default mode ensures the loopback service, then opens the panel **in this same
process** - there is no cmd, no PowerShell, and no second Python interpreter on the warm
path. `--service` is the windowless backend process the launcher spawns; it imports only
the server side, so it never pays for pywebview. `--restart-helper` replaces the old
process in the order `open-panel.ps1 -Restart` established: ask it to quit, wait for its
PID to disappear, then start the new service.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import sys
from pathlib import Path
from typing import Any

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 18927


def _attach_console() -> None:
    """Give CLI flags a console; normal double-click stays windowless."""
    if os.name != "nt":
        return
    try:
        kernel32 = ctypes.windll.kernel32
        if not kernel32.AttachConsole(-1):
            kernel32.AllocConsole()
        sys.stdout = open(  # noqa: SIM115 - lives for the rest of this short process
            "CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1
        )
        sys.stderr = open(  # noqa: SIM115
            "CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1
        )
    except (AttributeError, OSError):
        pass


def _notify(title: str, text: str) -> None:
    try:
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x30)
    except (AttributeError, OSError):
        pass


def _resource(relative: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
    return base / relative


def selftest(report_path: str | None = None) -> int:
    """Prove the frozen bundle can find its assets and its GUI dependency."""
    from . import __version__
    from .mod_install import mod_version, widget_version
    from .watchdog import runtime_dir

    files = {
        "web_index": _resource("app/web/index.html"),
        "web_app": _resource("app/web/app.js"),
        "web_styles": _resource("app/web/styles.css"),
        "widget": _resource("app/web/widget.js"),
        "hud_html": _resource("app/web/hud.html"),
        "mod_source": _resource("mod/index.ts"),
        "mod_package": _resource("mod/package.json"),
        "icon": _resource("assets/command-code-quota.ico"),
    }
    try:
        import webview  # noqa: F401

        webview_import = True
    except Exception:  # noqa: BLE001 - reported, not raised
        webview_import = False
    try:
        version = widget_version()
    except Exception:  # noqa: BLE001
        version = ""
    try:
        native_version = mod_version()
    except Exception:  # noqa: BLE001
        native_version = ""
    try:
        reload_label = "重载插件" in files["web_app"].read_text(encoding="utf-8")
    except OSError:
        reload_label = False
    report: dict[str, Any] = {
        "ok": (
            all(path.is_file() for path in files.values())
            and bool(version)
            and bool(native_version)
            and webview_import
            and reload_label
        ),
        "frozen": bool(getattr(sys, "frozen", False)),
        "reload_label": reload_label,
        "exe": sys.executable,
        "app_version": __version__,
        "widget_version": version,
        "mod_version": native_version,
        "webview_import": webview_import,
        "files": {name: {"path": str(path), "exists": path.is_file()} for name, path in files.items()},
        "data_dir": str(runtime_dir()),
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if report_path:
        Path(report_path).write_text(text + "\n", encoding="utf-8")
    else:
        _attach_console()
        print(text, flush=True)
    return 0 if report["ok"] else 1


def service_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--demo", action="store_true")
    args, _unknown = parser.parse_known_args(argv)
    from .server import run_foreground

    run_foreground(host=DEFAULT_HOST, port=args.port, demo=args.demo)
    return 0


def hud_main(argv: list[str]) -> int:
    """--hud from the GUI-subsystem exe: no console, no attach, just the window."""
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args, _unknown = parser.parse_known_args(argv)
    from .hud import main as run_hud

    return run_hud(port=args.port)


def restart_helper(argv: list[str]) -> int:
    if len(argv) < 3:
        return 2
    try:
        old_pid = int(argv[0])
        port = int(argv[1])
    except ValueError:
        return 2
    demo = argv[2] == "demo"
    from .launcher import post_quit, spawn_frozen_service, wait_for_pid_exit
    from .watchdog import LOG_NAME, file_logger, runtime_dir

    log = file_logger(runtime_dir() / LOG_NAME)
    log(f"重启助手启动：old_pid={old_pid} port={port} demo={demo}")
    post_quit(DEFAULT_HOST, port)
    if not wait_for_pid_exit(old_pid, timeout=20):
        log(f"重启助手：PID {old_pid} 20 秒内没有退出，未启动新实例")
        return 1
    try:
        process = spawn_frozen_service(port, demo)
    except Exception as exc:  # noqa: BLE001 - the log is the only witness here
        log(f"重启助手：启动新服务失败：{type(exc).__name__}: {exc}")
        return 1
    log(f"重启助手：新服务已启动 pid={process.pid}")
    return 0


def frozen_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--demo", action="store_true")
    args, rest = parser.parse_known_args(argv)
    if rest:
        # --status / --install-mod / --serve / --chrome ...: the source CLI already owns
        # these flags, and the bundle contains its modules. Attach a console because the
        # exe itself is GUI-subsystem.
        _attach_console()
        import entry

        sys.argv = ["entry.py", *argv]
        entry.main()
        return 0

    from .launcher import ensure_backend, spawn_frozen_service
    from .watchdog import LOG_NAME, file_logger, runtime_dir

    log = file_logger(runtime_dir() / LOG_NAME)
    log(f"exe 启动：pid={os.getpid()} port={args.port} demo={args.demo}")
    result = ensure_backend(
        DEFAULT_HOST,
        args.port,
        lambda: spawn_frozen_service(args.port, args.demo),
    )
    if not result.get("ok"):
        message = str(result.get("error") or "未知错误")
        log(f"exe 启动失败：{message}")
        _notify(
            "Command Code Quota",
            f"本地后端没有起来：{message}。\n\n"
            f"看 {runtime_dir()}\\service.err.log 与 watchdog.log。",
        )
        return 5
    state = result.get("state") or {}
    if result.get("started"):
        log(f"exe 已启动后端：pid={state.get('pid')} 用时 {result.get('started_in')} 秒")
    elif not state.get("frozen"):
        log(
            f"exe 复用了源码版后端 pid={state.get('pid')}；"
            "要改用 exe 托管，先在面板卡片里退出旧服务再双击 exe"
        )

    from . import panel

    return panel.main(host=DEFAULT_HOST, port=args.port, open_window=True)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "--hud":
        # Branch before frozen_main: --hud is a window, and a console flash would be
        # the one thing a companion window must never cause.
        return hud_main(args[1:])
    if args and args[0] == "--service":
        return service_main(args[1:])
    if args and args[0] == "--restart-helper":
        return restart_helper(args[1:])
    if args and args[0] == "--selftest":
        return selftest(args[1] if len(args) > 1 else None)
    return frozen_main(args)
