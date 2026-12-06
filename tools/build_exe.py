"""Build and smoke-test CommandCodeQuota.exe.

The onefile build is easy to get wrong in ways that only show up after double-clicking
it: a console subsystem, a missing web asset, a frozen backend that cannot bind, or a
restart helper that leaves the old service behind. This script fails before shipping
any of those.

Usage:  python tools/build_exe.py [--skip-panel] [--skip-build]
        --skip-build reuses the existing exe and only runs the checks (for iterating
        on the smoke tests after a failed cleanup assertion).
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
SPEC = REPO / "packaging" / "CommandCodeQuota.spec"
EXE = REPO / "CommandCodeQuota.exe"
WORK = REPO / "build" / "pyinstaller"
ENV = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
WM_CLOSE = 0x0010


def run(label: str, args: list[str], *, timeout: int = 600) -> int:
    print(f"\n--- {label} ---", flush=True)
    reply = subprocess.run(
        args,
        cwd=str(REPO),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=ENV,
        timeout=timeout,
    )
    output = ((reply.stdout or "") + (reply.stderr or "")).strip()
    print(output[-2500:], flush=True)
    return reply.returncode


def prechecks() -> list[str]:
    problems = []
    if run(
        "单元测试",
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-q"],
        timeout=600,
    ):
        problems.append("单元测试未通过")
    if run("JS 语法检查", ["node", "--check", "app/web/app.js"], timeout=60):
        problems.append("app.js 语法错误")
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        problems.append("缺少 PyInstaller：先运行 python -m pip install -r requirements-build.txt")
    return problems


def pe_subsystem(path: Path) -> int | None:
    data = path.read_bytes()
    if data[:2] != b"MZ":
        return None
    offset = struct.unpack_from("<I", data, 0x3C)[0]
    if data[offset:offset + 4] != b"PE\0\0":
        return None
    return struct.unpack_from("<H", data, offset + 24 + 68)[0]


def isolated_env(root: Path) -> dict[str, str]:
    """A child that cannot see this operator's credentials, history or mods."""
    data = root / "data"
    home = root / "home"
    local = root / "local"
    roaming = root / "roaming"
    for path in (data, home, local, roaming):
        path.mkdir(parents=True, exist_ok=True)
    env = dict(ENV)
    for name in ("COMMAND_CODE_API_KEY", "COMMANDCODE_API_KEY", "CC_SWITCH_DB"):
        env.pop(name, None)
    env.update(
        {
            "COMMANDCODE_QUOTA_DATA": str(data),
            "COMMANDCODE_QUOTA_TRANSCRIPTS": str(root / "projects"),
            "USERPROFILE": str(home),
            "HOME": str(home),
            "LOCALAPPDATA": str(local),
            "APPDATA": str(roaming),
        }
    )
    return env


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def wait_http(port: int, *, timeout: float = 30.0) -> dict[str, Any] | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with opener().open(f"http://127.0.0.1:{port}/api/state", timeout=0.6) as reply:
                return json.loads(reply.read().decode("utf-8", errors="replace"))
        except Exception:  # noqa: BLE001
            time.sleep(0.1)
    return None


def post(port: int, path: str) -> bool:
    try:
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}",
            data=json.dumps({"confirm": True}).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with opener().open(request, timeout=5) as reply:
            reply.read()
        return True
    except Exception:  # noqa: BLE001
        return False


def stop_process_tree(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    subprocess.run(
        ["taskkill", "/T", "/F", "/PID", str(process.pid)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        timeout=20,
    )
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


def find_panel_window() -> int | None:
    # PyInstaller onefile runs the app in a child of the bootloader, so the window PID
    # is not the PID of the process this script started. The caller has already proved
    # no panel was open before the launch, so any visible title match is ours.
    user32 = ctypes.windll.user32
    enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    found: list[int] = []

    def callback(hwnd, _lparam):
        length = user32.GetWindowTextLengthW(hwnd)
        if length:
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            if buffer.value == "Command Code Quota" and user32.IsWindowVisible(hwnd):
                found.append(int(hwnd))
        return True

    user32.EnumWindows(enum_proc(callback), 0)
    return found[0] if found else None


def any_panel_window() -> bool:
    user32 = ctypes.windll.user32
    enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    found: list[int] = []

    def callback(hwnd, _lparam):
        length = user32.GetWindowTextLengthW(hwnd)
        if length:
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            if buffer.value == "Command Code Quota" and user32.IsWindowVisible(hwnd):
                found.append(int(hwnd))
        return True

    user32.EnumWindows(enum_proc(callback), 0)
    return bool(found)


def selftest(root: Path) -> list[str]:
    report_path = root / "selftest.json"
    env = isolated_env(root)
    reply = subprocess.run(
        [str(EXE), "--selftest", str(report_path)],
        cwd=str(REPO),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if not report_path.is_file():
        return [f"--selftest 没有写报告（exit {reply.returncode}）"]
    report = json.loads(report_path.read_text(encoding="utf-8"))
    problems = []
    if reply.returncode != 0 or not report.get("ok"):
        problems.append(f"--selftest 失败：{json.dumps(report, ensure_ascii=False)[:500]}")
    if not report.get("frozen"):
        problems.append("--selftest 没有报 frozen=true")
    if not report.get("webview_import"):
        problems.append("打包后 import webview 失败")
    for name, info in (report.get("files") or {}).items():
        if not info.get("exists"):
            problems.append(f"缺少打包资源：{name}")
    print(f"selftest: widget={report.get('widget_version')} ok={report.get('ok')}", flush=True)
    return problems


def service_smoke(root: Path, port: int) -> list[str]:
    env = isolated_env(root)
    process = subprocess.Popen(
        [str(EXE), "--service", "--port", str(port)],
        cwd=str(REPO),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    problems = []
    restarted_pid = None
    try:
        state = wait_http(port)
        if not state:
            problems.append("隔离端口上的打包后端没有应答")
            return problems
        meta = state.get("meta") or {}
        if not meta.get("frozen"):
            problems.append("打包后端的 meta.frozen 不是 true")
        if meta.get("demo"):
            problems.append("没有 --demo 的打包后端却报告演示模式")
        print(f"service: pid={meta.get('pid')} frozen={meta.get('frozen')} port={port}", flush=True)
        # The packaged console must be able to install the native mod from its bundled
        # index.ts + package.json, with the staging directory in the data dir (not the
        # temporary extraction dir).
        mod_dir = root / "home" / ".commandcode" / "mods" / "ccq-gauge"
        post(port, "/api/mod/install")
        present = {name: (mod_dir / name).is_file() for name in ("index.ts", "package.json", "manifest.json")}
        if not all(present.values()):
            problems.append(f"打包 exe 的插件安装缺文件：{present}")
        else:
            print(f"mod install: {sorted(present)}", flush=True)
        post(port, "/api/mod/uninstall")
        if mod_dir.exists():
            problems.append("打包 exe 的插件卸载没有删除我们的目录")
        # Restart end-to-end: the helper is another extraction of the same onefile.
        if not post(port, "/api/backend/restart"):
            problems.append("重启请求没有被接受")
        else:
            deadline = time.monotonic() + 90
            new_state = None
            while time.monotonic() < deadline:
                new_state = wait_http(port, timeout=2)
                if new_state and (new_state.get("meta") or {}).get("pid") not in (None, 0, meta.get("pid")):
                    break
                time.sleep(0.5)
            restarted_pid = (new_state or {}).get("meta", {}).get("pid") if new_state else None
            if not new_state or restarted_pid == meta.get("pid"):
                problems.append(f"重启后没有出现新 PID（旧 {meta.get('pid')}，新 {restarted_pid}）")
            else:
                print(f"restart: {meta.get('pid')} -> {restarted_pid}", flush=True)
        post(port, "/api/quit")
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            problems.append("打包后端没有在 /api/quit 后退出")
    finally:
        stop_process_tree(process)
        post(port, "/api/quit")
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and wait_http(port, timeout=0.3):
            time.sleep(0.2)
        if wait_http(port, timeout=1):
            if restarted_pid:
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(restarted_pid)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    timeout=20,
                )
                time.sleep(0.5)
            if wait_http(port, timeout=1):
                problems.append(f"端口 {port} 在退出后仍有服务应答")
    return problems


def panel_smoke(root: Path, port: int) -> list[str]:
    if any_panel_window():
        print("panel smoke: 跳过（已有一个面板窗口）", flush=True)
        return []
    env = isolated_env(root)
    env["COMMANDCODE_QUOTA_PANEL_PROFILE"] = str(root / "panel-profile")
    started = time.perf_counter()
    process = subprocess.Popen(
        [str(EXE), "--port", str(port), "--demo"],
        cwd=str(REPO),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    problems = []
    hwnd = None
    service_pid = None
    try:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if process.poll() is not None:
                break
            hwnd = find_panel_window()
            if hwnd:
                break
            time.sleep(0.05)
        if not hwnd:
            problems.append("打包面板没有出现窗口")
            return problems
        state = wait_http(port, timeout=2) or {}
        meta = state.get("meta") or {}
        service_pid = meta.get("pid")
        if not meta.get("frozen"):
            problems.append("打包面板起的后端没有报 frozen=true")
        visible_after = time.perf_counter() - started
        panel_log = root / "data" / "panel.log"
        deadline = time.monotonic() + 30
        page_from_launch = None
        while time.monotonic() < deadline:
            if panel_log.is_file():
                text = panel_log.read_text(encoding="utf-8", errors="replace")
                shown = re.search(r"window shown at ([0-9.]+)s", text)
                page = re.search(r"page loaded at ([0-9.]+)s", text)
                if shown and page:
                    page_from_launch = visible_after + (float(page.group(1)) - float(shown.group(1)))
                    break
            time.sleep(0.05)
        if page_from_launch is None:
            print(f"panel: window {visible_after:.2f}s, page ?s", flush=True)
            problems.append("面板窗口出现了，但 page loaded 没有落进 panel.log")
        else:
            print(
                f"panel: window {visible_after:.2f}s, page {page_from_launch:.2f}s (both from launch)",
                flush=True,
            )
        ctypes.windll.user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            problems.append("关闭窗口后面板进程没有退出")
    finally:
        stop_process_tree(process)
        post(port, "/api/quit")
        for _ in range(40):
            if not wait_http(port, timeout=0.2):
                break
            time.sleep(0.1)
        if wait_http(port, timeout=1) and service_pid:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(service_pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=20,
            )
            time.sleep(0.5)
        if wait_http(port, timeout=1):
            problems.append(f"面板退出后后端仍在 {port} 上应答")
        time.sleep(0.5)
    return problems


def exe_running() -> bool:
    try:
        reply = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq CommandCodeQuota.exe", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return "CommandCodeQuota.exe" in (reply.stdout or "").lower()


def clean_our_extractions(started: float) -> int:
    """Remove onefile dirs this build created; a force-killed bootloader cannot."""
    removed = 0
    if exe_running():
        print("跳过 _MEI 清理：仍有 CommandCodeQuota.exe 在运行", flush=True)
        return 0
    for path in Path(tempfile.gettempdir()).glob("_MEI*"):
        try:
            if path.stat().st_mtime < started - 5:
                continue
        except OSError:
            continue
        if not (path / "app" / "web" / "widget.js").is_file():
            continue
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            removed += 1
    return removed


def main() -> int:
    started = time.time()
    skip_panel = "--skip-panel" in sys.argv
    skip_build = "--skip-build" in sys.argv
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

    print("=" * 58)
    print("CommandCodeQuota.exe build")
    print("=" * 58)
    problems = prechecks()
    if problems:
        print("\n✗ 打包前检查未通过：")
        for problem in problems:
            print(f"   · {problem}")
        return 1

    if skip_build:
        if not EXE.is_file():
            print(f"\n✗ --skip-build 需要已有的 {EXE.name}")
            return 1
        print(f"\n--- 跳过打包，复用 {EXE.name} ---", flush=True)
    else:
        if WORK.exists():
            shutil.rmtree(WORK, ignore_errors=True)
        code = run(
            "PyInstaller onefile",
            [
                sys.executable,
                "-m",
                "PyInstaller",
                "--clean",
                "--noconfirm",
                "--distpath",
                str(REPO),
                "--workpath",
                str(WORK),
                str(SPEC),
            ],
            timeout=1800,
        )
        if code != 0 or not EXE.is_file():
            print("\n✗ 打包失败")
            return 1
    subsystem = pe_subsystem(EXE)
    if subsystem != 2:
        print(f"\n✗ exe 不是 GUI 子系统（subsystem={subsystem}），双击会弹控制台")
        return 1

    root = Path(tempfile.mkdtemp(prefix="ccq-exe-smoke-"))
    port = free_port()
    try:
        problems = selftest(root)
        if not problems:
            problems = service_smoke(root / "service", port)
        if not problems and not skip_panel:
            problems = panel_smoke(root / "panel", free_port())
    finally:
        for _ in range(10):
            shutil.rmtree(root, ignore_errors=True)
            if not root.exists():
                break
            time.sleep(0.3)

    cleaned = clean_our_extractions(started)
    if cleaned:
        print(f"cleaned {cleaned} onefile extraction dir(s) left by forced exits", flush=True)

    if problems:
        print("\n✗ 打包后检查未通过：")
        for problem in problems:
            print(f"   · {problem}")
        return 1
    size = EXE.stat().st_size / 1024 / 1024
    print(f"\n✓ 全部通过  {EXE.name}  {size:.1f} MB  {EXE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
